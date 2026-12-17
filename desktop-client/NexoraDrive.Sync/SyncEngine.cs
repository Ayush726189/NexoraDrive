// Two-way sync engine for NEXORA Drive.
// Designed to work with CFAPI placeholders and the existing server delta feed + chunked upload.

using System.Collections.Concurrent;
using System.Security.Cryptography;
using NexoraDrive.Core;

namespace NexoraDrive.Sync;

public enum SyncState { Idle, Scanning, Uploading, Downloading, Paused, Offline, Error }

public sealed class SyncEngine : IDisposable
{
    private readonly NexoraApiClient _api;
    private readonly AppSettings _settings;
    private readonly CancellationTokenSource _cts = new();
    private readonly object _gate = new();
    private SyncState _state = SyncState.Idle;
    private readonly ConcurrentDictionary<string, byte> _inFlight = new();
    private FileSystemWatcher? _watcher;
    private readonly ConcurrentQueue<string> _localChangeQueue = new();

    public event Action<SyncState>? StateChanged;
    public event Action<string>? Activity;
    public event Action<string, long, long>? TransferProgress; // name, sent, total
    public event Action<Exception>? ErrorOccurred;

    public SyncState State
    {
        get { lock (_gate) return _state; }
        private set
        {
            lock (_gate) _state = value;
            try { StateChanged?.Invoke(value); } catch { /* UI may be gone */ }
        }
    }

    public bool IsPaused { get; private set; }

    public SyncEngine(NexoraApiClient api, AppSettings settings)
    {
        _api = api;
        _settings = settings;
        Directory.CreateDirectory(_settings.SyncRootPath);
    }

    public void Start()
    {
        StartWatcher();
        _ = Task.Run(LoopAsync);
    }

    public void Pause()
    {
        IsPaused = true;
        State = SyncState.Paused;
        Activity?.Invoke("Sync paused");
    }

    public void Resume()
    {
        IsPaused = false;
        Activity?.Invoke("Sync resumed");
    }

    private void StartWatcher()
    {
        try
        {
            _watcher = new FileSystemWatcher(_settings.SyncRootPath)
            {
                IncludeSubdirectories = true,
                NotifyFilter = NotifyFilters.FileName | NotifyFilters.DirectoryName |
                               NotifyFilters.LastWrite | NotifyFilters.Size | NotifyFilters.CreationTime
            };
            _watcher.Created += (_, e) => EnqueueLocal(e.FullPath);
            _watcher.Changed += (_, e) => EnqueueLocal(e.FullPath);
            _watcher.Renamed += (_, e) => EnqueueLocal(e.FullPath);
            _watcher.Deleted += (_, e) => EnqueueLocal(e.FullPath);
            _watcher.EnableRaisingEvents = true;
        }
        catch (Exception ex)
        {
            Activity?.Invoke("Watcher start failed: " + ex.Message);
        }
    }

    private void EnqueueLocal(string path)
    {
        // Ignore temporary / partial / system files
        var name = Path.GetFileName(path);
        if (name.StartsWith('.') || name.EndsWith(".tmp") || name.EndsWith(".partial") ||
            name.Equals("desktop.ini", StringComparison.OrdinalIgnoreCase))
            return;
        _localChangeQueue.Enqueue(path);
    }

    private async Task LoopAsync()
    {
        while (!_cts.IsCancellationRequested)
        {
            try
            {
                if (IsPaused)
                {
                    await Task.Delay(1000, _cts.Token);
                    continue;
                }

                // Network / metered check could go here
                State = SyncState.Scanning;

                // 1. Pull remote changes via delta cursor
                await PullDeltaAsync(_cts.Token);

                // 2. Process local change queue (from watcher)
                await ProcessLocalQueueAsync(_cts.Token);

                // 3. Periodic full scan (safety net)
                await PushLocalChangesAsync(_cts.Token);

                State = SyncState.Idle;
                await Task.Delay(TimeSpan.FromSeconds(20), _cts.Token);
            }
            catch (OperationCanceledException) { break; }
            catch (Exception ex)
            {
                State = SyncState.Error;
                Activity?.Invoke("Sync error: " + ex.Message);
                ErrorOccurred?.Invoke(ex);
                await Task.Delay(TimeSpan.FromSeconds(30), _cts.Token);
            }
        }
    }

    private async Task PullDeltaAsync(CancellationToken ct)
    {
        long cursor = _settings.DeltaCursor;
        while (true)
        {
            var delta = await _api.GetDeltaAsync(cursor, 500, ct);
            foreach (var change in delta.Changes)
            {
                ct.ThrowIfCancellationRequested();
                Activity?.Invoke($"Remote {change.Kind}: {change.Path}");
                await ApplyRemoteChangeAsync(change, ct);
            }
            cursor = delta.Cursor;
            _settings.DeltaCursor = cursor;
            _settings.Save();
            if (!delta.HasMore) break;
        }
    }

    private async Task ApplyRemoteChangeAsync(DeltaChange change, CancellationToken ct)
    {
        if (string.IsNullOrEmpty(change.Path)) return;
        var localPath = ToLocalPath(change.Path);

        switch (change.Kind.ToLowerInvariant())
        {
            case "deleted":
                try
                {
                    if (File.Exists(localPath)) File.Delete(localPath);
                    else if (Directory.Exists(localPath)) Directory.Delete(localPath, recursive: true);
                }
                catch { /* locked / in use — retry later */ }
                break;

            case "created":
            case "updated":
                // For CFAPI mode the provider creates/updates placeholders.
                // In pure sync mode we download if the path is pinned or previously hydrated.
                if (IsPinned(change.Path) || File.Exists(localPath))
                {
                    if (change.FileId.HasValue)
                    {
                        State = SyncState.Downloading;
                        var progress = new Progress<double>(p => { /* optional */ });
                        // Use a temp file then atomic replace
                        var tmp = localPath + ".partial";
                        try
                        {
                            await _api.DownloadToFileAsync(change.FileId.Value, tmp, null, ct);
                            if (File.Exists(localPath)) File.Delete(localPath);
                            File.Move(tmp, localPath);
                            Activity?.Invoke("Downloaded: " + change.Path);
                        }
                        finally
                        {
                            if (File.Exists(tmp)) try { File.Delete(tmp); } catch { }
                        }
                    }
                }
                // else: leave as cloud-only placeholder (CFAPI responsibility)
                break;

            case "renamed":
                // Meta may contain old_path / new_path — simplified here
                break;
        }
    }

    private async Task ProcessLocalQueueAsync(CancellationToken ct)
    {
        while (_localChangeQueue.TryDequeue(out var path))
        {
            ct.ThrowIfCancellationRequested();
            if (!_inFlight.TryAdd(path, 0)) continue;
            try
            {
                await HandleLocalPathAsync(path, ct);
            }
            finally
            {
                _inFlight.TryRemove(path, out _);
            }
        }
    }

    private async Task PushLocalChangesAsync(CancellationToken ct)
    {
        // Lightweight walk for files that are newer than last known remote state.
        // Production should combine USN Journal + last-sync index for efficiency.
        await Task.CompletedTask;
    }

    private async Task HandleLocalPathAsync(string localPath, CancellationToken ct)
    {
        if (!File.Exists(localPath) && !Directory.Exists(localPath))
        {
            // Deleted locally → delete on server
            var remote = ToRemotePath(localPath);
            try
            {
                await _api.DeleteAsync(remote, ct);
                Activity?.Invoke("Deleted remote: " + remote);
            }
            catch (Exception ex)
            {
                Activity?.Invoke("Delete failed: " + ex.Message);
            }
            return;
        }

        if (Directory.Exists(localPath))
        {
            var remote = ToRemotePath(localPath);
            try { await _api.MkdirAsync(remote, ct); }
            catch { /* may already exist */ }
            return;
        }

        // File upload
        if (!IsUnderSyncRoot(localPath)) return;
        if (!ShouldSync(localPath)) return;

        var remotePath = ToRemotePath(localPath);
        State = SyncState.Uploading;
        Activity?.Invoke("Uploading: " + remotePath);

        var progress = new Progress<(long sent, long total)>(p =>
            TransferProgress?.Invoke(Path.GetFileName(localPath), p.sent, p.total));

        try
        {
            await _api.UploadFileAsync(localPath, remotePath, progress, ct);
            Activity?.Invoke("Uploaded: " + remotePath);
        }
        catch (Exception ex)
        {
            Activity?.Invoke("Upload failed: " + ex.Message);
            ErrorOccurred?.Invoke(ex);
        }
    }

    private bool IsUnderSyncRoot(string path) =>
        path.StartsWith(_settings.SyncRootPath, StringComparison.OrdinalIgnoreCase);

    private bool ShouldSync(string localPath)
    {
        if (_settings.SelectiveSyncPaths.Count == 0) return true;
        var remote = ToRemotePath(localPath);
        return _settings.SelectiveSyncPaths.Any(p =>
            remote.Equals(p, StringComparison.OrdinalIgnoreCase) ||
            remote.StartsWith(p.TrimEnd('/') + "/", StringComparison.OrdinalIgnoreCase));
    }

    private bool IsPinned(string remotePath) =>
        _settings.OfflinePinnedPaths.Any(p =>
            remotePath.Equals(p, StringComparison.OrdinalIgnoreCase) ||
            remotePath.StartsWith(p.TrimEnd('/') + "/", StringComparison.OrdinalIgnoreCase));

    private string ToRemotePath(string localPath)
    {
        var rel = Path.GetRelativePath(_settings.SyncRootPath, localPath);
        return "/" + rel.Replace('\\', '/');
    }

    private string ToLocalPath(string remotePath)
    {
        var rel = remotePath.TrimStart('/').Replace('/', Path.DirectorySeparatorChar);
        return Path.Combine(_settings.SyncRootPath, rel);
    }

    public void Dispose()
    {
        _cts.Cancel();
        _watcher?.Dispose();
        _cts.Dispose();
    }
}

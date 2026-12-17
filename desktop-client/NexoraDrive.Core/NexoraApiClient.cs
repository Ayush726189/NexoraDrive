// NexoraDrive.Core — Full HTTP client for /api/desktop/v1
// Target: .NET 8 / Windows 10+
// Integrates with existing NEXORA CENTER chunked upload endpoints.

using System.Net.Http.Headers;
using System.Net.Http.Json;
using System.Security.Cryptography;
using System.Text;
using System.Text.Json;
using System.Text.Json.Serialization;

namespace NexoraDrive.Core;

public sealed class NexoraApiClient : IDisposable
{
    private readonly HttpClient _http;
    private readonly JsonSerializerOptions _json = new()
    {
        PropertyNameCaseInsensitive = true,
        DefaultIgnoreCondition = JsonIgnoreCondition.WhenWritingNull,
        PropertyNamingPolicy = JsonNamingPolicy.SnakeCaseLower
    };

    public string BaseUrl { get; }
    public string? AccessToken { get; private set; }
    public string? RefreshToken { get; private set; }
    public string DeviceId { get; }
    public string AppVersion { get; set; } = "1.0.0";

    public NexoraApiClient(string baseUrl, string deviceId)
    {
        BaseUrl = baseUrl.TrimEnd('/');
        DeviceId = deviceId;
        _http = new HttpClient
        {
            BaseAddress = new Uri(BaseUrl + "/"),
            Timeout = TimeSpan.FromMinutes(30) // large file support
        };
        _http.DefaultRequestHeaders.UserAgent.ParseAdd($"NexoraDrive/{AppVersion} (Windows; CFAPI)");
        _http.DefaultRequestHeaders.Add("X-Nexora-Device-Id", deviceId);
    }

    public void SetTokens(string access, string refresh)
    {
        AccessToken = access;
        RefreshToken = refresh;
        _http.DefaultRequestHeaders.Authorization =
            new AuthenticationHeaderValue("Bearer", access);
    }

    public void ClearTokens()
    {
        AccessToken = null;
        RefreshToken = null;
        _http.DefaultRequestHeaders.Authorization = null;
    }

    // ---------- Status (public) ----------
    public async Task<StatusResponse> GetStatusAsync(CancellationToken ct = default)
    {
        var resp = await _http.GetAsync("api/desktop/v1/status", ct);
        return await ReadAsync<StatusResponse>(resp, ct);
    }

    // ---------- Auth ----------
    public async Task<LoginResponse> LoginAsync(
        string username, string password, string deviceName,
        CancellationToken ct = default)
    {
        var body = new
        {
            username,
            password,
            device_id = DeviceId,
            device_name = deviceName,
            app_version = AppVersion,
            platform = "windows"
        };
        var resp = await _http.PostAsJsonAsync("api/desktop/v1/auth/login", body, _json, ct);
        var data = await ReadAsync<LoginResponse>(resp, ct);
        if (!string.IsNullOrEmpty(data.AccessToken))
            SetTokens(data.AccessToken, data.RefreshToken ?? "");
        return data;
    }

    public async Task<bool> RefreshAsync(CancellationToken ct = default)
    {
        if (string.IsNullOrEmpty(RefreshToken)) return false;
        var body = new { refresh_token = RefreshToken, device_id = DeviceId };
        var resp = await _http.PostAsJsonAsync("api/desktop/v1/auth/refresh", body, _json, ct);
        if (!resp.IsSuccessStatusCode) return false;
        var data = await ReadAsync<LoginResponse>(resp, ct);
        if (string.IsNullOrEmpty(data.AccessToken)) return false;
        SetTokens(data.AccessToken, data.RefreshToken ?? RefreshToken!);
        return true;
    }

    public async Task LogoutAsync(bool revokeDevice = true, CancellationToken ct = default)
    {
        try
        {
            var body = new { device_id = DeviceId, revoke_device = revokeDevice };
            await _http.PostAsJsonAsync("api/desktop/v1/auth/logout", body, _json, ct);
        }
        catch { /* best-effort */ }
        finally { ClearTokens(); }
    }

    // ---------- Profile ----------
    public async Task<MeResponse> GetMeAsync(CancellationToken ct = default)
    {
        var resp = await SendWithRefreshAsync(HttpMethod.Get, "api/desktop/v1/me", null, ct);
        return await ReadAsync<MeResponse>(resp, ct);
    }

    // ---------- Filesystem ----------
    public async Task<ListResponse> ListAsync(string? path = null, long? folderId = null, CancellationToken ct = default)
    {
        var q = new List<string>();
        if (!string.IsNullOrEmpty(path)) q.Add("path=" + Uri.EscapeDataString(path));
        if (folderId.HasValue) q.Add("folder_id=" + folderId.Value);
        var url = "api/desktop/v1/fs/list" + (q.Count > 0 ? "?" + string.Join("&", q) : "");
        var resp = await SendWithRefreshAsync(HttpMethod.Get, url, null, ct);
        return await ReadAsync<ListResponse>(resp, ct);
    }

    public async Task<ItemStat> StatAsync(string? path = null, long? fileId = null, long? folderId = null, CancellationToken ct = default)
    {
        var q = new List<string>();
        if (!string.IsNullOrEmpty(path)) q.Add("path=" + Uri.EscapeDataString(path));
        if (fileId.HasValue) q.Add("file_id=" + fileId.Value);
        if (folderId.HasValue) q.Add("folder_id=" + folderId.Value);
        var url = "api/desktop/v1/fs/stat?" + string.Join("&", q);
        var resp = await SendWithRefreshAsync(HttpMethod.Get, url, null, ct);
        return await ReadAsync<ItemStat>(resp, ct);
    }

    public async Task<Stream> OpenDownloadStreamAsync(long fileId, long? rangeStart = null, long? rangeEnd = null, CancellationToken ct = default)
    {
        var req = new HttpRequestMessage(HttpMethod.Get, $"api/desktop/v1/fs/download/{fileId}");
        if (rangeStart.HasValue)
        {
            var end = rangeEnd.HasValue ? rangeEnd.Value.ToString() : "";
            req.Headers.Range = new RangeHeaderValue(rangeStart, rangeEnd);
        }
        if (!string.IsNullOrEmpty(AccessToken))
            req.Headers.Authorization = new AuthenticationHeaderValue("Bearer", AccessToken);

        var resp = await _http.SendAsync(req, HttpCompletionOption.ResponseHeadersRead, ct);
        if (resp.StatusCode == System.Net.HttpStatusCode.Unauthorized)
        {
            if (await RefreshAsync(ct))
            {
                req = new HttpRequestMessage(HttpMethod.Get, $"api/desktop/v1/fs/download/{fileId}");
                if (rangeStart.HasValue)
                    req.Headers.Range = new RangeHeaderValue(rangeStart, rangeEnd);
                req.Headers.Authorization = new AuthenticationHeaderValue("Bearer", AccessToken);
                resp = await _http.SendAsync(req, HttpCompletionOption.ResponseHeadersRead, ct);
            }
        }
        resp.EnsureSuccessStatusCode();
        return await resp.Content.ReadAsStreamAsync(ct);
    }

    public async Task DownloadToFileAsync(long fileId, string localPath, IProgress<double>? progress = null, CancellationToken ct = default)
    {
        await using var remote = await OpenDownloadStreamAsync(fileId, ct: ct);
        var dir = Path.GetDirectoryName(localPath);
        if (!string.IsNullOrEmpty(dir)) Directory.CreateDirectory(dir);

        await using var local = new FileStream(localPath, FileMode.Create, FileAccess.Write, FileShare.None, 128 * 1024, true);
        var buffer = new byte[128 * 1024];
        long total = 0;
        // Content-Length may be available via a prior Stat call; progress is best-effort
        int read;
        while ((read = await remote.ReadAsync(buffer, ct)) > 0)
        {
            await local.WriteAsync(buffer.AsMemory(0, read), ct);
            total += read;
            progress?.Report(total); // caller can normalize if size known
        }
    }

    public async Task<MkdirResponse> MkdirAsync(string path, CancellationToken ct = default)
    {
        var body = new { path };
        var resp = await SendWithRefreshAsync(HttpMethod.Post, "api/desktop/v1/fs/mkdir", body, ct);
        return await ReadAsync<MkdirResponse>(resp, ct);
    }

    public async Task RenameAsync(string path, string newName, CancellationToken ct = default)
    {
        var body = new { path, new_name = newName };
        var resp = await SendWithRefreshAsync(HttpMethod.Post, "api/desktop/v1/fs/rename", body, ct);
        resp.EnsureSuccessStatusCode();
    }

    public async Task DeleteAsync(string path, CancellationToken ct = default)
    {
        var body = new { path };
        var resp = await SendWithRefreshAsync(HttpMethod.Post, "api/desktop/v1/fs/delete", body, ct);
        resp.EnsureSuccessStatusCode();
    }

    // ---------- Delta / Change feed ----------
    public async Task<DeltaResponse> GetDeltaAsync(long cursor, int limit = 500, CancellationToken ct = default)
    {
        var url = $"api/desktop/v1/fs/delta?cursor={cursor}&limit={limit}";
        var resp = await SendWithRefreshAsync(HttpMethod.Get, url, null, ct);
        return await ReadAsync<DeltaResponse>(resp, ct);
    }

    // ---------- Devices ----------
    public async Task<DevicesResponse> ListDevicesAsync(CancellationToken ct = default)
    {
        var resp = await SendWithRefreshAsync(HttpMethod.Get, "api/desktop/v1/devices", null, ct);
        return await ReadAsync<DevicesResponse>(resp, ct);
    }

    public async Task RevokeDeviceAsync(string deviceId, CancellationToken ct = default)
    {
        var resp = await SendWithRefreshAsync(HttpMethod.Post, $"api/desktop/v1/devices/{Uri.EscapeDataString(deviceId)}/revoke", new { }, ct);
        resp.EnsureSuccessStatusCode();
    }

    // ---------- Chunked upload (reuses existing NEXORA /upload/* endpoints) ----------
    /// <summary>
    /// Upload a local file using the server's existing resumable chunked protocol.
    /// Compatible with the same endpoints the web client uses.
    /// </summary>
    public async Task UploadFileAsync(
        string localPath,
        string remotePath,
        IProgress<(long sent, long total)>? progress = null,
        CancellationToken ct = default)
    {
        var fi = new FileInfo(localPath);
        if (!fi.Exists) throw new FileNotFoundException(localPath);

        // 1. Init session (server creates upload_sessions row)
        var initBody = new
        {
            filename = Path.GetFileName(remotePath),
            size = fi.Length,
            path = remotePath,          // desired cloud path
            sha256 = (string?)null,     // optional pre-hash; server verifies per-chunk
            device_id = DeviceId
        };
        var initResp = await SendWithRefreshAsync(HttpMethod.Post, "upload/init", initBody, ct);
        var init = await ReadAsync<UploadInitResponse>(initResp, ct);
        if (string.IsNullOrEmpty(init.SessionId))
            throw new InvalidOperationException("Upload init failed: " + (init.Error ?? "unknown"));

        const int chunkSize = 8 * 1024 * 1024; // 8 MiB — matches server default
        var totalChunks = (int)((fi.Length + chunkSize - 1) / chunkSize);
        long sent = 0;

        await using var fs = new FileStream(localPath, FileMode.Open, FileAccess.Read, FileShare.Read, chunkSize, true);
        var buffer = new byte[chunkSize];

        for (int i = 0; i < totalChunks; i++)
        {
            ct.ThrowIfCancellationRequested();
            int toRead = (int)Math.Min(chunkSize, fi.Length - (long)i * chunkSize);
            int read = await fs.ReadAsync(buffer.AsMemory(0, toRead), ct);
            if (read != toRead) throw new IOException("Short read");

            // SHA-256 of this chunk (server expects it)
            string chunkHash;
            using (var sha = SHA256.Create())
                chunkHash = Convert.ToHexString(sha.ComputeHash(buffer, 0, read)).ToLowerInvariant();

            using var content = new ByteArrayContent(buffer, 0, read);
            content.Headers.ContentType = new MediaTypeHeaderValue("application/octet-stream");
            content.Headers.Add("X-Chunk-Sha256", chunkHash);
            content.Headers.Add("X-Chunk-Index", i.ToString());
            content.Headers.Add("X-Chunk-Size", read.ToString());

            var chunkUrl = $"upload/{init.SessionId}/chunk/{i}";
            var req = new HttpRequestMessage(HttpMethod.Put, chunkUrl) { Content = content };
            if (!string.IsNullOrEmpty(AccessToken))
                req.Headers.Authorization = new AuthenticationHeaderValue("Bearer", AccessToken);

            var chunkResp = await _http.SendAsync(req, ct);
            if (chunkResp.StatusCode == System.Net.HttpStatusCode.Unauthorized)
            {
                if (await RefreshAsync(ct))
                {
                    req = new HttpRequestMessage(HttpMethod.Put, chunkUrl) { Content = content };
                    req.Headers.Authorization = new AuthenticationHeaderValue("Bearer", AccessToken);
                    chunkResp = await _http.SendAsync(req, ct);
                }
            }
            chunkResp.EnsureSuccessStatusCode();

            sent += read;
            progress?.Report((sent, fi.Length));
        }

        // 3. Complete
        var completeBody = new { session_id = init.SessionId };
        var completeResp = await SendWithRefreshAsync(HttpMethod.Post, $"upload/{init.SessionId}/complete", completeBody, ct);
        completeResp.EnsureSuccessStatusCode();
    }

    // ---------- Internals ----------
    private async Task<HttpResponseMessage> SendWithRefreshAsync(HttpMethod method, string url, object? body, CancellationToken ct)
    {
        async Task<HttpResponseMessage> Once()
        {
            var req = new HttpRequestMessage(method, url);
            if (body != null)
                req.Content = JsonContent.Create(body, options: _json);
            if (!string.IsNullOrEmpty(AccessToken))
                req.Headers.Authorization = new AuthenticationHeaderValue("Bearer", AccessToken);
            return await _http.SendAsync(req, ct);
        }

        var resp = await Once();
        if (resp.StatusCode == System.Net.HttpStatusCode.Unauthorized)
        {
            if (await RefreshAsync(ct))
                resp = await Once();
        }
        return resp;
    }

    private async Task<T> ReadAsync<T>(HttpResponseMessage resp, CancellationToken ct)
    {
        var stream = await resp.Content.ReadAsStreamAsync(ct);
        if (!resp.IsSuccessStatusCode)
        {
            try
            {
                var err = await JsonSerializer.DeserializeAsync<ErrorResponse>(stream, _json, ct);
                throw new NexoraApiException(resp.StatusCode, err?.Error ?? resp.ReasonPhrase ?? "request failed");
            }
            catch (NexoraApiException) { throw; }
            catch
            {
                throw new NexoraApiException(resp.StatusCode, resp.ReasonPhrase ?? "request failed");
            }
        }
        var data = await JsonSerializer.DeserializeAsync<T>(stream, _json, ct);
        return data ?? throw new InvalidOperationException("Empty response");
    }

    public void Dispose() => _http.Dispose();
}

// ---------- DTOs ----------
public class StatusResponse
{
    public bool Enabled { get; set; }
    public string? MinVersion { get; set; }
    public string? LatestVersion { get; set; }
    public string? DownloadUrl { get; set; }
    public string? Changelog { get; set; }
}

public class LoginResponse
{
    public bool Ok { get; set; }
    public string? AccessToken { get; set; }
    public string? RefreshToken { get; set; }
    public string? DeviceId { get; set; }
    public string? Error { get; set; }
    public int? MaxDevices { get; set; }
}

public class MeResponse
{
    public bool Ok { get; set; }
    public long UserId { get; set; }
    public string? Username { get; set; }
    public string? Email { get; set; }
    public string? Plan { get; set; }
    public bool IsPro { get; set; }
    public long QuotaBytes { get; set; }
    public long UsedBytes { get; set; }
    public Dictionary<string, bool>? Features { get; set; }
}

public class ListResponse
{
    public bool Ok { get; set; }
    public List<FsItem> Items { get; set; } = new();
    public string? Path { get; set; }
}

public class FsItem
{
    public long Id { get; set; }
    public string Name { get; set; } = "";
    public string Kind { get; set; } = "file"; // file | folder
    public long Size { get; set; }
    public string? Mime { get; set; }
    public string? Path { get; set; }
    public long? Mtime { get; set; }
    public string? Sha256 { get; set; }
}

public class ItemStat
{
    public bool Ok { get; set; }
    public FsItem? Item { get; set; }
}

public class MkdirResponse
{
    public bool Ok { get; set; }
    public long FolderId { get; set; }
    public string? Path { get; set; }
}

public class DeltaResponse
{
    public bool Ok { get; set; }
    public long Cursor { get; set; }
    public bool HasMore { get; set; }
    public List<DeltaChange> Changes { get; set; } = new();
}

public class DeltaChange
{
    public string Kind { get; set; } = ""; // created | updated | deleted | renamed
    public string? Path { get; set; }
    public long? FileId { get; set; }
    public long? FolderId { get; set; }
    public Dictionary<string, object>? Meta { get; set; }
}

public class DevicesResponse
{
    public bool Ok { get; set; }
    public List<DeviceInfo> Devices { get; set; } = new();
}

public class DeviceInfo
{
    public string DeviceId { get; set; } = "";
    public string? Name { get; set; }
    public string? Platform { get; set; }
    public string? AppVersion { get; set; }
    public long? LastSeen { get; set; }
    public bool IsCurrent { get; set; }
}

public class UploadInitResponse
{
    public bool Ok { get; set; }
    public string? SessionId { get; set; }
    public string? Error { get; set; }
    public int? ChunkSize { get; set; }
}

public class ErrorResponse
{
    public string? Error { get; set; }
}

public class NexoraApiException : Exception
{
    public System.Net.HttpStatusCode StatusCode { get; }
    public NexoraApiException(System.Net.HttpStatusCode code, string message) : base(message)
    {
        StatusCode = code;
    }
}

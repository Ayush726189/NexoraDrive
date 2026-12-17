// Local application settings (non-secret). Secrets go through SecureStore.

namespace NexoraDrive.Core;

public sealed class AppSettings
{
    public string ServerUrl { get; set; } = "https://localhost:5000";
    public string DeviceId { get; set; } = Guid.NewGuid().ToString("N");
    public string DeviceName { get; set; } = Environment.MachineName;
    public string SyncRootPath { get; set; } = Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.UserProfile), "NEXORA Drive");
    public string CachePath { get; set; } = Path.Combine(
        Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData), "NexoraDrive", "Cache");
    public long CacheMaxBytes { get; set; } = 5L * 1024 * 1024 * 1024; // 5 GB default
    public string? PreferredDriveLetter { get; set; } = "N";
    public bool StartWithWindows { get; set; } = true;
    public bool PauseOnMetered { get; set; } = true;
    public int BandwidthLimitKbps { get; set; } = 0; // 0 = unlimited
    public List<string> SelectiveSyncPaths { get; set; } = new(); // empty = all
    public List<string> OfflinePinnedPaths { get; set; } = new();
    public long DeltaCursor { get; set; } = 0;
    public string AppVersion { get; set; } = "1.0.0";

    public static string SettingsFilePath =>
        Path.Combine(Environment.GetFolderPath(Environment.SpecialFolder.LocalApplicationData),
                     "NexoraDrive", "settings.dat");

    public void Save() => SecureStore.SaveJsonProtected(SettingsFilePath, this);

    public static AppSettings Load()
    {
        var s = SecureStore.LoadJsonProtected<AppSettings>(SettingsFilePath);
        if (s == null)
        {
            s = new AppSettings();
            s.Save();
        }
        // Ensure directories exist
        Directory.CreateDirectory(s.SyncRootPath);
        Directory.CreateDirectory(s.CachePath);
        return s;
    }
}

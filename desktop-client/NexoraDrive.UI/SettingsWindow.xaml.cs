using System.Windows;
using Microsoft.Win32;
using NexoraDrive.Core;

namespace NexoraDrive.UI;

public partial class SettingsWindow : Window
{
    private readonly AppSettings _settings;

    public SettingsWindow(AppSettings settings)
    {
        InitializeComponent();
        _settings = settings;
        ChkStartup.IsChecked = settings.StartWithWindows;
        ChkMetered.IsChecked = settings.PauseOnMetered;
        SyncPathBox.Text = settings.SyncRootPath;
        CachePathBox.Text = settings.CachePath;
        CacheSizeBox.Text = (settings.CacheMaxBytes / (1024.0 * 1024 * 1024)).ToString("0.#");
        DriveLetterBox.Text = settings.PreferredDriveLetter ?? "";
        BwBox.Text = settings.BandwidthLimitKbps.ToString();
    }

    private void Save_Click(object sender, RoutedEventArgs e)
    {
        _settings.StartWithWindows = ChkStartup.IsChecked == true;
        _settings.PauseOnMetered = ChkMetered.IsChecked == true;
        if (double.TryParse(CacheSizeBox.Text, out var gb))
            _settings.CacheMaxBytes = (long)(gb * 1024 * 1024 * 1024);
        _settings.PreferredDriveLetter = string.IsNullOrWhiteSpace(DriveLetterBox.Text) ? null : DriveLetterBox.Text.Trim().ToUpperInvariant();
        if (int.TryParse(BwBox.Text, out var bw))
            _settings.BandwidthLimitKbps = Math.Max(0, bw);

        // Startup registry
        try
        {
            using var key = Registry.CurrentUser.OpenSubKey(@"Software\Microsoft\Windows\CurrentVersion\Run", true);
            if (key != null)
            {
                if (_settings.StartWithWindows)
                    key.SetValue("NexoraDrive", "\"" + Environment.ProcessPath + "\" --minimized");
                else
                    key.DeleteValue("NexoraDrive", false);
            }
        }
        catch { /* non-fatal */ }

        _settings.Save();
        DialogResult = true;
        Close();
    }
}

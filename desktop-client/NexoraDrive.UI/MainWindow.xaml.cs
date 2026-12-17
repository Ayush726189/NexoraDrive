using System.Diagnostics;
using System.Windows;
using NexoraDrive.Core;
using NexoraDrive.Sync;

namespace NexoraDrive.UI;

public partial class MainWindow : Window
{
    private readonly AppSettings _settings;
    private readonly NexoraApiClient _api;
    private readonly SyncEngine _sync;
    private bool _paused;

    public MainWindow(AppSettings settings, NexoraApiClient api, SyncEngine sync)
    {
        InitializeComponent();
        _settings = settings;
        _api = api;
        _sync = sync;

        _sync.StateChanged += s => Dispatcher.Invoke(() => StatusText.Text = s.ToString());
        _sync.Activity += msg => Dispatcher.Invoke(() =>
        {
            ActivityList.Items.Insert(0, DateTime.Now.ToString("HH:mm:ss") + "  " + msg);
            while (ActivityList.Items.Count > 100) ActivityList.Items.RemoveAt(ActivityList.Items.Count - 1);
        });

        Loaded += async (_, _) => await RefreshProfileAsync();
    }

    private async Task RefreshProfileAsync()
    {
        try
        {
            var me = await _api.GetMeAsync();
            UserText.Text = me.Username ?? me.Email ?? "User";
            PlanText.Text = (me.IsPro ? "Pro" : "Free") + (string.IsNullOrEmpty(me.Plan) ? "" : " · " + me.Plan);
            if (me.QuotaBytes > 0)
            {
                var pct = Math.Min(100, 100.0 * me.UsedBytes / me.QuotaBytes);
                UsageBar.Value = pct;
                UsageText.Text = FormatBytes(me.UsedBytes) + " of " + FormatBytes(me.QuotaBytes) + " used";
            }
            StatusText.Text = "Connected · " + _sync.State;
        }
        catch (Exception ex)
        {
            StatusText.Text = "Profile error: " + ex.Message;
        }
    }

    private static string FormatBytes(long b)
    {
        string[] u = { "B", "KB", "MB", "GB", "TB" };
        double v = b; int i = 0;
        while (v >= 1024 && i < u.Length - 1) { v /= 1024; i++; }
        return $"{v:0.#} {u[i]}";
    }

    private void BtnPause_Click(object sender, RoutedEventArgs e)
    {
        if (_paused) { _sync.Resume(); BtnPause.Content = "Pause"; }
        else { _sync.Pause(); BtnPause.Content = "Resume"; }
        _paused = !_paused;
    }

    private void BtnOpenFolder_Click(object sender, RoutedEventArgs e)
    {
        Directory.CreateDirectory(_settings.SyncRootPath);
        Process.Start(new ProcessStartInfo { FileName = _settings.SyncRootPath, UseShellExecute = true });
    }

    private void BtnWeb_Click(object sender, RoutedEventArgs e)
    {
        Process.Start(new ProcessStartInfo { FileName = _settings.ServerUrl, UseShellExecute = true });
    }

    private void BtnSettings_Click(object sender, RoutedEventArgs e)
    {
        var w = new SettingsWindow(_settings);
        w.Owner = this;
        w.ShowDialog();
    }

    private async void BtnSignOut_Click(object sender, RoutedEventArgs e)
    {
        await _api.LogoutAsync(revokeDevice: true);
        SecureStore.ClearTokens(_settings.DeviceId);
        Application.Current.Shutdown();
    }
}

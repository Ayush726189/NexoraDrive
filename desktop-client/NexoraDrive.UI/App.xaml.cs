using System.Windows;
using Forms = System.Windows.Forms;
using NexoraDrive.Core;
using NexoraDrive.Sync;
using NexoraDrive.CloudFiles;

namespace NexoraDrive.UI;

public partial class App : Application
{
    private Forms.NotifyIcon? _tray;
    private MainWindow? _main;
    private AppSettings? _settings;
    private NexoraApiClient? _api;
    private SyncEngine? _sync;
    private CloudFilesProvider? _cf;

    protected override void OnStartup(StartupEventArgs e)
    {
        base.OnStartup(e);

        _settings = AppSettings.Load();
        _api = new NexoraApiClient(_settings.ServerUrl, _settings.DeviceId) { AppVersion = _settings.AppVersion };

        // Restore tokens if present
        var (access, refresh) = SecureStore.LoadTokens(_settings.DeviceId);
        if (!string.IsNullOrEmpty(access) && !string.IsNullOrEmpty(refresh))
            _api.SetTokens(access, refresh);

        // If no valid session → login
        if (string.IsNullOrEmpty(_api.AccessToken) || !TryValidateSession())
        {
            var login = new LoginWindow(_settings);
            if (login.ShowDialog() != true || login.Client == null)
            {
                Shutdown();
                return;
            }
            _api = login.Client;
        }

        // Start sync + CFAPI
        _sync = new SyncEngine(_api, _settings);
        _cf = new CloudFilesProvider(_settings.SyncRootPath, _api);
        try
        {
            _cf.Register(accountId: _settings.DeviceId, serverUrl: _settings.ServerUrl);
            _cf.Connect();
        }
        catch (Exception ex)
        {
            // CFAPI may fail if not running as elevated / filter not present — continue with folder sync
            System.Diagnostics.Debug.WriteLine("CFAPI register: " + ex.Message);
        }

        _sync.Start();
        SetupTray();

        _main = new MainWindow(_settings, _api, _sync);
        if (!e.Args.Contains("--minimized"))
            _main.Show();
    }

    private bool TryValidateSession()
    {
        try
        {
            var me = _api!.GetMeAsync().GetAwaiter().GetResult();
            return me.Ok;
        }
        catch
        {
            // try refresh
            try
            {
                if (_api!.RefreshAsync().GetAwaiter().GetResult())
                {
                    var (a, r) = (_api.AccessToken, _api.RefreshToken);
                    if (a != null && r != null) SecureStore.SaveTokens(_settings!.DeviceId, a, r);
                    return true;
                }
            }
            catch { }
            return false;
        }
    }

    private void SetupTray()
    {
        _tray = new Forms.NotifyIcon
        {
            Text = "NEXORA Drive",
            Visible = true,
            // Icon = ... load from assets when available
        };
        // Use a simple system icon until custom .ico is added
        _tray.Icon = System.Drawing.SystemIcons.Application;

        var menu = new Forms.ContextMenuStrip();
        menu.Items.Add("Open NEXORA Drive", null, (_, _) => ShowMain());
        menu.Items.Add("Open sync folder", null, (_, _) =>
        {
            Directory.CreateDirectory(_settings!.SyncRootPath);
            System.Diagnostics.Process.Start(new System.Diagnostics.ProcessStartInfo
            {
                FileName = _settings.SyncRootPath,
                UseShellExecute = true
            });
        });
        menu.Items.Add("Web dashboard", null, (_, _) =>
        {
            System.Diagnostics.Process.Start(new System.Diagnostics.ProcessStartInfo
            {
                FileName = _settings!.ServerUrl,
                UseShellExecute = true
            });
        });
        menu.Items.Add(new Forms.ToolStripSeparator());
        menu.Items.Add("Pause sync", null, (_, _) => _sync?.Pause());
        menu.Items.Add("Resume sync", null, (_, _) => _sync?.Resume());
        menu.Items.Add(new Forms.ToolStripSeparator());
        menu.Items.Add("Quit", null, (_, _) =>
        {
            _tray!.Visible = false;
            Shutdown();
        });
        _tray.ContextMenuStrip = menu;
        _tray.DoubleClick += (_, _) => ShowMain();
    }

    private void ShowMain()
    {
        if (_main == null) return;
        _main.Show();
        _main.WindowState = WindowState.Normal;
        _main.Activate();
    }

    protected override void OnExit(ExitEventArgs e)
    {
        _sync?.Dispose();
        _cf?.Dispose();
        _api?.Dispose();
        if (_tray != null) { _tray.Visible = false; _tray.Dispose(); }
        base.OnExit(e);
    }
}

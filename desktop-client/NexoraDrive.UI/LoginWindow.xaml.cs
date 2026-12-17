using System.Windows;
using NexoraDrive.Core;

namespace NexoraDrive.UI;

public partial class LoginWindow : Window
{
    public AppSettings Settings { get; }
    public NexoraApiClient? Client { get; private set; }
    public bool Success { get; private set; }

    public LoginWindow(AppSettings settings)
    {
        InitializeComponent();
        Settings = settings;
        ServerBox.Text = settings.ServerUrl;
    }

    private async void BtnLogin_Click(object sender, RoutedEventArgs e)
    {
        ErrorText.Text = "";
        BtnLogin.IsEnabled = false;
        try
        {
            var url = ServerBox.Text.Trim().TrimEnd('/');
            if (string.IsNullOrEmpty(url)) { ErrorText.Text = "Enter server URL"; return; }

            Settings.ServerUrl = url;
            var api = new NexoraApiClient(url, Settings.DeviceId) { AppVersion = Settings.AppVersion };

            // Optional: check status first
            try
            {
                var st = await api.GetStatusAsync();
                if (!st.Enabled)
                {
                    ErrorText.Text = "Desktop app is currently disabled by the administrator.";
                    return;
                }
            }
            catch { /* server may be offline or older */ }

            var result = await api.LoginAsync(UserBox.Text.Trim(), PassBox.Password, Settings.DeviceName);
            if (!result.Ok || string.IsNullOrEmpty(result.AccessToken))
            {
                ErrorText.Text = result.Error ?? "Login failed";
                return;
            }

            SecureStore.SaveTokens(Settings.DeviceId, result.AccessToken!, result.RefreshToken ?? "");
            Settings.Save();
            Client = api;
            Success = true;
            DialogResult = true;
            Close();
        }
        catch (Exception ex)
        {
            ErrorText.Text = ex.Message;
        }
        finally
        {
            BtnLogin.IsEnabled = true;
        }
    }
}

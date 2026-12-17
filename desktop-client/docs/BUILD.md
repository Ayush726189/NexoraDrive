# Building NEXORA Drive for Desktop on Windows

## Prerequisites

1. **Windows 10 version 1809+** or **Windows 11** (Cloud Files API requirement).
2. **Visual Studio 2022** (Community is fine) with workloads:
   - .NET desktop development
   - Desktop development with C++
   - Windows 10/11 SDK (latest)
3. **.NET 8 SDK**
4. (Optional) **WiX Toolset 4** or **MSIX Packaging Tools** for installer.
5. (Production) **Code-signing certificate**.

## Build steps

```powershell
cd desktop-client
dotnet restore NexoraDrive.sln
dotnet build NexoraDrive.sln -c Release

# Self-contained single-folder publish
dotnet publish NexoraDrive.UI\NexoraDrive.UI.csproj -c Release -r win-x64 --self-contained true -p:PublishSingleFile=false -o .\publish
```

## Completing the CFAPI provider

`NexoraDrive.CloudFiles/CloudFilesProvider.cs` contains the correct architecture and comments for every required CFAPI call. You must:

1. Add real P/Invoke signatures for `cldapi.dll` (CfRegisterSyncRoot, CfConnectSyncRoot, CfCreatePlaceholders, CfExecute, CfSetPinState, CfSetInSyncState, …).
2. Implement the callback dispatcher thread for `CF_CALLBACK_TYPE_FETCH_DATA` (stream from `NexoraApiClient.OpenDownloadStreamAsync` into `CfExecute`).
3. Create placeholders when the delta feed reports new remote files.
4. (Optional) Register a Shell namespace so the folder appears under **This PC**.
5. Test on a clean Windows 10/11 VM with the Cloud Filter driver loaded.

Microsoft documentation:  
https://learn.microsoft.com/en-us/windows/win32/cfapi/cloud-files-api-portal

## Installer

Placeholder folder `NexoraDrive.Installer/` is ready for a WiX or MSIX project. Recommended flow:

- WiX: harvest the `publish` output, install per-user under `%LocalAppData%\NexoraDrive`, register Run key for startup, create Start Menu shortcut.
- MSIX: better update story and Store-compatible packaging.
- Sign the final `.msi` / `.msix` / `.exe` with your certificate.

## Auto-update strategy

1. Admin sets `desktop_latest_version` + `desktop_download_url` in `/admin/desktop`.
2. Client calls `GET /api/desktop/v1/status` on startup and periodically.
3. If `LatestVersion > AppVersion`, prompt the user (never silent install).
4. Download the new installer, verify hash if provided, launch it, exit.

## Testing checklist (on Windows)

- [ ] Install / first launch
- [ ] Login with existing NEXORA account
- [ ] Sync root folder created under user profile
- [ ] CFAPI placeholders appear in Explorer with cloud icons
- [ ] Double-click hydrates (downloads) a file
- [ ] Drag-drop into the folder uploads via chunked API
- [ ] Two-way sync after web upload / local edit
- [ ] Pause / resume
- [ ] Offline → online resume
- [ ] Large file (>1 GB) resumable transfer
- [ ] Device shows in Admin → Desktop → Registered devices
- [ ] Revoke device from admin → client loses access
- [ ] Uninstall cleans Run key and leaves user files intact (or offers removal)

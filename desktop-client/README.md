# NEXORA Drive for Desktop

Google Drive–style Windows desktop client for the self-hosted **NEXORA CENTER** platform.

## What this is

| Layer | Status |
|-------|--------|
| Server Desktop API (`/api/desktop/v1`) | **Complete** (in main NEXORA repo: `desktop_api.py`) |
| Admin controls (`/admin/desktop`) | **Complete** |
| .NET 8 client source (Core, Sync, CloudFiles, UI) | **Delivered** |
| Windows Cloud Files API (CFAPI) virtual drive | **Architecture + skeleton** — must be finished & tested on Windows |
| Signed installer (.msi / .exe) | **Not produced here** (no Windows toolchain / cert in this environment) |

## Architecture

```
desktop-client/
├── NexoraDrive.sln
├── NexoraDrive.Core/          # HTTP client, SecureStore (Credential Manager), AppSettings
├── NexoraDrive.Sync/          # Background two-way sync engine + FileSystemWatcher
├── NexoraDrive.CloudFiles/    # CFAPI provider skeleton (placeholders, hydration)
├── NexoraDrive.UI/            # WPF login, main window, settings, system tray
├── NexoraDrive/               # Entry project
├── NexoraDrive.Installer/     # WiX / MSIX notes (empty placeholder)
└── docs/
    ├── BUILD.md
    ├── USER_GUIDE.md
    └── TROUBLESHOOTING.md
```

## Security

- Access + refresh tokens stored in **Windows Credential Manager** (never plain-text files).
- Settings protected with **DPAPI** (CurrentUser scope).
- Server stores only **hashed** refresh tokens.
- Device limits enforced by plan (Free / Pro).
- All file operations re-validate ownership on the server.
- Existing NEXORA authentication, quotas and subscription gating are reused.

## Building on Windows (required)

See `docs/BUILD.md`. You need:

- Windows 10 1809+ or Windows 11
- Visual Studio 2022 (or Build Tools) with .NET 8 workload
- Windows 10/11 SDK (for CFAPI headers)
- (Optional) WiX Toolset or MSIX packaging for installer
- Code-signing certificate for production distribution

```powershell
dotnet restore NexoraDrive.sln
dotnet build NexoraDrive.sln -c Release
dotnet publish NexoraDrive.UI -c Release -r win-x64 --self-contained true
```

## Honest limitations of this environment

This package was prepared on a **Linux sandbox**. Therefore:

- No Windows binary was compiled.
- CFAPI registration and Explorer integration were **not** executed or tested.
- No signed installer was generated.
- End-to-end File Explorer “drive letter” experience cannot be verified here.

A Windows developer following `docs/BUILD.md` and completing the CFAPI P/Invoke surface in `CloudFilesProvider.cs` can produce a production client that matches the Google Drive for Desktop model.

## Server integration (already done)

The main NEXORA repo already contains:

- `desktop_api.py` — full `/api/desktop/v1` surface
- Admin page `/admin/desktop`
- Additive tables: `desktop_devices`, `desktop_access_tokens`, `desktop_changes`
- Existing chunked upload endpoints accept desktop Bearer tokens

No existing website, database rows, or subscription logic was removed or replaced.

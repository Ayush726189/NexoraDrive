# NEXORA Drive Installer

This folder is a placeholder for the Windows installer project.

## Recommended options

### 1. WiX Toolset 4 (classic .msi)

- Harvest the `dotnet publish` output.
- Install per-user under `%LocalAppData%\NexoraDrive`.
- Write the Run key for “Start with Windows”.
- Create Start Menu + Desktop shortcuts.
- Sign the resulting `.msi`.

### 2. MSIX

- Better for auto-update and clean uninstall.
- Requires packaging identity and (for Store) a developer account.
- Can still be sideloaded with a trusted certificate.

### 3. Squirrel / Velopack / custom bootstrapper

- Useful if you want delta updates from your own server.

## What the installer must do

1. Copy published binaries.
2. Optionally register CFAPI provider (or let the app register on first run).
3. Offer “Start with Windows”.
4. Never perform silent install without user consent.
5. Preserve existing user configuration on upgrade.
6. On uninstall: remove Run key, leave sync folder contents unless user opts to delete.

## Signing

Production distribution should be Authenticode-signed. Without a signature Windows SmartScreen will warn users.

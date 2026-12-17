# NEXORA Drive — Troubleshooting

## Cannot sign in

- Verify server URL (must be reachable over HTTPS in production).
- Check Admin → Desktop App is **enabled**.
- Confirm your account password works on the website.
- If you see “minimum version”, update the client.

## Folder does not appear in Explorer

- CFAPI registration requires Windows 10 1809+ / Windows 11 and the Cloud Filter driver.
- Run the app once after install; check Event Viewer / client logs.
- Fallback: the sync folder still exists under `%USERPROFILE%\NEXORA Drive`.

## Uploads fail

- Quota exceeded → free space or upgrade plan.
- Network interruption → transfers resume automatically (chunked protocol).
- Check Admin device limit (too many devices registered).

## Sync stuck / high CPU

- Pause then Resume.
- Exclude very large temporary folders via selective sync (future setting).
- Ensure antivirus is not locking files inside the sync root.

## “Device revoked”

- An administrator revoked this device. Sign in again (counts as a new registration if under the limit).

## Uninstall

- Use Windows Settings → Apps → NEXORA Drive → Uninstall.
- User files in the sync folder are left in place unless you choose to remove them.
- Startup entry is removed automatically.

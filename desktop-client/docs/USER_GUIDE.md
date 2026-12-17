# NEXORA Drive — User Guide

## Install

1. Download the installer from your NEXORA server (Admin publishes the link under **Desktop App** settings).
2. Run the installer. Prefer the per-user install (no admin rights required for basic use).
3. After install, NEXORA Drive starts and shows the sign-in window.

## Sign in

- Enter your NEXORA server URL (e.g. `https://cloud.example.com`).
- Use the same username/email and password as the web app.
- Tokens are stored securely in Windows Credential Manager.

## Using the drive

- After sign-in a folder **NEXORA Drive** appears under your user profile (and optionally under This PC).
- Files you see with a cloud icon are **cloud-only**. Opening them downloads (hydrates) the content.
- Files marked available offline stay on disk and work without internet.
- Drag files into the folder to upload. Progress appears in the tray / main window.
- Changes made on the website appear automatically (delta sync).

## System tray

Right-click the NEXORA icon:

- Open NEXORA Drive window
- Open sync folder
- Open web dashboard
- Pause / Resume sync
- Quit

## Settings

- Start with Windows
- Pause on metered connections
- Cache size and location
- Preferred drive letter (optional)
- Bandwidth limit

## Sign out

From the main window choose **Sign out**. This revokes the device token on the server.

## Multiple devices

Your plan controls how many desktop devices you may register (default Free = 1, Pro = 5). Admins can raise the limits or revoke individual devices.

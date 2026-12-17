# Nexora Drive Studio · 2.0

A self-hosted file manager with a Flask web application, SQLite database, web-based administration and the original Windows client source. The website works independently of the desktop client.

## Windows पर चलाएँ

1. पूरी ZIP निकालें। अगर Python नहीं है तो Python 3.12 या 3.13 को **Add Python to PATH** के साथ इंस्टॉल करें।
2. NexoraDrive फ़ोल्डर में **start.bat** खोलें। पहली बार यह setup.bat चलाकर Python की ज़रूरी लाइब्रेरी इंस्टॉल करता है। इंटरनेट कनेक्शन चाहिए।
3. ब्राउज़र में [Nexora Drive](http://127.0.0.1:5000/) खुलेगी। सामान्य यूज़र के लिए Get started से अकाउंट बनाएँ।
4. नए इंस्टॉल पर [Admin sign in](http://127.0.0.1:5000/admin/login) खोलें। यूज़रनेम **admin** है। पहली बार खुली टर्मिनल विंडो में दिखा अस्थायी पासवर्ड डालें और तुरंत बदलें। पासवर्ड खो जाए तो उसी PC पर reset-admin.bat चलाएँ और पुष्टि करें। इससे पहले एडमिन का पासवर्ड बदलता है।
5. वेबसाइट चलाते समय टर्मिनल खुला रखें। बंद करने के लिए Ctrl+C दबाएँ। अगर सेटअप अधूरा रह गया है तो setup.bat फिर चलाएँ।

यह पता उसी कंप्यूटर पर काम करता है। पब्लिक वेबसाइट के लिए अलग सर्वर, स्थायी स्टोरेज और HTTPS चाहिए। फ़ाइलें इसी मशीन की डिस्क पर सेव होती हैं।

## Upgrade an existing installation

Stop the old server. Back up the entire data, storage and backups directories and any custom environment configuration. Keep the database, its secret.key and uploaded files together. Extract this version into a **new** directory. With the old server stopped, copy the data folders there or point the environment variables below to a separate copy of the old data. Never run two versions against the same live database.

Start the new version once to apply schema changes. Check a user login, a file download and admin access before switching traffic. Existing accounts, quotas, branding, page copy, payment configuration and theme settings take precedence over the new defaults. Use the admin design and website controls to review and publish changes. Keep the backup until you have verified the update. For rollback, restore the old code and its matching data snapshot.

## Studio में नया क्या है

- **My Folders → Create multiple** में हर लाइन पर एक नाम डालें। डुप्लिकेट नाम छोड़ दिए जाते हैं। किसी फ़ोल्डर को उसके कंटेंट के साथ दूसरी जगह ले जाने के लिए Edit folder और Move folder चुनें।
- **My Files → Select → Collect** से फ़ाइलों को एक या अधिक Collections में रखें। पूरी Collection हटाने पर भी फ़ाइलें सुरक्षित रहती हैं।
- फ़ाइल के तीन बिंदुओं से **Details & notes** खोलें। प्राइवेट नोट जोड़ें। Ctrl+K से नाम या नोट खोजें। मोबाइल पर ऊपर वाला सर्च बॉक्स इस्तेमाल करें।
- **Gallery** में अपलोड तारीख़, महीने, मीडिया टाइप या स्टार के हिसाब से फोटो और MP4 वीडियो देखें।
- **Backup & restore** में अपनी ZIP डाउनलोड करें। उसे बिना बदले वापस चुनें। रिस्टोर की गई कॉपियाँ एक नए फ़ोल्डर में जुड़ती हैं। उनके लिए खाली जगह चाहिए।
- **Admin → Drive insights** में स्टोरेज, बैकअप, अपलोड और डाउनलोड की रिपोर्ट देखें। Export CSV से आँकड़े डाउनलोड करें।
- वेबसाइट में हिंदी नामों के साथ फ़ाइलें अपलोड करने और फ़ोल्डर बनाने की सुविधा है। इंटरफ़ेस की भाषा अंग्रेज़ी है।

## Personal backup scope

A backup contains active files, directory structure, folder colors, starred files, notes and collection membership. It excludes PIN-protected folders and their descendants even when unlocked, trash, account settings, earlier file versions, existing share links and empty collections. It does not replace a complete server backup. Keep this unencrypted ZIP private. The checksums detect accidental corruption and do not authenticate the creator. Restore only your own unmodified personal ZIP.

The web restore request must fit NEXORA_MAX_UPLOAD_MB including multipart overhead. The default local request limit is 2048 MiB. The Docker sample uses 256 MiB. Available disk space, the account quota, file type policy, file size settings, reverse proxy limits and a 16 MiB manifest limit also apply. For large libraries, export individual top-level folders using My Folders → Edit folder → Back up folder. The regular Drive subdirectory inside the ZIP is also readable with a ZIP utility. A fresh restore creates new copies with new IDs and dates. A matching collection name reuses the existing collection.

## Main changes

- New landing page with an interactive guided tour, local fonts and illustration, responsive registration, sign-in and password reset.
- Dashboard with real file-type counts, recent-file previews and previous/next controls, storage, activity and pinned folders. Ctrl+K focuses search. Use the moon or sun to change the workspace theme.
- My Folders supports filtering by name, pinning, renaming and color selection. My Drive includes uploads, folder uploads, sorting, grid and list views, starred files and trash.
- Pro tools include password-protected file links, folder PINs, duplicate detection, version history and transfer monitoring. Feature availability depends on administrator settings. Preview sends the file to the viewer's browser. A viewer can save a copy. Revoke any existing public links separately before treating a file as private.
- Admin console with a searchable tool list, role-aware navigation, date ranges, interactive charts, storage, backup indicators and desktop device controls.
- The Windows client source and its own build notes are in desktop-client. No prebuilt Windows installer is included.

## Local Python launch on Linux or macOS

Run these commands in the directory containing run.py with Python 3.12 or 3.13.

```sh
python3 -m venv .venv
.venv/bin/python -m pip install -r requirements.txt
.venv/bin/python run.py
```

The default URL is http://127.0.0.1:5000/. In a private terminal, run `.venv/bin/python app.py reset-admin` for admin recovery. A fresh interactive install displays a temporary password once. A non-interactive launch does not write it to the service log.

## Server configuration

| Setting | Default or purpose |
| --- | --- |
| NEXORA_DB | data/nexora.db with secret.key beside it |
| NEXORA_STORAGE | storage, containing user files |
| NEXORA_BACKUPS | backups, preferably on a separate volume |
| NEXORA_ADMIN_USER, NEXORA_ADMIN_PASS | Optional initial credentials for a new database only |
| NEXORA_HTTPS | Set to 1 behind HTTPS |
| SECRET_KEY | Optional external secret in place of the generated key file |
| HOST, PORT | Local launcher defaults to 127.0.0.1 and 5000 |
| NEXORA_MAX_UPLOAD_MB | Maximum request size in MiB, at least the chunk size |

For server hosting use the WSGI target app:app behind a TLS reverse proxy. Deployment examples are in deploy, Dockerfile and docker-compose.yml. Adapt the paths, hostname and environment file to the host. The Compose example expects HTTPS at the proxy and mounts persistent folders. For that example, use `docker compose exec app python app.py reset-admin` in a private terminal after first start. Keep all data and backups outside the public web root. Verify backups and test a restore on a separate instance.

Free and Pro storage limits are quotas on available server disk space. New installs use 20 GB and 100 GB. Configure plans, contact details, policies and SMTP for your own site. Manual payments require configuration and administrator verification. No bank API or live payment account is connected. Do not enter real payment details in a test installation.

## Verification

Run tests.py, tests_ui.py, tests_pay.py, tests_v3.py, tests_drive.py and tests_studio.py as separate Python processes on Linux in a disposable environment. The large-file suite uses the Unix resource module, a local port and a 640 MiB upload. Allow several GB of free space. Fixture credentials are local to test databases. The tests cover web flows and selected desktop API calls. They do not build the .NET application or verify a production host.

DM Sans font files and their license are in static/fonts.

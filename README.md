# MyTodos

A lightweight shared household list app for groceries, chores, and everyday to-dos. Everyone in a household signs in with an account provisioned by the server administrator. Changes are saved in SQLite and pushed live to other open sessions in that household.

## Run

Requires Python 3.10+; there are no third-party packages.

```sh
python3 server.py
```

By default, the app listens on `127.0.0.1:8000`, stores data in `data/mytodos.sqlite3`, and writes audit events to `/var/log/mytodos/mytodos.log`. Set `MYTODOS_HOST`, `MYTODOS_PORT`, `MYTODOS_DB`, or `MYTODOS_LOG_FILE` to override these defaults. The default log path must be writable by the account running the server; for an unprivileged local run, use `MYTODOS_LOG_FILE="$PWD/data/mytodos.log" python3 server.py`. `MYTODOS_BASE_PATH` optionally mounts the app under a URL prefix (for example, `/mytodos`); it is empty by default for `/`.

Create a household and its first account from the server command line:

```sh
python3 cli.py create-household "The Smiths"
python3 cli.py create-user alice --household "The Smiths"
```

The CLI prompts for the user's password and confirmation. Repeat `create-user` for each household member. Usernames are unique across the server, and there is no public sign-up or administrator web account.

Other administrator commands:

```sh
python3 cli.py list-households
python3 cli.py list-users
```

Pass `--db /path/to/mytodos.sqlite3` before the CLI subcommand to manage a non-default database, for example `python3 cli.py --db /srv/mytodos.sqlite3 list-users`. The web server and CLI must use the same database.

### Reset a user's password

Use `list-users` to find the account name, then run:

```sh
python3 cli.py set-password alice
```

Enter and confirm the new password when prompted (at least 10 characters). The password is not echoed in the terminal, and the user's existing sessions are revoked. For a non-default database, pass `--db` before the command:

```sh
python3 cli.py --db /srv/mytodos.sqlite3 set-password alice
```

## Use

Sign in with a provisioned username and password. Create grocery, chore, or to-do lists, add items, check them off by selecting the checkbox or item text, and remove items or lists. Drag the grip beside an item to change its order (or focus it and use the up/down arrow keys); the order is saved and shared with household members. Lists can have an optional deadline; upcoming dates within 14 days are highlighted in yellow, while overdue dates are shown in red with how long they are overdue. Other signed-in members of the same household see changes immediately. Household data is isolated from other households.

The app opens in dark mode. Use the toggle in the top-right corner to switch to light mode; your choice is remembered in that browser.

On phones and Android tablets, the home screen shows household lists and list creation. Open a list for a focused item view, then use **All lists** to return.

Database queries bind user-provided values as parameters, and list content is rendered as text rather than executable HTML. Malformed API requests are rejected and their connections closed.

For access beyond the same machine, put the app behind an HTTPS reverse proxy, restrict access to trusted users, and set `MYTODOS_COOKIE_SECURE=1` in the server environment. The app itself is intentionally a small single-process service; SQLite provides persistence, while live notifications are shared between its web connections.

## Run under systemd

On a Linux server, install the app files in `/opt/mytodos` and create a service account:

```sh
sudo useradd --system --user-group --home-dir /nonexistent --shell /usr/sbin/nologin mytodos
sudo install -d -o root -g root -m 0755 /opt/mytodos
sudo cp server.py cli.py /opt/mytodos/
sudo cp -a static /opt/mytodos/
sudoedit /etc/systemd/system/mytodos.service
```

Put this unit in `/etc/systemd/system/mytodos.service`:

```ini
[Unit]
Description=MyTodos household lists
After=network.target

[Service]
Type=simple
User=mytodos
Group=mytodos
WorkingDirectory=/opt/mytodos
StateDirectory=mytodos
Environment=MYTODOS_HOST=127.0.0.1
Environment=MYTODOS_PORT=8000
Environment=MYTODOS_DB=/var/lib/mytodos/mytodos.sqlite3
Environment=MYTODOS_LOG_FILE=/var/log/mytodos/mytodos.log
Environment=MYTODOS_COOKIE_SECURE=1
ExecStart=/usr/bin/python3 /opt/mytodos/server.py
Restart=on-failure
RestartSec=5
NoNewPrivileges=true
PrivateTmp=true
ProtectSystem=strict
ProtectHome=true
LogsDirectory=mytodos
LogsDirectoryMode=0750

[Install]
WantedBy=multi-user.target
```

Load and start the service; systemd will create the writable log directory, start it on boot, and restart it after failures. For an existing installation, update the unit with `LogsDirectory` and restart the service:

```sh
sudo systemctl daemon-reload
sudo systemctl enable --now mytodos
sudo systemctl status mytodos
```

The service listens only on `127.0.0.1`; configure an HTTPS reverse proxy to reach it remotely. `StateDirectory` keeps the database in `/var/lib/mytodos`. Create users using the same database and the service account:

```sh
sudo -u mytodos python3 /opt/mytodos/cli.py --db /var/lib/mytodos/mytodos.sqlite3 create-household "The Smiths"
sudo -u mytodos python3 /opt/mytodos/cli.py --db /var/lib/mytodos/mytodos.sqlite3 create-user alice --household "The Smiths"
```

View service and request logs with `sudo journalctl -u mytodos -f`. Successful list and item changes are also recorded in `/var/log/mytodos/mytodos.log`, rotated at 5 MiB with five backups:

```sh
sudo tail -f /var/log/mytodos/mytodos.log
```

Audit records identify the actor and household and include list/item IDs and changed fields, including item reordering. Passwords and list/item text are not logged. `LogsDirectory` creates `/var/log/mytodos` for the service account. For manual runs, set `MYTODOS_LOG_FILE` to a writable location if the default path is not writable.

For HTTPS Nginx examples serving MyTodos either at `/` or under `/mytodos`, see [docs/nginx.md](./docs/nginx.md). The subpath option also requires setting `MYTODOS_BASE_PATH=/mytodos` in the service environment.

## Android app

The Android app is a small WebView wrapper around the existing responsive website. On first launch, enter the server's HTTPS URL; it is saved on the device, and the existing MyTodos sign-in and list features are displayed. The Android sign-in screen also has a **Change server URL** link for switching servers after signing out. The URL must be reachable from the phone or tablet and use a trusted HTTPS certificate. `localhost` refers to the Android device, not the server.

Build and copy a debug-signed installer to `android/dist/MyTodos.apk`:

```sh
cd android
./gradlew copyDebugApk
```

On local machine, the downloaded Gradle and Android SDK are kept under `$HOME/temp/android-builds`. To build with that cached toolchain:

```sh
ANDROID_HOME=$HOME/temp/android-builds/android-sdk \
ANDROID_SDK_ROOT=$HOME/temp/android-builds/android-sdk \
$HOME/temp/android-builds/gradle/gradle-8.9/bin/gradle copyDebugApk
```

Install that APK on an Android device to try it. This debug build is for personal/testing installs, not Play Store publishing.

## Test

```sh
python3 -m unittest discover -s tests
```

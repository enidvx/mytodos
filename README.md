# MyTodos

A lightweight shared household list app for groceries, chores, and everyday to-dos. Everyone in a household signs in with an account provisioned by the server administrator. Changes are saved in SQLite and pushed live to other open sessions in that household.

## Run

Requires Python 3.10+; there are no third-party packages.

```sh
python3 server.py
```

By default, the app listens on `127.0.0.1:8000` and stores data in `data/mytodos.sqlite3`. Set `MYTODOS_HOST`, `MYTODOS_PORT`, or `MYTODOS_DB` to override these defaults.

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

Sign in with a provisioned username and password. Create grocery, chore, or to-do lists, add items, check them off, and remove items or lists. Other signed-in members of the same household see changes immediately. Household data is isolated from other households.

The app opens in dark mode. Use the toggle in the top-right corner to switch to light mode; your choice is remembered in that browser.

Database queries bind user-provided values as parameters, and list content is rendered as text rather than executable HTML. Malformed API requests are rejected and their connections closed.

For access beyond the same machine, put the app behind an HTTPS reverse proxy, restrict access to trusted users, and set `MYTODOS_COOKIE_SECURE=1` in the server environment. The app itself is intentionally a small single-process service; SQLite provides persistence, while live notifications are shared between its web connections.

## Test

```sh
python3 -m unittest discover -s tests
```

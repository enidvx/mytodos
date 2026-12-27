import argparse
import getpass
import sqlite3
import sys

from server import database, database_path, hash_password, initialize_database


def password_prompt():
    password = getpass.getpass("Password (at least 10 characters): ")
    confirmation = getpass.getpass("Confirm password: ")
    if password != confirmation:
        raise ValueError("Passwords do not match")
    if len(password) < 10:
        raise ValueError("Password must be at least 10 characters")
    return password


def main():
    parser = argparse.ArgumentParser(description="Manage MyTodos households and users")
    parser.add_argument(
        "--db",
        default=None,
        help="SQLite database path (default: MYTODOS_DB or data/mytodos.sqlite3)",
    )
    commands = parser.add_subparsers(dest="command", required=True)

    create_household = commands.add_parser("create-household")
    create_household.add_argument("name")

    create_user = commands.add_parser("create-user")
    create_user.add_argument("username")
    create_user.add_argument("--household", required=True)

    set_password = commands.add_parser("set-password")
    set_password.add_argument("username")

    commands.add_parser("list-households")
    commands.add_parser("list-users")

    args = parser.parse_args()
    path = initialize_database(args.db or database_path())
    try:
        if args.command == "create-household":
            name = args.name.strip()
            if not 1 <= len(name) <= 80:
                raise ValueError("Household name must be 1-80 characters")
            with database(path) as conn:
                conn.execute("INSERT INTO households(name) VALUES (?)", (name,))
            print(f"Created household: {name}")
        elif args.command == "create-user":
            username = args.username.strip()
            household = args.household.strip()
            if not 1 <= len(username) <= 80:
                raise ValueError("Username must be 1-80 characters")
            password = password_prompt()
            with database(path) as conn:
                household_row = conn.execute(
                    "SELECT id FROM households WHERE name = ? COLLATE NOCASE",
                    (household,),
                ).fetchone()
                if household_row is None:
                    raise ValueError(f"Household not found: {household}")
                conn.execute(
                    "INSERT INTO users(household_id, username, password_hash) "
                    "VALUES (?, ?, ?)",
                    (household_row["id"], username, hash_password(password)),
                )
            print(f"Created user {username} in household {household}")
        elif args.command == "set-password":
            password = password_prompt()
            with database(path) as conn:
                cursor = conn.execute(
                    "UPDATE users SET password_hash = ? WHERE username = ? COLLATE NOCASE",
                    (hash_password(password), args.username),
                )
                if cursor.rowcount == 0:
                    raise ValueError(f"User not found: {args.username}")
                conn.execute(
                    "DELETE FROM sessions WHERE user_id = "
                    "(SELECT id FROM users WHERE username = ? COLLATE NOCASE)",
                    (args.username,),
                )
            print(f"Updated password for {args.username}")
        elif args.command == "list-households":
            with database(path) as conn:
                for row in conn.execute("SELECT name FROM households ORDER BY name"):
                    print(row["name"])
        elif args.command == "list-users":
            with database(path) as conn:
                for row in conn.execute(
                    """
                    SELECT users.username, households.name AS household
                    FROM users JOIN households ON households.id = users.household_id
                    ORDER BY households.name, users.username
                    """
                ):
                    print(f"{row['username']}\t{row['household']}")
    except (ValueError, sqlite3.IntegrityError) as error:
        print(f"Error: {error}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

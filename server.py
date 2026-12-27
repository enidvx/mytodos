import hashlib
import json
import logging
import os
import queue
import re
import secrets
import sqlite3
import time
from contextlib import contextmanager
from datetime import date
from http import HTTPStatus
from http.cookies import CookieError, SimpleCookie
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from logging.handlers import RotatingFileHandler
from pathlib import Path
from threading import Lock
from urllib.parse import urlsplit


ROOT = Path(__file__).resolve().parent
STATIC_DIR = ROOT / "static"
SESSION_COOKIE = "mytodos_session"
SESSION_LIFETIME = 14 * 24 * 60 * 60
LIST_KINDS = {"grocery", "chores", "todo"}
BASE_PATH_SEGMENT = re.compile(r"[A-Za-z0-9_-]+\Z")
DATE_FORMAT = re.compile(r"[0-9]{4}-[0-9]{2}-[0-9]{2}\Z")
AUDIT_LOGGER = logging.getLogger("mytodos.audit")
DEFAULT_AUDIT_LOG = Path("/var/log/mytodos/mytodos.log")


def normalize_base_path(value):
    value = value.strip()
    if value in ("", "/"):
        return ""
    if value.endswith("/"):
        value = value[:-1]
    segments = value[1:].split("/") if value.startswith("/") else []
    if not segments or not all(BASE_PATH_SEGMENT.fullmatch(part) for part in segments):
        raise ValueError("MYTODOS_BASE_PATH must be / or a URL path such as /mytodos")
    return "/" + "/".join(segments)


def validate_due_date(value):
    if value is None or value == "":
        return None
    if not isinstance(value, str) or not DATE_FORMAT.fullmatch(value):
        raise ValueError("Deadline must be a valid date in YYYY-MM-DD format")
    try:
        date.fromisoformat(value)
    except ValueError:
        raise ValueError("Deadline must be a valid date in YYYY-MM-DD format")
    return value


def configure_audit_logging(path=None):
    log_path = Path(path or os.environ.get("MYTODOS_LOG_FILE", DEFAULT_AUDIT_LOG))
    log_path.parent.mkdir(parents=True, exist_ok=True)
    handler = RotatingFileHandler(
        log_path,
        maxBytes=5 * 1024 * 1024,
        backupCount=5,
        encoding="utf-8",
    )
    try:
        os.chmod(log_path, 0o640)
    except OSError:
        handler.close()
        raise
    handler.setFormatter(logging.Formatter("%(asctime)s %(message)s"))

    for previous in tuple(AUDIT_LOGGER.handlers):
        AUDIT_LOGGER.removeHandler(previous)
        previous.close()
    AUDIT_LOGGER.setLevel(logging.INFO)
    AUDIT_LOGGER.propagate = False
    AUDIT_LOGGER.addHandler(handler)
    return AUDIT_LOGGER


def log_audit_event(event, user, **details):
    record = {
        "event": event,
        "actor": user["username"],
        "actor_user_id": user["id"],
        "household_id": user["household_id"],
        **details,
    }
    AUDIT_LOGGER.info(
        "%s", json.dumps(record, separators=(",", ":"), ensure_ascii=True)
    )


def database_path():
    return Path(os.environ.get("MYTODOS_DB", ROOT / "data" / "mytodos.sqlite3"))


@contextmanager
def database(path):
    conn = sqlite3.connect(path, timeout=10)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA busy_timeout = 10000")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def initialize_database(path=None):
    path = Path(path or database_path())
    path.parent.mkdir(parents=True, exist_ok=True)
    with database(path) as conn:
        conn.executescript(
            """
            PRAGMA journal_mode = WAL;
            CREATE TABLE IF NOT EXISTS households (
                id INTEGER PRIMARY KEY,
                name TEXT NOT NULL UNIQUE COLLATE NOCASE
            );
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY,
                household_id INTEGER NOT NULL REFERENCES households(id) ON DELETE CASCADE,
                username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                password_hash TEXT NOT NULL
            );
            CREATE TABLE IF NOT EXISTS sessions (
                token_hash TEXT PRIMARY KEY,
                user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
                expires_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS lists (
                id INTEGER PRIMARY KEY,
                household_id INTEGER NOT NULL REFERENCES households(id) ON DELETE CASCADE,
                name TEXT NOT NULL,
                kind TEXT NOT NULL CHECK (kind IN ('grocery', 'chores', 'todo')),
                due_date TEXT,
                created_at INTEGER NOT NULL
            );
            CREATE TABLE IF NOT EXISTS items (
                id INTEGER PRIMARY KEY,
                list_id INTEGER NOT NULL REFERENCES lists(id) ON DELETE CASCADE,
                text TEXT NOT NULL,
                completed INTEGER NOT NULL DEFAULT 0 CHECK (completed IN (0, 1)),
                sort_order INTEGER NOT NULL DEFAULT 0,
                created_at INTEGER NOT NULL
            );
            CREATE INDEX IF NOT EXISTS lists_household_idx ON lists(household_id);
            CREATE INDEX IF NOT EXISTS items_list_idx ON items(list_id);
            CREATE INDEX IF NOT EXISTS sessions_expiry_idx ON sessions(expires_at);
            """
        )
        list_columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(lists)")
        }
        if "due_date" not in list_columns:
            conn.execute("ALTER TABLE lists ADD COLUMN due_date TEXT")
        item_columns = {
            row["name"] for row in conn.execute("PRAGMA table_info(items)")
        }
        if "sort_order" not in item_columns:
            conn.execute(
                "ALTER TABLE items ADD COLUMN sort_order INTEGER NOT NULL DEFAULT 0"
            )
            rows = conn.execute(
                "SELECT id, list_id FROM items ORDER BY list_id, created_at, id"
            ).fetchall()
            positions = {}
            updates = []
            for row in rows:
                position = positions.get(row["list_id"], 0)
                updates.append((position, row["id"]))
                positions[row["list_id"]] = position + 1
            conn.executemany(
                "UPDATE items SET sort_order = ? WHERE id = ?",
                updates,
            )
        conn.execute(
            "CREATE INDEX IF NOT EXISTS items_list_order_idx "
            "ON items(list_id, sort_order, created_at, id)"
        )
    return path


def hash_password(password, salt=None):
    salt = salt or secrets.token_bytes(16)
    digest = hashlib.scrypt(password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1)
    return f"scrypt${salt.hex()}${digest.hex()}"


def verify_password(password, stored_hash):
    try:
        algorithm, salt_hex, digest_hex = stored_hash.split("$")
        if algorithm != "scrypt":
            return False
        salt = bytes.fromhex(salt_hex)
        expected = bytes.fromhex(digest_hex)
        actual = hashlib.scrypt(
            password.encode("utf-8"), salt=salt, n=2**14, r=8, p=1
        )
        return secrets.compare_digest(actual, expected)
    except (ValueError, TypeError):
        return False


class EventHub:
    def __init__(self):
        self._lock = Lock()
        self._subscribers = {}

    def subscribe(self, household_id):
        subscriber = queue.Queue(maxsize=1)
        with self._lock:
            self._subscribers.setdefault(household_id, set()).add(subscriber)
        return subscriber

    def unsubscribe(self, household_id, subscriber):
        with self._lock:
            subscribers = self._subscribers.get(household_id)
            if subscribers:
                subscribers.discard(subscriber)
                if not subscribers:
                    del self._subscribers[household_id]

    def publish(self, household_id):
        with self._lock:
            subscribers = tuple(self._subscribers.get(household_id, ()))
        for subscriber in subscribers:
            try:
                subscriber.put_nowait(True)
            except queue.Full:
                pass


class HouseholdHandler(BaseHTTPRequestHandler):
    server_version = "MyTodos/1.0"
    protocol_version = "HTTP/1.1"

    @property
    def db_path(self):
        return self.server.db_path

    @property
    def event_hub(self):
        return self.server.event_hub

    @property
    def base_path(self):
        return self.server.base_path

    def _application_path(self):
        path = urlsplit(self.path).path
        if not self.base_path:
            return path
        if path == self.base_path:
            return ""
        if path.startswith(self.base_path + "/"):
            return path[len(self.base_path):]
        return None

    def _redirect_to_base_slash(self):
        self.send_response(HTTPStatus.PERMANENT_REDIRECT)
        self.send_header("Location", self.base_path + "/")
        self.send_header("Content-Length", "0")
        self.send_header("Cache-Control", "no-store")
        self._security_headers()
        self.end_headers()

    def log_message(self, fmt, *args):
        print("%s - %s" % (self.address_string(), fmt % args))

    def _security_headers(self):
        self.send_header("X-Content-Type-Options", "nosniff")
        self.send_header("Referrer-Policy", "same-origin")
        self.send_header(
            "Content-Security-Policy",
            "default-src 'self'; script-src 'self'; style-src 'self'; "
            "connect-src 'self'; img-src 'self' data:; base-uri 'none'; "
            "frame-ancestors 'none'; form-action 'self'",
        )

    def _json(self, status, body, headers=None):
        payload = json.dumps(body, separators=(",", ":")).encode("utf-8")
        if status >= HTTPStatus.BAD_REQUEST:
            self.close_connection = True
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(payload)))
        self.send_header("Cache-Control", "no-store")
        if status >= HTTPStatus.BAD_REQUEST:
            self.send_header("Connection", "close")
        self._security_headers()
        for key, value in (headers or {}).items():
            self.send_header(key, value)
        self.end_headers()
        self.wfile.write(payload)

    def _body(self):
        try:
            length = int(self.headers.get("Content-Length", "0"))
        except ValueError:
            raise ValueError("Invalid request length")
        if length < 0 or length > 1024 * 1024:
            raise ValueError("Request body is too large")
        if self.headers.get_content_type() != "application/json":
            raise ValueError("Expected a JSON request")
        try:
            data = json.loads(self.rfile.read(length))
        except (json.JSONDecodeError, UnicodeDecodeError):
            raise ValueError("Invalid JSON")
        if not isinstance(data, dict):
            raise ValueError("Expected a JSON object")
        return data

    def _require_same_origin(self):
        origin = self.headers.get("Origin")
        if origin and urlsplit(origin).netloc.lower() != self.headers.get(
            "Host", ""
        ).lower():
            self._json(HTTPStatus.FORBIDDEN, {"error": "Cross-origin request denied"})
            return False
        return True

    def _user(self):
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
            token = cookie[SESSION_COOKIE].value
        except (KeyError, CookieError):
            return None
        if not token:
            return None
        token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
        with database(self.db_path) as conn:
            return conn.execute(
                """
                SELECT users.id, users.username, users.household_id,
                       households.name AS household_name
                FROM sessions
                JOIN users ON users.id = sessions.user_id
                JOIN households ON households.id = users.household_id
                WHERE sessions.token_hash = ? AND sessions.expires_at > ?
                """,
                (token_hash, int(time.time())),
            ).fetchone()

    def _require_user(self):
        user = self._user()
        if user is None:
            self._json(HTTPStatus.UNAUTHORIZED, {"error": "Sign in to continue"})
        return user

    def do_GET(self):
        path = self._application_path()
        if path is None:
            self._json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            return
        if path == "":
            self._redirect_to_base_slash()
            return
        if path.startswith("/api/"):
            user = self._require_user()
            if user is None:
                return
            if path == "/api/me":
                self._json(
                    HTTPStatus.OK,
                    {
                        "username": user["username"],
                        "household": user["household_name"],
                    },
                )
            elif path == "/api/lists":
                self._get_lists(user["household_id"])
            elif path == "/api/events":
                self._events(user["household_id"])
            else:
                self._json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            return
        self._static(path)

    def do_POST(self):
        if not self._require_same_origin():
            return
        path = self._application_path()
        if path is None or path == "":
            self._json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            return
        if path == "/api/login":
            self._login()
            return
        if path == "/api/logout":
            self._logout()
            return
        user = self._require_user()
        if user is None:
            return
        if path == "/api/lists":
            self._create_list(user)
        else:
            match = re.fullmatch(r"/api/lists/(\d+)/items", path)
            if match:
                self._create_item(user, int(match.group(1)))
            else:
                self._json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

    def do_PATCH(self):
        if not self._require_same_origin():
            return
        path = self._application_path()
        if path is None or path == "":
            self._json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            return
        user = self._require_user()
        if user is None:
            return
        reorder_match = re.fullmatch(r"/api/lists/(\d+)/items/order", path)
        list_match = re.fullmatch(r"/api/lists/(\d+)", path)
        item_match = re.fullmatch(r"/api/items/(\d+)", path)
        if reorder_match:
            self._reorder_items(user, int(reorder_match.group(1)))
        elif list_match:
            self._update_list(user, int(list_match.group(1)))
        elif item_match:
            self._update_item(user, int(item_match.group(1)))
        else:
            self._json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

    def do_DELETE(self):
        if not self._require_same_origin():
            return
        path = self._application_path()
        if path is None or path == "":
            self._json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            return
        user = self._require_user()
        if user is None:
            return
        list_match = re.fullmatch(r"/api/lists/(\d+)", path)
        item_match = re.fullmatch(r"/api/items/(\d+)", path)
        if list_match:
            self._delete_list(user, int(list_match.group(1)))
        elif item_match:
            self._delete_item(user, int(item_match.group(1)))
        else:
            self._json(HTTPStatus.NOT_FOUND, {"error": "Not found"})

    def _login(self):
        try:
            data = self._body()
        except ValueError as error:
            self._json(HTTPStatus.BAD_REQUEST, {"error": str(error)})
            return
        username = data.get("username")
        password = data.get("password")
        if not isinstance(username, str) or not isinstance(password, str):
            self._json(HTTPStatus.BAD_REQUEST, {"error": "Username and password required"})
            return
        with database(self.db_path) as conn:
            row = conn.execute(
                "SELECT id, password_hash FROM users WHERE username = ? COLLATE NOCASE",
                (username.strip(),),
            ).fetchone()
            if row is None or not verify_password(password, row["password_hash"]):
                self._json(HTTPStatus.UNAUTHORIZED, {"error": "Invalid username or password"})
                return
            token = secrets.token_urlsafe(32)
            conn.execute(
                "INSERT INTO sessions(token_hash, user_id, expires_at) VALUES (?, ?, ?)",
                (
                    hashlib.sha256(token.encode("utf-8")).hexdigest(),
                    row["id"],
                    int(time.time()) + SESSION_LIFETIME,
                ),
            )
        secure = "; Secure" if os.environ.get("MYTODOS_COOKIE_SECURE") == "1" else ""
        cookie_path = self.base_path + "/" if self.base_path else "/"
        self._json(
            HTTPStatus.OK,
            {"ok": True},
            {
                "Set-Cookie": (
                    f"{SESSION_COOKIE}={token}; HttpOnly; Path={cookie_path}; SameSite=Lax; "
                    f"Max-Age={SESSION_LIFETIME}{secure}"
                )
            },
        )

    def _logout(self):
        cookie = SimpleCookie()
        try:
            cookie.load(self.headers.get("Cookie", ""))
            token = cookie[SESSION_COOKIE].value
        except (KeyError, CookieError):
            token = None
        if token:
            token_hash = hashlib.sha256(token.encode("utf-8")).hexdigest()
            with database(self.db_path) as conn:
                conn.execute("DELETE FROM sessions WHERE token_hash = ?", (token_hash,))
        cookie_path = self.base_path + "/" if self.base_path else "/"
        self._json(
            HTTPStatus.OK,
            {"ok": True},
            {
                "Set-Cookie": (
                    f"{SESSION_COOKIE}=; HttpOnly; Path={cookie_path}; SameSite=Lax; Max-Age=0"
                )
            },
        )

    def _get_lists(self, household_id):
        with database(self.db_path) as conn:
            rows = conn.execute(
                """
                SELECT lists.id AS list_id, lists.name, lists.kind, lists.due_date,
                       items.id AS item_id, items.text, items.completed
                FROM lists
                LEFT JOIN items ON items.list_id = lists.id
                WHERE lists.household_id = ?
                ORDER BY lists.created_at, lists.id,
                         items.sort_order, items.created_at, items.id
                """,
                (household_id,),
            ).fetchall()
        lists = {}
        for row in rows:
            item = (
                {
                    "id": row["item_id"],
                    "text": row["text"],
                    "completed": bool(row["completed"]),
                }
                if row["item_id"] is not None
                else None
            )
            if row["list_id"] not in lists:
                lists[row["list_id"]] = {
                    "id": row["list_id"],
                    "name": row["name"],
                    "kind": row["kind"],
                    "dueDate": row["due_date"],
                    "items": [],
                }
            if item:
                lists[row["list_id"]]["items"].append(item)
        self._json(HTTPStatus.OK, list(lists.values()))

    def _create_list(self, user):
        try:
            data = self._body()
        except ValueError as error:
            self._json(HTTPStatus.BAD_REQUEST, {"error": str(error)})
            return
        name = data.get("name")
        kind = data.get("kind")
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
            self._json(HTTPStatus.BAD_REQUEST, {"error": "List name must be 1-80 characters"})
            return
        if kind not in LIST_KINDS:
            self._json(HTTPStatus.BAD_REQUEST, {"error": "Choose grocery, chores, or todo"})
            return
        try:
            due_date = validate_due_date(data.get("dueDate"))
        except ValueError as error:
            self._json(HTTPStatus.BAD_REQUEST, {"error": str(error)})
            return
        with database(self.db_path) as conn:
            cursor = conn.execute(
                "INSERT INTO lists(household_id, name, kind, due_date, created_at) "
                "VALUES (?, ?, ?, ?, ?)",
                (user["household_id"], name.strip(), kind, due_date, int(time.time())),
            )
            list_id = cursor.lastrowid
        log_audit_event(
            "list.created",
            user,
            list_id=list_id,
            kind=kind,
            deadline_set=due_date is not None,
        )
        self.event_hub.publish(user["household_id"])
        self._json(HTTPStatus.CREATED, {"id": list_id})

    def _update_list(self, user, list_id):
        try:
            data = self._body()
        except ValueError as error:
            self._json(HTTPStatus.BAD_REQUEST, {"error": str(error)})
            return
        name = data.get("name")
        if not isinstance(name, str) or not 1 <= len(name.strip()) <= 80:
            self._json(HTTPStatus.BAD_REQUEST, {"error": "List name must be 1-80 characters"})
            return
        with database(self.db_path) as conn:
            cursor = conn.execute(
                "UPDATE lists SET name = ? WHERE id = ? AND household_id = ?",
                (name.strip(), list_id, user["household_id"]),
            )
        if cursor.rowcount == 0:
            self._json(HTTPStatus.NOT_FOUND, {"error": "List not found"})
            return
        log_audit_event("list.renamed", user, list_id=list_id)
        self.event_hub.publish(user["household_id"])
        self._json(HTTPStatus.OK, {"ok": True})

    def _delete_list(self, user, list_id):
        with database(self.db_path) as conn:
            cursor = conn.execute(
                "DELETE FROM lists WHERE id = ? AND household_id = ?",
                (list_id, user["household_id"]),
            )
        if cursor.rowcount == 0:
            self._json(HTTPStatus.NOT_FOUND, {"error": "List not found"})
            return
        log_audit_event("list.deleted", user, list_id=list_id)
        self.event_hub.publish(user["household_id"])
        self._json(HTTPStatus.OK, {"ok": True})

    def _create_item(self, user, list_id):
        try:
            data = self._body()
        except ValueError as error:
            self._json(HTTPStatus.BAD_REQUEST, {"error": str(error)})
            return
        if "dueDate" in data:
            self._json(
                HTTPStatus.BAD_REQUEST,
                {"error": "Deadlines belong to lists, not items"},
            )
            return
        text = data.get("text")
        if not isinstance(text, str) or not 1 <= len(text.strip()) <= 300:
            self._json(HTTPStatus.BAD_REQUEST, {"error": "Item must be 1-300 characters"})
            return
        with database(self.db_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            belongs = conn.execute(
                "SELECT 1 FROM lists WHERE id = ? AND household_id = ?",
                (list_id, user["household_id"]),
            ).fetchone()
            if belongs is None:
                self._json(HTTPStatus.NOT_FOUND, {"error": "List not found"})
                return
            next_order = conn.execute(
                "SELECT COALESCE(MAX(sort_order), -1) + 1 "
                "FROM items WHERE list_id = ?",
                (list_id,),
            ).fetchone()[0]
            cursor = conn.execute(
                "INSERT INTO items(list_id, text, sort_order, created_at) "
                "VALUES (?, ?, ?, ?)",
                (list_id, text.strip(), next_order, int(time.time())),
            )
            item_id = cursor.lastrowid
        log_audit_event(
            "item.created",
            user,
            item_id=item_id,
            list_id=list_id,
        )
        self.event_hub.publish(user["household_id"])
        self._json(HTTPStatus.CREATED, {"id": item_id})

    def _reorder_items(self, user, list_id):
        try:
            data = self._body()
        except ValueError as error:
            self._json(HTTPStatus.BAD_REQUEST, {"error": str(error)})
            return
        item_ids = data.get("itemIds")
        if not isinstance(item_ids, list) or any(
            type(item_id) is not int or item_id < 1 for item_id in item_ids
        ):
            self._json(HTTPStatus.BAD_REQUEST, {"error": "itemIds must be a list of item IDs"})
            return

        with database(self.db_path) as conn:
            conn.execute("BEGIN IMMEDIATE")
            belongs = conn.execute(
                "SELECT 1 FROM lists WHERE id = ? AND household_id = ?",
                (list_id, user["household_id"]),
            ).fetchone()
            if belongs is None:
                self._json(HTTPStatus.NOT_FOUND, {"error": "List not found"})
                return
            current_ids = [
                row["id"]
                for row in conn.execute(
                    "SELECT id FROM items WHERE list_id = ? "
                    "ORDER BY sort_order, created_at, id",
                    (list_id,),
                )
            ]
            if len(item_ids) != len(set(item_ids)) or set(item_ids) != set(current_ids):
                self._json(
                    HTTPStatus.BAD_REQUEST,
                    {"error": "itemIds must contain every item in the list exactly once"},
                )
                return
            changed = item_ids != current_ids
            if changed:
                conn.executemany(
                    "UPDATE items SET sort_order = ? WHERE id = ? AND list_id = ?",
                    (
                        (position, item_id, list_id)
                        for position, item_id in enumerate(item_ids)
                    ),
                )
        if changed:
            log_audit_event(
                "items.reordered",
                user,
                list_id=list_id,
                item_count=len(item_ids),
            )
            self.event_hub.publish(user["household_id"])
        self._json(HTTPStatus.OK, {"ok": True})

    def _update_item(self, user, item_id):
        try:
            data = self._body()
        except ValueError as error:
            self._json(HTTPStatus.BAD_REQUEST, {"error": str(error)})
            return
        if "dueDate" in data:
            self._json(
                HTTPStatus.BAD_REQUEST,
                {"error": "Deadlines belong to lists, not items"},
            )
            return
        fields = []
        values = []
        if "completed" in data:
            if not isinstance(data["completed"], bool):
                self._json(HTTPStatus.BAD_REQUEST, {"error": "completed must be true or false"})
                return
            fields.append("completed = ?")
            values.append(int(data["completed"]))
        if "text" in data:
            text = data["text"]
            if not isinstance(text, str) or not 1 <= len(text.strip()) <= 300:
                self._json(HTTPStatus.BAD_REQUEST, {"error": "Item must be 1-300 characters"})
                return
            fields.append("text = ?")
            values.append(text.strip())
        if not fields:
            self._json(HTTPStatus.BAD_REQUEST, {"error": "No item changes provided"})
            return
        values.extend((item_id, user["household_id"]))
        with database(self.db_path) as conn:
            cursor = conn.execute(
                "UPDATE items SET "
                + ", ".join(fields)
                + " WHERE items.id = ? AND items.list_id IN "
                "(SELECT id FROM lists WHERE household_id = ?)",
                values,
            )
        if cursor.rowcount == 0:
            self._json(HTTPStatus.NOT_FOUND, {"error": "Item not found"})
            return
        log_audit_event(
            "item.updated",
            user,
            item_id=item_id,
            changes=",".join(field.split(" = ", 1)[0] for field in fields),
            completed=data.get("completed"),
        )
        self.event_hub.publish(user["household_id"])
        self._json(HTTPStatus.OK, {"ok": True})

    def _delete_item(self, user, item_id):
        with database(self.db_path) as conn:
            cursor = conn.execute(
                """
                DELETE FROM items
                WHERE id = ? AND list_id IN
                    (SELECT id FROM lists WHERE household_id = ?)
                """,
                (item_id, user["household_id"]),
            )
        if cursor.rowcount == 0:
            self._json(HTTPStatus.NOT_FOUND, {"error": "Item not found"})
            return
        log_audit_event("item.deleted", user, item_id=item_id)
        self.event_hub.publish(user["household_id"])
        self._json(HTTPStatus.OK, {"ok": True})

    def _events(self, household_id):
        subscriber = self.event_hub.subscribe(household_id)
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", "text/event-stream; charset=utf-8")
        self.send_header("Cache-Control", "no-cache")
        self.send_header("Connection", "keep-alive")
        self._security_headers()
        self.end_headers()
        try:
            self.wfile.write(b": connected\n\n")
            self.wfile.flush()
            while True:
                try:
                    subscriber.get(timeout=15)
                    self.wfile.write(b"event: refresh\ndata: {}\n\n")
                except queue.Empty:
                    self.wfile.write(b": keep-alive\n\n")
                self.wfile.flush()
        except (BrokenPipeError, ConnectionResetError, TimeoutError):
            pass
        finally:
            self.event_hub.unsubscribe(household_id, subscriber)

    def _static(self, path):
        files = {
            "/": "index.html",
            "/index.html": "index.html",
            "/app.js": "app.js",
            "/style.css": "style.css",
        }
        filename = files.get(path)
        if filename is None:
            self._json(HTTPStatus.NOT_FOUND, {"error": "Not found"})
            return
        content_type = "text/html; charset=utf-8" if filename.endswith(".html") else (
            "text/javascript; charset=utf-8"
            if filename.endswith(".js")
            else "text/css; charset=utf-8"
        )
        content = (STATIC_DIR / filename).read_bytes()
        if filename == "index.html":
            content = content.replace(b"__BASE_PATH__", self.base_path.encode("ascii"))
        self.send_response(HTTPStatus.OK)
        self.send_header("Content-Type", content_type)
        self.send_header("Content-Length", str(len(content)))
        self._security_headers()
        self.end_headers()
        self.wfile.write(content)


class HouseholdServer(ThreadingHTTPServer):
    daemon_threads = True
    allow_reuse_address = True


def make_server(host="127.0.0.1", port=8000, path=None, base_path=""):
    base_path = normalize_base_path(base_path)
    db_path = initialize_database(path)
    httpd = HouseholdServer((host, port), HouseholdHandler)
    httpd.db_path = db_path
    httpd.event_hub = EventHub()
    httpd.base_path = base_path
    return httpd


def main():
    host = os.environ.get("MYTODOS_HOST", "127.0.0.1")
    port = int(os.environ.get("MYTODOS_PORT", "8000"))
    base_path = os.environ.get("MYTODOS_BASE_PATH", "")
    configure_audit_logging()
    httpd = make_server(host, port, base_path=base_path)
    print(f"MyTodos listening on http://{host}:{port}")
    try:
        httpd.serve_forever()
    except KeyboardInterrupt:
        print("\nShutting down")
    finally:
        httpd.server_close()


if __name__ == "__main__":
    main()

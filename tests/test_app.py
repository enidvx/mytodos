import http.client
import json
import socket
import sqlite3
import tempfile
import threading
import unittest
from pathlib import Path

from server import (
    configure_audit_logging,
    database,
    hash_password,
    initialize_database,
    make_server,
)


class AppTestCase(unittest.TestCase):
    def setUp(self):
        self.temp_dir = tempfile.TemporaryDirectory()
        self.db_path = Path(self.temp_dir.name) / "test.sqlite3"
        initialize_database(self.db_path)
        with database(self.db_path) as conn:
            conn.execute("INSERT INTO households(name) VALUES (?)", ("Home",))
            conn.execute(
                "INSERT INTO users(household_id, username, password_hash) "
                "VALUES (1, ?, ?)",
                ("alice", hash_password("correct horse battery staple")),
            )
            conn.execute(
                "INSERT INTO users(household_id, username, password_hash) "
                "VALUES (1, ?, ?)",
                ("carol", hash_password("family member password")),
            )
            conn.execute("INSERT INTO households(name) VALUES (?)", ("Other Home",))
            conn.execute(
                "INSERT INTO users(household_id, username, password_hash) "
                "VALUES (2, ?, ?)",
                ("bob", hash_password("another correct password")),
            )
        self.server = make_server("127.0.0.1", 0, self.db_path)
        self.thread = threading.Thread(target=self.server.serve_forever, daemon=True)
        self.thread.start()
        self.port = self.server.server_address[1]

    def tearDown(self):
        self.server.shutdown()
        self.server.server_close()
        self.thread.join(timeout=2)
        self.temp_dir.cleanup()

    def request(self, method, path, body=None, cookie=None, port=None):
        connection = http.client.HTTPConnection(
            "127.0.0.1", port or self.port, timeout=3
        )
        headers = {}
        if body is not None:
            headers["Content-Type"] = "application/json"
        if cookie:
            headers["Cookie"] = cookie
        connection.request(
            method,
            path,
            body=json.dumps(body) if body is not None else None,
            headers=headers,
        )
        response = connection.getresponse()
        payload = response.read()
        result = json.loads(payload) if response.getheader("Content-Type", "").startswith(
            "application/json"
        ) else payload
        response_headers = dict(response.getheaders())
        connection.close()
        return response.status, result, response_headers

    def login(self, username, password):
        status, _, headers = self.request(
            "POST", "/api/login", {"username": username, "password": password}
        )
        self.assertEqual(status, 200)
        return headers["Set-Cookie"].split(";", 1)[0]

    def test_login_and_shared_list_item_lifecycle(self):
        alice = self.login("alice", "correct horse battery staple")
        status, me, _ = self.request("GET", "/api/me", cookie=alice)
        self.assertEqual(status, 200)
        self.assertEqual(me, {"username": "alice", "household": "Home"})

        status, created, _ = self.request(
            "POST", "/api/lists", {"name": "Groceries", "kind": "grocery"}, alice
        )
        self.assertEqual(status, 201)
        list_id = created["id"]
        status, created_item, _ = self.request(
            "POST", f"/api/lists/{list_id}/items", {"text": "Apples"}, alice
        )
        self.assertEqual(status, 201)
        item_id = created_item["id"]

        status, lists, _ = self.request("GET", "/api/lists", cookie=alice)
        self.assertEqual(status, 200)
        self.assertIsNone(lists[0]["dueDate"])
        self.assertEqual(
            lists[0]["items"],
            [{"id": item_id, "text": "Apples", "completed": False}],
        )

        bob = self.login("bob", "another correct password")
        status, other_lists, _ = self.request("GET", "/api/lists", cookie=bob)
        self.assertEqual(status, 200)
        self.assertEqual(other_lists, [])
        status, _, _ = self.request(
            "PATCH", f"/api/items/{item_id}", {"completed": True}, bob
        )
        self.assertEqual(status, 404)

        status, _, _ = self.request(
            "PATCH", f"/api/items/{item_id}", {"completed": True}, alice
        )
        self.assertEqual(status, 200)
        status, _, _ = self.request("DELETE", f"/api/items/{item_id}", cookie=alice)
        self.assertEqual(status, 200)
        status, _, _ = self.request("DELETE", f"/api/lists/{list_id}", cookie=alice)
        self.assertEqual(status, 200)

    def test_item_order_is_persistent_and_validated(self):
        alice = self.login("alice", "correct horse battery staple")
        status, created_list, _ = self.request(
            "POST", "/api/lists", {"name": "Groceries", "kind": "grocery"}, alice
        )
        list_id = created_list["id"]
        item_ids = []
        for text in ("Apples", "Bread", "Milk"):
            status, created_item, _ = self.request(
                "POST", f"/api/lists/{list_id}/items", {"text": text}, alice
            )
            self.assertEqual(status, 201)
            item_ids.append(created_item["id"])

        new_order = [item_ids[2], item_ids[0], item_ids[1]]
        status, _, _ = self.request(
            "PATCH",
            f"/api/lists/{list_id}/items/order",
            {"itemIds": new_order},
            alice,
        )
        self.assertEqual(status, 200)
        status, lists, _ = self.request("GET", "/api/lists", cookie=alice)
        self.assertEqual(status, 200)
        self.assertEqual(
            [item["id"] for item in lists[0]["items"]],
            new_order,
        )

        status, _, _ = self.request(
            "POST", f"/api/lists/{list_id}/items", {"text": "Tea"}, alice
        )
        self.assertEqual(status, 201)
        status, lists, _ = self.request("GET", "/api/lists", cookie=alice)
        self.assertEqual(
            [item["text"] for item in lists[0]["items"]],
            ["Milk", "Apples", "Bread", "Tea"],
        )

        for invalid_order in ([item_ids[0]], [item_ids[0], item_ids[0], item_ids[1]]):
            status, _, _ = self.request(
                "PATCH",
                f"/api/lists/{list_id}/items/order",
                {"itemIds": invalid_order},
                alice,
            )
            self.assertEqual(status, 400)
        bob = self.login("bob", "another correct password")
        status, _, _ = self.request(
            "PATCH",
            f"/api/lists/{list_id}/items/order",
            {"itemIds": new_order + [lists[0]["items"][-1]["id"]]},
            bob,
        )
        self.assertEqual(status, 404)

    def test_successful_list_and_item_changes_are_audited_without_content(self):
        log_path = Path(self.temp_dir.name) / "logs" / "mytodos.log"
        logger = configure_audit_logging(log_path)

        def close_audit_handlers():
            for handler in tuple(logger.handlers):
                logger.removeHandler(handler)
                handler.close()

        self.addCleanup(close_audit_handlers)
        alice = self.login("alice", "correct horse battery staple")
        _, created_list, _ = self.request(
            "POST",
            "/api/lists",
            {"name": "Private list title", "kind": "grocery"},
            alice,
        )
        list_id = created_list["id"]
        self.request(
            "PATCH",
            f"/api/lists/{list_id}",
            {"name": "Renamed private list"},
            alice,
        )
        _, created_item, _ = self.request(
            "POST",
            f"/api/lists/{list_id}/items",
            {"text": "Private item text"},
            alice,
        )
        item_id = created_item["id"]
        _, second_item, _ = self.request(
            "POST",
            f"/api/lists/{list_id}/items",
            {"text": "Another private item"},
            alice,
        )
        self.request(
            "PATCH",
            f"/api/lists/{list_id}/items/order",
            {"itemIds": [second_item["id"], item_id]},
            alice,
        )
        self.request(
            "PATCH",
            f"/api/items/{item_id}",
            {"completed": True, "text": "Updated private text"},
            alice,
        )
        self.request("DELETE", f"/api/items/{item_id}", cookie=alice)
        self.request("DELETE", f"/api/items/{second_item['id']}", cookie=alice)
        self.request("DELETE", f"/api/lists/{list_id}", cookie=alice)

        records = [
            json.loads(line[line.index("{"):])
            for line in log_path.read_text(encoding="utf-8").splitlines()
        ]
        self.assertEqual(
            [record["event"] for record in records],
            [
                "list.created",
                "list.renamed",
                "item.created",
                "item.created",
                "items.reordered",
                "item.updated",
                "item.deleted",
                "item.deleted",
                "list.deleted",
            ],
        )
        self.assertTrue(all(record["actor"] == "alice" for record in records))
        updated_item = next(record for record in records if record["event"] == "item.updated")
        self.assertEqual(updated_item["changes"], "completed,text")
        self.assertTrue(updated_item["completed"])
        log_text = log_path.read_text(encoding="utf-8")
        for private_value in (
            "correct horse battery staple",
            "Private list title",
            "Renamed private list",
            "Private item text",
            "Another private item",
            "Updated private text",
        ):
            self.assertNotIn(private_value, log_text)

    def test_invalid_credentials_and_unauthenticated_api(self):
        status, _, _ = self.request(
            "POST", "/api/login", {"username": "alice", "password": "wrong"}
        )
        self.assertEqual(status, 401)
        status, _, _ = self.request(
            "POST",
            "/api/login",
            {"username": "' OR 1=1 --", "password": "' OR 1=1 --"},
        )
        self.assertEqual(status, 401)
        status, _, _ = self.request("GET", "/api/lists")
        self.assertEqual(status, 401)

    def test_malformed_request_body_cannot_become_a_second_request(self):
        request = (
            f"POST /api/login HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{self.port}\r\n"
            "Content-Type: application/json\r\n"
            "Connection: keep-alive\r\n\r\n"
            "{}POST /api/login HTTP/1.1\r\n"
            f"Host: 127.0.0.1:{self.port}\r\n\r\n"
        ).encode("ascii")
        with socket.create_connection(("127.0.0.1", self.port), timeout=3) as client:
            client.sendall(request)
            client.shutdown(socket.SHUT_WR)
            response = bytearray()
            while chunk := client.recv(4096):
                response.extend(chunk)

        self.assertIn(b"HTTP/1.1 400", response)
        self.assertIn(b"Connection: close", response)
        self.assertNotIn(b"501 Unsupported method", response)

    def test_sql_injection_payload_is_stored_as_data(self):
        alice = self.login("alice", "correct horse battery staple")
        payload = "'; DROP TABLE users; --"
        status, created, _ = self.request(
            "POST", "/api/lists", {"name": payload, "kind": "todo"}, alice
        )
        self.assertEqual(status, 201)

        status, lists, _ = self.request("GET", "/api/lists", cookie=alice)
        self.assertEqual(status, 200)
        self.assertEqual(lists[0]["id"], created["id"])
        self.assertEqual(lists[0]["name"], payload)

        status, me, _ = self.request("GET", "/api/me", cookie=alice)
        self.assertEqual(status, 200)
        self.assertEqual(me["username"], "alice")

    def test_rejects_invalid_list_and_item_values(self):
        alice = self.login("alice", "correct horse battery staple")
        status, _, _ = self.request(
            "POST", "/api/lists", {"name": "   ", "kind": "grocery"}, alice
        )
        self.assertEqual(status, 400)
        status, _, _ = self.request(
            "POST", "/api/lists", {"name": "Groceries", "kind": "unknown"}, alice
        )
        self.assertEqual(status, 400)

    def test_list_deadlines_are_validated_and_returned(self):
        alice = self.login("alice", "correct horse battery staple")
        status, created_list, _ = self.request(
            "POST",
            "/api/lists",
            {"name": "Errands", "kind": "todo", "dueDate": "2040-02-29"},
            alice,
        )
        self.assertEqual(status, 201)
        list_id = created_list["id"]

        status, _, _ = self.request(
            "POST",
            "/api/lists",
            {"name": "Invalid date", "kind": "todo", "dueDate": "2041-02-29"},
            alice,
        )
        self.assertEqual(status, 400)

        status, created_item, _ = self.request(
            "POST", f"/api/lists/{list_id}/items", {"text": "Pick up parcel"}, alice
        )
        self.assertEqual(status, 201)
        status, _, _ = self.request(
            "POST",
            f"/api/lists/{list_id}/items",
            {"text": "Item deadline", "dueDate": "2040-02-29"},
            alice,
        )
        self.assertEqual(status, 400)
        status, _, _ = self.request(
            "PATCH",
            f"/api/items/{created_item['id']}",
            {"dueDate": "2040-02-29"},
            alice,
        )
        self.assertEqual(status, 400)
        status, lists, _ = self.request("GET", "/api/lists", cookie=alice)
        self.assertEqual(status, 200)
        self.assertEqual(lists[0]["dueDate"], "2040-02-29")
        self.assertEqual(len(lists[0]["items"]), 1)
        self.assertEqual(lists[0]["items"][0]["text"], "Pick up parcel")
        self.assertNotIn("dueDate", lists[0]["items"][0])

    def test_database_migrates_list_deadline_and_preserves_item_data(self):
        legacy_path = Path(self.temp_dir.name) / "legacy.sqlite3"
        with sqlite3.connect(legacy_path) as conn:
            conn.executescript(
                """
                CREATE TABLE households (
                    id INTEGER PRIMARY KEY,
                    name TEXT NOT NULL UNIQUE COLLATE NOCASE
                );
                CREATE TABLE lists (
                    id INTEGER PRIMARY KEY,
                    household_id INTEGER NOT NULL REFERENCES households(id),
                    name TEXT NOT NULL,
                    kind TEXT NOT NULL,
                    created_at INTEGER NOT NULL
                );
                CREATE TABLE items (
                    id INTEGER PRIMARY KEY,
                    list_id INTEGER NOT NULL REFERENCES lists(id),
                    text TEXT NOT NULL,
                    completed INTEGER NOT NULL DEFAULT 0,
                    due_date TEXT,
                    created_at INTEGER NOT NULL
                );
                INSERT INTO households VALUES (1, 'Home');
                INSERT INTO lists VALUES (1, 1, 'Groceries', 'grocery', 1);
                INSERT INTO items VALUES (1, 1, 'Apples', 0, '2040-02-29', 1);
                INSERT INTO items VALUES (2, 1, 'Bread', 0, NULL, 2);
                """
            )

        initialize_database(legacy_path)
        with database(legacy_path) as conn:
            list_columns = {row["name"] for row in conn.execute("PRAGMA table_info(lists)")}
            item_columns = {row["name"] for row in conn.execute("PRAGMA table_info(items)")}
            row = conn.execute(
                "SELECT lists.due_date, items.text, items.due_date AS old_item_date "
                "FROM lists JOIN items ON items.list_id = lists.id WHERE lists.id = 1"
            ).fetchone()
            ordered_items = conn.execute(
                "SELECT text, sort_order FROM items ORDER BY sort_order"
            ).fetchall()
        self.assertIn("due_date", list_columns)
        self.assertIn("sort_order", item_columns)
        self.assertIsNone(row["due_date"])
        self.assertEqual(row["text"], "Apples")
        self.assertEqual(row["old_item_date"], "2040-02-29")
        self.assertEqual(
            [(item["text"], item["sort_order"]) for item in ordered_items],
            [("Apples", 0), ("Bread", 1)],
        )

    def test_other_household_member_receives_live_refresh(self):
        alice = self.login("alice", "correct horse battery staple")
        carol = self.login("carol", "family member password")

        event_connection = http.client.HTTPConnection(
            "127.0.0.1", self.port, timeout=3
        )
        event_connection.request(
            "GET", "/api/events", headers={"Cookie": carol}
        )
        event_response = event_connection.getresponse()
        self.assertEqual(event_response.status, 200)
        self.assertEqual(event_response.readline(), b": connected\n")
        self.assertEqual(event_response.readline(), b"\n")

        self.request("POST", "/api/lists", {"name": "Shared", "kind": "todo"}, alice)
        self.assertEqual(event_response.readline(), b"event: refresh\n")
        self.assertEqual(event_response.readline(), b"data: {}\n")
        self.assertEqual(event_response.readline(), b"\n")
        event_connection.close()

    def test_base_path_routes_assets_api_and_scopes_session_cookie(self):
        status, root_html, _ = self.request("GET", "/")
        self.assertEqual(status, 200)
        self.assertIn(b'data-base-path=""', root_html)
        self.assertIn(b'href="/style.css"', root_html)

        prefixed_server = make_server(
            "127.0.0.1", 0, self.db_path, base_path="/mytodos"
        )
        prefixed_thread = threading.Thread(
            target=prefixed_server.serve_forever, daemon=True
        )
        prefixed_thread.start()
        prefixed_port = prefixed_server.server_address[1]
        try:
            status, _, headers = self.request(
                "GET", "/mytodos", port=prefixed_port
            )
            self.assertEqual(status, 308)
            self.assertEqual(headers["Location"], "/mytodos/")

            status, html, _ = self.request(
                "GET", "/mytodos/", port=prefixed_port
            )
            self.assertEqual(status, 200)
            self.assertIn(b'data-base-path="/mytodos"', html)
            self.assertIn(b'href="/mytodos/style.css"', html)

            status, _, _ = self.request(
                "GET", "/mytodos/app.js", port=prefixed_port
            )
            self.assertEqual(status, 200)
            status, _, _ = self.request(
                "GET", "/", port=prefixed_port
            )
            self.assertEqual(status, 404)

            status, _, headers = self.request(
                "POST",
                "/mytodos/api/login",
                {"username": "alice", "password": "correct horse battery staple"},
                port=prefixed_port,
            )
            self.assertEqual(status, 200)
            self.assertIn("Path=/mytodos/", headers["Set-Cookie"])
            cookie = headers["Set-Cookie"].split(";", 1)[0]

            event_connection = http.client.HTTPConnection(
                "127.0.0.1", prefixed_port, timeout=3
            )
            event_connection.request(
                "GET", "/mytodos/api/events", headers={"Cookie": cookie}
            )
            event_response = event_connection.getresponse()
            self.assertEqual(event_response.status, 200)
            self.assertEqual(event_response.readline(), b": connected\n")
            self.assertEqual(event_response.readline(), b"\n")

            self.request(
                "POST",
                "/mytodos/api/lists",
                {"name": "Prefixed", "kind": "todo"},
                cookie=cookie,
                port=prefixed_port,
            )
            self.assertEqual(event_response.readline(), b"event: refresh\n")
            self.assertEqual(event_response.readline(), b"data: {}\n")
            self.assertEqual(event_response.readline(), b"\n")
            event_connection.close()

            status, me, _ = self.request(
                "GET", "/mytodos/api/me", cookie=cookie, port=prefixed_port
            )
            self.assertEqual(status, 200)
            self.assertEqual(me["username"], "alice")
        finally:
            prefixed_server.shutdown()
            prefixed_server.server_close()
            prefixed_thread.join(timeout=2)


if __name__ == "__main__":
    unittest.main()

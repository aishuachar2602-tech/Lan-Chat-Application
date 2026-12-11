import io
import re
import tempfile
import unittest
from pathlib import Path

from app import create_app, detect_lan_ipv4


class ChatAppTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.tmp_dir.name) / "app_test.db")
        self.upload_dir = str(Path(self.tmp_dir.name) / "uploads")
        self.app, self.socketio = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": self.db_path,
                "UPLOAD_FOLDER": self.upload_dir,
                "MAX_UPLOAD_MB": 1,
                "MAX_CONTENT_LENGTH": 1024 * 1024,  # 1 MB for fast boundary test
            }
        )

    def tearDown(self) -> None:
        self.tmp_dir.cleanup()

    def _extract_csrf(self, html: str) -> str:
        match = re.search(r'<meta name="csrf-token" content="([^"]+)"', html)
        self.assertIsNotNone(match, "CSRF meta token not found")
        return match.group(1)

    def _register_and_login_client(self, username: str, password: str = "password123"):
        client = self.app.test_client()
        page = client.get("/login")
        self.assertEqual(page.status_code, 200)
        csrf = self._extract_csrf(page.get_data(as_text=True))
        resp = client.post(
            "/register",
            data={
                "csrf_token": csrf,
                "username": username,
                "password": password,
                "confirm_password": password,
            },
            follow_redirects=True,
        )
        self.assertEqual(resp.status_code, 200)
        self.assertIn(username, resp.get_data(as_text=True))
        return client, csrf

    def test_landing_page_and_lan_ip(self) -> None:
        client = self.app.test_client()
        res = client.get("/")
        self.assertEqual(res.status_code, 200)
        body = res.get_data(as_text=True)
        self.assertIn("LAN-Chat", body)
        self.assertIn("Get Started", body)
        self.assertIn("/login", body)

        detected = detect_lan_ipv4()
        self.assertRegex(detected, r"^\d{1,3}(\.\d{1,3}){3}$")

    def test_auth_protection_and_admin_access_control(self) -> None:
        anon = self.app.test_client()
        self.assertEqual(anon.get("/dashboard").status_code, 302)
        self.assertEqual(anon.get("/network-monitor").status_code, 302)
        self.assertEqual(anon.get("/admin/database").status_code, 302)

        alice_client, alice_csrf = self._register_and_login_client("alice_admin")
        bob_client, _ = self._register_and_login_client("bob_user")

        admin_ok = alice_client.get("/admin/database")
        self.assertEqual(admin_ok.status_code, 200)
        admin_html = admin_ok.get_data(as_text=True)
        self.assertIn("alice_admin", admin_html)
        self.assertNotIn("pbkdf2", admin_html)
        self.assertNotIn("scrypt", admin_html)

        bob_forbidden = bob_client.get("/admin/database")
        self.assertEqual(bob_forbidden.status_code, 403)

        # Logout works via POST with CSRF
        logout_res = bob_client.post("/logout", data={"csrf_token": self._extract_csrf(bob_client.get("/dashboard").get_data(as_text=True))}, follow_redirects=True)
        self.assertEqual(logout_res.status_code, 200)
        self.assertEqual(bob_client.get("/dashboard").status_code, 302)

    def test_realtime_private_group_files_monitor_and_persistence(self) -> None:
        alice_http, alice_csrf = self._register_and_login_client("alice")
        bob_http, bob_csrf = self._register_and_login_client("bob")
        charlie_http, _ = self._register_and_login_client("charlie")

        # Refresh CSRF tokens from their current dashboards
        alice_csrf = self._extract_csrf(alice_http.get("/dashboard").get_data(as_text=True))
        bob_csrf = self._extract_csrf(bob_http.get("/dashboard").get_data(as_text=True))

        # Connect two separate Socket.IO clients representing two LAN users
        alice_ws = self.socketio.test_client(self.app, flask_test_client=alice_http)
        bob_ws = self.socketio.test_client(self.app, flask_test_client=bob_http)
        self.assertTrue(alice_ws.is_connected())
        self.assertTrue(bob_ws.is_connected())

        # Clear initial connect events
        alice_ws.get_received()
        bob_ws.get_received()

        # 1. Real-time private message from alice (id=1) to bob (id=2)
        alice_ws.emit("private_message", {"receiver_id": 2, "content": "Hi Bob over LAN!"})
        bob_events = bob_ws.get_received()
        private_msgs = [e["args"][0] for e in bob_events if e["name"] == "private_message"]
        self.assertEqual(len(private_msgs), 1)
        self.assertEqual(private_msgs[0]["content"], "Hi Bob over LAN!")
        self.assertEqual(private_msgs[0]["sender_username"], "alice")
        self.assertEqual(private_msgs[0]["receiver_username"], "bob")

        # 2. Group creation, access control & real-time group message
        create_grp = alice_http.post(
            "/groups/create",
            data={"csrf_token": alice_csrf, "name": "LAN Team", "member_ids": ["2"]},
            follow_redirects=True,
        )
        self.assertEqual(create_grp.status_code, 200)
        self.assertIn("LAN Team", create_grp.get_data(as_text=True))

        # Charlie (non-member) must be denied group access
        self.assertEqual(charlie_http.get("/chat/groups/1").status_code, 403)
        self.assertEqual(charlie_http.get("/api/groups/1/messages").status_code, 403)

        bob_ws.emit("join_group", {"group_id": 1})
        alice_ws.emit("join_group", {"group_id": 1})
        bob_ws.get_received()

        alice_ws.emit("group_message", {"group_id": 1, "content": "Welcome to LAN Team"})
        bob_grp_events = bob_ws.get_received()
        grp_msgs = [e["args"][0] for e in bob_grp_events if e["name"] == "group_message"]
        self.assertEqual(len(grp_msgs), 1)
        self.assertEqual(grp_msgs[0]["content"], "Welcome to LAN Team")

        # 3. File upload & download + security checks
        upload_ok = alice_http.post(
            "/files/upload",
            data={
                "csrf_token": alice_csrf,
                "target_type": "private",
                "target_id": "2",
                "file": (io.BytesIO(b"TCP packet notes content"), "notes.txt"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(upload_ok.status_code, 201)
        file_id = upload_ok.get_json()["file"]["id"]

        # Bob can download; Charlie cannot
        dl_bob = bob_http.get(f"/files/download/{file_id}")
        self.assertEqual(dl_bob.status_code, 200)
        self.assertEqual(dl_bob.data, b"TCP packet notes content")
        dl_bob.close()

        dl_charlie = charlie_http.get(f"/files/download/{file_id}")
        self.assertEqual(dl_charlie.status_code, 403)

        # Disallowed file extension rejected
        bad_ext = alice_http.post(
            "/files/upload",
            data={
                "csrf_token": alice_csrf,
                "target_type": "private",
                "target_id": "2",
                "file": (io.BytesIO(b"binary"), "payload.exe"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(bad_ext.status_code, 400)

        # Oversized file (>1 MB test limit) rejected with 413
        too_big = alice_http.post(
            "/files/upload",
            data={
                "csrf_token": alice_csrf,
                "target_type": "private",
                "target_id": "2",
                "file": (io.BytesIO(b"x" * (1024 * 1024 + 64)), "large.txt"),
            },
            content_type="multipart/form-data",
        )
        self.assertEqual(too_big.status_code, 413)

        # 4. Network monitor reflects connected clients, messages, uploads, downloads, and disconnects
        bob_ws.disconnect()
        mon_res = alice_http.get("/api/network-monitor")
        self.assertEqual(mon_res.status_code, 200)
        mon_data = mon_res.get_json()
        self.assertEqual(len(mon_data["connected_clients"]), 1)
        self.assertEqual(mon_data["connected_clients"][0]["username"], "alice")
        event_types = {e["event_type"] for e in mon_data["events"]}
        self.assertIn("CLIENT_CONNECTED", event_types)
        self.assertIn("CLIENT_DISCONNECTED", event_types)
        self.assertIn("PRIVATE_MESSAGE_SENT", event_types)
        self.assertIn("GROUP_MESSAGE_SENT", event_types)
        self.assertIn("FILE_UPLOADED", event_types)
        self.assertIn("FILE_DOWNLOADED", event_types)

        alice_ws.disconnect()

        # 5. Simulate server restart with a fresh app instance pointing to same SQLite DB
        restarted_app, _ = create_app(
            {
                "TESTING": True,
                "DATABASE_PATH": self.db_path,
                "UPLOAD_FOLDER": self.upload_dir,
            }
        )
        restarted_alice = restarted_app.test_client()
        login_page = restarted_alice.get("/login")
        new_csrf = self._extract_csrf(login_page.get_data(as_text=True))
        login_res = restarted_alice.post(
            "/login",
            data={"csrf_token": new_csrf, "username": "alice", "password": "password123"},
            follow_redirects=True,
        )
        self.assertEqual(login_res.status_code, 200)

        persisted_private = restarted_alice.get("/api/private/2/messages").get_json()["messages"]
        self.assertTrue(any(m["content"] == "Hi Bob over LAN!" for m in persisted_private))

        persisted_group = restarted_alice.get("/api/groups/1/messages").get_json()["messages"]
        self.assertTrue(any(m["content"] == "Welcome to LAN Team" for m in persisted_group))


if __name__ == "__main__":
    unittest.main()

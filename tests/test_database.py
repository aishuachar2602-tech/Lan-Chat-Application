import sqlite3
import tempfile
import unittest
from contextlib import closing
from pathlib import Path

import db


class DatabaseTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp_dir = tempfile.TemporaryDirectory()
        self.db_path = str(Path(self.tmp_dir.name) / "test_chat.db")
        db.init_db(self.db_path)

    def tearDown(self) -> None:
        self.tmp_dir.cleanup()

    def test_tables_created(self) -> None:
        with closing(sqlite3.connect(self.db_path)) as conn:
            tables = {
                row[0]
                for row in conn.execute(
                    "SELECT name FROM sqlite_master WHERE type='table';"
                ).fetchall()
            }
        for expected in ("users", "messages", "groups", "group_members", "files"):
            self.assertIn(expected, tables)

    def test_user_creation_password_hashing_and_uniqueness(self) -> None:
        u1 = db.create_user(self.db_path, "alice", "secret123")
        u2 = db.create_user(self.db_path, "bob", "secret456")

        self.assertTrue(u1["is_admin"])  # First registered user is admin
        self.assertFalse(u2["is_admin"])  # Subsequent users are ordinary users

        with closing(sqlite3.connect(self.db_path)) as conn:
            raw_hash = conn.execute(
                "SELECT password_hash FROM users WHERE id = ?;", (u1["id"],)
            ).fetchone()[0]
        self.assertNotEqual(raw_hash, "secret123")
        self.assertNotIn("secret123", raw_hash)

        self.assertIsNotNone(db.authenticate_user(self.db_path, "alice", "secret123"))
        self.assertIsNone(db.authenticate_user(self.db_path, "alice", "wrongpass"))

        with self.assertRaises(sqlite3.IntegrityError):
            db.create_user(self.db_path, "ALICE", "anotherpass")

    def test_private_and_group_persistence(self) -> None:
        alice = db.create_user(self.db_path, "alice", "pass1234")
        bob = db.create_user(self.db_path, "bob", "pass1234")
        charlie = db.create_user(self.db_path, "charlie", "pass1234")

        msg = db.save_private_message(self.db_path, alice["id"], bob["id"], "Hello Bob")
        self.assertEqual(msg["content"], "Hello Bob")
        history = db.get_private_messages(self.db_path, alice["id"], bob["id"])
        self.assertEqual(len(history), 1)

        others = db.list_other_users_with_unread(self.db_path, bob["id"])
        alice_entry = next(u for u in others if u["id"] == alice["id"])
        self.assertEqual(alice_entry["unread_count"], 1)

        db.mark_private_messages_read(self.db_path, bob["id"], alice["id"])
        others_after = db.list_other_users_with_unread(self.db_path, bob["id"])
        alice_after = next(u for u in others_after if u["id"] == alice["id"])
        self.assertEqual(alice_after["unread_count"], 0)

        grp = db.create_group(self.db_path, "CN Project", alice["id"], [bob["id"]])
        self.assertTrue(db.is_group_member(self.db_path, grp["id"], alice["id"]))
        self.assertTrue(db.is_group_member(self.db_path, grp["id"], bob["id"]))
        self.assertFalse(db.is_group_member(self.db_path, grp["id"], charlie["id"]))

        db.save_group_message(self.db_path, bob["id"], grp["id"], "Group message 1")
        grp_msgs = db.get_group_messages(self.db_path, grp["id"])
        self.assertEqual(len(grp_msgs), 1)
        self.assertEqual(grp_msgs[0]["content"], "Group message 1")


if __name__ == "__main__":
    unittest.main()

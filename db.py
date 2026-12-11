import sqlite3
from contextlib import contextmanager
from datetime import datetime, timezone
from pathlib import Path
from typing import Any, Optional

from werkzeug.security import check_password_hash, generate_password_hash


def utc_now_iso() -> str:
    """Return current UTC timestamp in ISO-8601 format (seconds precision)."""
    return datetime.now(timezone.utc).strftime("%Y-%m-%d %H:%M:%S UTC")


@contextmanager
def get_connection(db_path: str):
    """Open a SQLite connection with foreign keys enabled and close it on exit."""
    conn = sqlite3.connect(db_path, timeout=15.0)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON;")
    try:
        yield conn
        conn.commit()
    except Exception:
        conn.rollback()
        raise
    finally:
        conn.close()


def init_db(db_path: str) -> None:
    """Create the SQLite database file and required tables if they do not exist."""
    Path(db_path).parent.mkdir(parents=True, exist_ok=True)
    with get_connection(db_path) as conn:
        conn.execute("PRAGMA journal_mode = WAL;")
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS users (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE COLLATE NOCASE,
                password_hash TEXT NOT NULL,
                is_admin INTEGER NOT NULL DEFAULT 0 CHECK (is_admin IN (0, 1)),
                is_online INTEGER NOT NULL DEFAULT 0 CHECK (is_online IN (0, 1)),
                last_seen TEXT,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS groups (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL UNIQUE,
                created_by INTEGER NOT NULL,
                created_at TEXT NOT NULL,
                FOREIGN KEY (created_by) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS group_members (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                group_id INTEGER NOT NULL,
                user_id INTEGER NOT NULL,
                added_at TEXT NOT NULL,
                UNIQUE (group_id, user_id),
                FOREIGN KEY (group_id) REFERENCES groups(id) ON DELETE CASCADE,
                FOREIGN KEY (user_id) REFERENCES users(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS files (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                original_filename TEXT NOT NULL,
                stored_filename TEXT NOT NULL UNIQUE,
                file_size INTEGER NOT NULL CHECK (file_size >= 0),
                mime_type TEXT NOT NULL,
                uploader_id INTEGER NOT NULL,
                receiver_id INTEGER,
                group_id INTEGER,
                created_at TEXT NOT NULL,
                CHECK (
                    (receiver_id IS NOT NULL AND group_id IS NULL)
                    OR (receiver_id IS NULL AND group_id IS NOT NULL)
                ),
                FOREIGN KEY (uploader_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY (receiver_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY (group_id) REFERENCES groups(id) ON DELETE CASCADE
            );

            CREATE TABLE IF NOT EXISTS messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                sender_id INTEGER NOT NULL,
                receiver_id INTEGER,
                group_id INTEGER,
                content TEXT NOT NULL,
                file_id INTEGER,
                is_read INTEGER NOT NULL DEFAULT 0 CHECK (is_read IN (0, 1)),
                created_at TEXT NOT NULL,
                CHECK (
                    (receiver_id IS NOT NULL AND group_id IS NULL)
                    OR (receiver_id IS NULL AND group_id IS NOT NULL)
                ),
                FOREIGN KEY (sender_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY (receiver_id) REFERENCES users(id) ON DELETE CASCADE,
                FOREIGN KEY (group_id) REFERENCES groups(id) ON DELETE CASCADE,
                FOREIGN KEY (file_id) REFERENCES files(id) ON DELETE SET NULL
            );

            CREATE INDEX IF NOT EXISTS idx_messages_private
                ON messages(sender_id, receiver_id, created_at);
            CREATE INDEX IF NOT EXISTS idx_messages_group
                ON messages(group_id, created_at);
            CREATE INDEX IF NOT EXISTS idx_group_members_user
                ON group_members(user_id, group_id);
            """
        )
        # Reset stale online flags on fresh server start
        conn.execute("UPDATE users SET is_online = 0;")
        conn.commit()


def create_user(db_path: str, username: str, password: str, is_admin: Optional[bool] = None) -> dict[str, Any]:
    """Register a new user with a hashed password. First registered user becomes admin unless specified."""
    now = utc_now_iso()
    password_hash = generate_password_hash(password)
    with get_connection(db_path) as conn:
        if is_admin is None:
            row = conn.execute("SELECT COUNT(*) AS cnt FROM users;").fetchone()
            admin_flag = 1 if row["cnt"] == 0 else 0
        else:
            admin_flag = 1 if is_admin else 0

        cur = conn.execute(
            """
            INSERT INTO users (username, password_hash, is_admin, is_online, last_seen, created_at)
            VALUES (?, ?, ?, 0, ?, ?);
            """,
            (username, password_hash, admin_flag, now, now),
        )
        conn.commit()
        user_id = cur.lastrowid
        return get_user_by_id(db_path, user_id)


def authenticate_user(db_path: str, username: str, password: str) -> Optional[dict[str, Any]]:
    """Verify username and password and return user dict without password_hash if valid."""
    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE username = ? COLLATE NOCASE;",
            (username,),
        ).fetchone()
    if row is None or not check_password_hash(row["password_hash"], password):
        return None
    return _sanitize_user(row)


def _sanitize_user(row: Optional[sqlite3.Row]) -> Optional[dict[str, Any]]:
    if row is None:
        return None
    return {
        "id": row["id"],
        "username": row["username"],
        "is_admin": bool(row["is_admin"]),
        "is_online": bool(row["is_online"]),
        "last_seen": row["last_seen"],
        "created_at": row["created_at"],
    }


def get_user_by_id(db_path: str, user_id: int) -> Optional[dict[str, Any]]:
    with get_connection(db_path) as conn:
        row = conn.execute("SELECT * FROM users WHERE id = ?;", (user_id,)).fetchone()
    return _sanitize_user(row)


def get_user_by_username(db_path: str, username: str) -> Optional[dict[str, Any]]:
    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT * FROM users WHERE username = ? COLLATE NOCASE;",
            (username,),
        ).fetchone()
    return _sanitize_user(row)


def set_user_online(db_path: str, user_id: int, online: bool) -> None:
    now = utc_now_iso()
    with get_connection(db_path) as conn:
        conn.execute(
            "UPDATE users SET is_online = ?, last_seen = ? WHERE id = ?;",
            (1 if online else 0, now, user_id),
        )
        conn.commit()


def list_other_users_with_unread(db_path: str, current_user_id: int) -> list[dict[str, Any]]:
    """List all users except current_user_id with unread private message counts."""
    with get_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT u.id, u.username, u.is_admin, u.is_online, u.last_seen, u.created_at,
                   COUNT(m.id) AS unread_count
            FROM users u
            LEFT JOIN messages m
                ON m.sender_id = u.id
               AND m.receiver_id = ?
               AND m.group_id IS NULL
               AND m.is_read = 0
            WHERE u.id != ?
            GROUP BY u.id
            ORDER BY u.is_online DESC, u.username COLLATE NOCASE ASC;
            """,
            (current_user_id, current_user_id),
        ).fetchall()
    return [
        {
            "id": r["id"],
            "username": r["username"],
            "is_admin": bool(r["is_admin"]),
            "is_online": bool(r["is_online"]),
            "last_seen": r["last_seen"],
            "created_at": r["created_at"],
            "unread_count": r["unread_count"],
        }
        for r in rows
    ]


def list_all_users(db_path: str) -> list[dict[str, Any]]:
    with get_connection(db_path) as conn:
        rows = conn.execute(
            "SELECT id, username, is_admin, is_online, last_seen, created_at FROM users ORDER BY id ASC;"
        ).fetchall()
    return [_sanitize_user(r) for r in rows]


def save_private_message(
    db_path: str,
    sender_id: int,
    receiver_id: int,
    content: str,
    file_id: Optional[int] = None,
) -> dict[str, Any]:
    now = utc_now_iso()
    with get_connection(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO messages (sender_id, receiver_id, group_id, content, file_id, is_read, created_at)
            VALUES (?, ?, NULL, ?, ?, 0, ?);
            """,
            (sender_id, receiver_id, content, file_id, now),
        )
        conn.commit()
        msg_id = cur.lastrowid
        return get_message_by_id(db_path, msg_id)


def save_group_message(
    db_path: str,
    sender_id: int,
    group_id: int,
    content: str,
    file_id: Optional[int] = None,
) -> dict[str, Any]:
    now = utc_now_iso()
    with get_connection(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO messages (sender_id, receiver_id, group_id, content, file_id, is_read, created_at)
            VALUES (?, NULL, ?, ?, ?, 1, ?);
            """,
            (sender_id, group_id, content, file_id, now),
        )
        conn.commit()
        msg_id = cur.lastrowid
        return get_message_by_id(db_path, msg_id)


def _format_message_row(row: sqlite3.Row) -> dict[str, Any]:
    file_info = None
    if row["file_id"] is not None:
        file_info = {
            "id": row["file_id"],
            "original_filename": row["original_filename"],
            "file_size": row["file_size"],
            "mime_type": row["mime_type"],
        }
    return {
        "id": row["id"],
        "sender_id": row["sender_id"],
        "sender_username": row["sender_username"],
        "receiver_id": row["receiver_id"],
        "receiver_username": row["receiver_username"],
        "group_id": row["group_id"],
        "content": row["content"],
        "file_id": row["file_id"],
        "file": file_info,
        "is_read": bool(row["is_read"]),
        "created_at": row["created_at"],
    }


def get_message_by_id(db_path: str, message_id: int) -> Optional[dict[str, Any]]:
    with get_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT m.*,
                   su.username AS sender_username,
                   ru.username AS receiver_username,
                   f.original_filename, f.file_size, f.mime_type
            FROM messages m
            JOIN users su ON su.id = m.sender_id
            LEFT JOIN users ru ON ru.id = m.receiver_id
            LEFT JOIN files f ON f.id = m.file_id
            WHERE m.id = ?;
            """,
            (message_id,),
        ).fetchone()
    return _format_message_row(row) if row else None


def get_private_messages(db_path: str, user_id: int, peer_id: int) -> list[dict[str, Any]]:
    with get_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT m.*,
                   su.username AS sender_username,
                   ru.username AS receiver_username,
                   f.original_filename, f.file_size, f.mime_type
            FROM messages m
            JOIN users su ON su.id = m.sender_id
            JOIN users ru ON ru.id = m.receiver_id
            LEFT JOIN files f ON f.id = m.file_id
            WHERE m.group_id IS NULL
              AND ((m.sender_id = ? AND m.receiver_id = ?)
                OR (m.sender_id = ? AND m.receiver_id = ?))
            ORDER BY m.id ASC;
            """,
            (user_id, peer_id, peer_id, user_id),
        ).fetchall()
    return [_format_message_row(r) for r in rows]


def mark_private_messages_read(db_path: str, user_id: int, peer_id: int) -> int:
    with get_connection(db_path) as conn:
        cur = conn.execute(
            """
            UPDATE messages
            SET is_read = 1
            WHERE sender_id = ? AND receiver_id = ? AND group_id IS NULL AND is_read = 0;
            """,
            (peer_id, user_id),
        )
        conn.commit()
        return cur.rowcount


def create_group(db_path: str, name: str, creator_id: int, member_ids: list[int]) -> dict[str, Any]:
    now = utc_now_iso()
    unique_members = sorted(set([creator_id] + [int(uid) for uid in member_ids]))
    with get_connection(db_path) as conn:
        cur = conn.execute(
            "INSERT INTO groups (name, created_by, created_at) VALUES (?, ?, ?);",
            (name, creator_id, now),
        )
        group_id = cur.lastrowid
        for uid in unique_members:
            conn.execute(
                "INSERT OR IGNORE INTO group_members (group_id, user_id, added_at) VALUES (?, ?, ?);",
                (group_id, uid, now),
            )
        conn.commit()
    return get_group_by_id(db_path, group_id)


def get_group_by_id(db_path: str, group_id: int) -> Optional[dict[str, Any]]:
    with get_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT g.*, u.username AS creator_username
            FROM groups g
            JOIN users u ON u.id = g.created_by
            WHERE g.id = ?;
            """,
            (group_id,),
        ).fetchone()
    if not row:
        return None
    return {
        "id": row["id"],
        "name": row["name"],
        "created_by": row["created_by"],
        "creator_username": row["creator_username"],
        "created_at": row["created_at"],
    }


def list_user_groups(db_path: str, user_id: int) -> list[dict[str, Any]]:
    with get_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT g.id, g.name, g.created_by, g.created_at,
                   u.username AS creator_username,
                   (SELECT COUNT(*) FROM group_members gm2 WHERE gm2.group_id = g.id) AS member_count
            FROM groups g
            JOIN group_members gm ON gm.group_id = g.id
            JOIN users u ON u.id = g.created_by
            WHERE gm.user_id = ?
            ORDER BY g.id DESC;
            """,
            (user_id,),
        ).fetchall()
    return [
        {
            "id": r["id"],
            "name": r["name"],
            "created_by": r["created_by"],
            "creator_username": r["creator_username"],
            "created_at": r["created_at"],
            "member_count": r["member_count"],
        }
        for r in rows
    ]


def is_group_member(db_path: str, group_id: int, user_id: int) -> bool:
    with get_connection(db_path) as conn:
        row = conn.execute(
            "SELECT 1 FROM group_members WHERE group_id = ? AND user_id = ?;",
            (group_id, user_id),
        ).fetchone()
    return row is not None


def add_group_member(db_path: str, group_id: int, user_id: int) -> bool:
    now = utc_now_iso()
    with get_connection(db_path) as conn:
        cur = conn.execute(
            "INSERT OR IGNORE INTO group_members (group_id, user_id, added_at) VALUES (?, ?, ?);",
            (group_id, user_id, now),
        )
        conn.commit()
        return cur.rowcount > 0


def get_group_members(db_path: str, group_id: int) -> list[dict[str, Any]]:
    with get_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT u.id, u.username, u.is_online, u.last_seen, gm.added_at
            FROM group_members gm
            JOIN users u ON u.id = gm.user_id
            WHERE gm.group_id = ?
            ORDER BY u.username COLLATE NOCASE ASC;
            """,
            (group_id,),
        ).fetchall()
    return [
        {
            "id": r["id"],
            "username": r["username"],
            "is_online": bool(r["is_online"]),
            "last_seen": r["last_seen"],
            "added_at": r["added_at"],
        }
        for r in rows
    ]


def get_group_messages(db_path: str, group_id: int) -> list[dict[str, Any]]:
    with get_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT m.*,
                   su.username AS sender_username,
                   NULL AS receiver_username,
                   f.original_filename, f.file_size, f.mime_type
            FROM messages m
            JOIN users su ON su.id = m.sender_id
            LEFT JOIN files f ON f.id = m.file_id
            WHERE m.group_id = ?
            ORDER BY m.id ASC;
            """,
            (group_id,),
        ).fetchall()
    return [_format_message_row(r) for r in rows]


def save_file_record(
    db_path: str,
    original_filename: str,
    stored_filename: str,
    file_size: int,
    mime_type: str,
    uploader_id: int,
    receiver_id: Optional[int] = None,
    group_id: Optional[int] = None,
) -> dict[str, Any]:
    now = utc_now_iso()
    with get_connection(db_path) as conn:
        cur = conn.execute(
            """
            INSERT INTO files (
                original_filename, stored_filename, file_size, mime_type,
                uploader_id, receiver_id, group_id, created_at
            )
            VALUES (?, ?, ?, ?, ?, ?, ?, ?);
            """,
            (
                original_filename,
                stored_filename,
                file_size,
                mime_type,
                uploader_id,
                receiver_id,
                group_id,
                now,
            ),
        )
        conn.commit()
        file_id = cur.lastrowid
    return get_file_by_id(db_path, file_id)


def get_file_by_id(db_path: str, file_id: int) -> Optional[dict[str, Any]]:
    with get_connection(db_path) as conn:
        row = conn.execute(
            """
            SELECT f.*, u.username AS uploader_username
            FROM files f
            JOIN users u ON u.id = f.uploader_id
            WHERE f.id = ?;
            """,
            (file_id,),
        ).fetchone()
    if not row:
        return None
    return {
        "id": row["id"],
        "original_filename": row["original_filename"],
        "stored_filename": row["stored_filename"],
        "file_size": row["file_size"],
        "mime_type": row["mime_type"],
        "uploader_id": row["uploader_id"],
        "uploader_username": row["uploader_username"],
        "receiver_id": row["receiver_id"],
        "group_id": row["group_id"],
        "created_at": row["created_at"],
    }


def list_recent_files_for_user(db_path: str, user_id: int, limit: int = 20) -> list[dict[str, Any]]:
    with get_connection(db_path) as conn:
        rows = conn.execute(
            """
            SELECT f.*, u.username AS uploader_username,
                   ru.username AS receiver_username,
                   g.name AS group_name
            FROM files f
            JOIN users u ON u.id = f.uploader_id
            LEFT JOIN users ru ON ru.id = f.receiver_id
            LEFT JOIN groups g ON g.id = f.group_id
            WHERE f.uploader_id = ?
               OR f.receiver_id = ?
               OR f.group_id IN (SELECT group_id FROM group_members WHERE user_id = ?)
            ORDER BY f.id DESC
            LIMIT ?;
            """,
            (user_id, user_id, user_id, limit),
        ).fetchall()
    return [
        {
            "id": r["id"],
            "original_filename": r["original_filename"],
            "file_size": r["file_size"],
            "mime_type": r["mime_type"],
            "uploader_id": r["uploader_id"],
            "uploader_username": r["uploader_username"],
            "receiver_id": r["receiver_id"],
            "receiver_username": r["receiver_username"],
            "group_id": r["group_id"],
            "group_name": r["group_name"],
            "created_at": r["created_at"],
        }
        for r in rows
    ]


def get_admin_database_snapshot(db_path: str) -> dict[str, Any]:
    """Return read-only database tables and counts for admin inspection (no password hashes)."""
    with get_connection(db_path) as conn:
        users = [
            dict(r)
            for r in conn.execute(
                "SELECT id, username, is_admin, is_online, last_seen, created_at FROM users ORDER BY id ASC;"
            ).fetchall()
        ]
        groups = [
            dict(r)
            for r in conn.execute(
                """
                SELECT g.id, g.name, u.username AS created_by, g.created_at
                FROM groups g
                JOIN users u ON u.id = g.created_by
                ORDER BY g.id ASC;
                """
            ).fetchall()
        ]
        group_members = [
            dict(r)
            for r in conn.execute(
                """
                SELECT gm.id, g.name AS group_name, u.username, gm.added_at
                FROM group_members gm
                JOIN groups g ON g.id = gm.group_id
                JOIN users u ON u.id = gm.user_id
                ORDER BY gm.id ASC;
                """
            ).fetchall()
        ]
        files = [
            dict(r)
            for r in conn.execute(
                """
                SELECT f.id, f.original_filename, f.stored_filename, f.file_size, f.mime_type,
                       u.username AS uploader, f.receiver_id, f.group_id, f.created_at
                FROM files f
                JOIN users u ON u.id = f.uploader_id
                ORDER BY f.id DESC
                LIMIT 200;
                """
            ).fetchall()
        ]
        messages = [
            dict(r)
            for r in conn.execute(
                """
                SELECT m.id, su.username AS sender, ru.username AS receiver,
                       g.name AS group_name, m.content, m.file_id, m.is_read, m.created_at
                FROM messages m
                JOIN users su ON su.id = m.sender_id
                LEFT JOIN users ru ON ru.id = m.receiver_id
                LEFT JOIN groups g ON g.id = m.group_id
                ORDER BY m.id DESC
                LIMIT 200;
                """
            ).fetchall()
        ]
        counts = {
            "users": conn.execute("SELECT COUNT(*) FROM users;").fetchone()[0],
            "groups": conn.execute("SELECT COUNT(*) FROM groups;").fetchone()[0],
            "group_members": conn.execute("SELECT COUNT(*) FROM group_members;").fetchone()[0],
            "files": conn.execute("SELECT COUNT(*) FROM files;").fetchone()[0],
            "messages": conn.execute("SELECT COUNT(*) FROM messages;").fetchone()[0],
        }
    return {
        "counts": counts,
        "users": users,
        "groups": groups,
        "group_members": group_members,
        "files": files,
        "messages": messages,
    }

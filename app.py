import argparse
import os
import re
import secrets
import socket
import threading
import uuid
from collections import deque
from functools import wraps
from pathlib import Path
from typing import Any, Optional

from flask import (
    Flask,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    send_from_directory,
    session,
    url_for,
)
from flask_socketio import SocketIO, emit, join_room
from werkzeug.exceptions import RequestEntityTooLarge
from werkzeug.utils import secure_filename

import db
from config import Config

USERNAME_RE = re.compile(r"^[A-Za-z0-9_-]{3,24}$")
GROUP_NAME_RE = re.compile(r"^[A-Za-z0-9 _.-]{2,40}$")


def detect_lan_ipv4() -> str:
    """Dynamically detect the host's primary LAN IPv4 address without hardcoding."""
    probe_targets = [
        ("192.168.1.1", 80),
        ("10.0.0.1", 80),
        ("172.16.0.1", 80),
        ("8.8.8.8", 80),
    ]
    for target_ip, target_port in probe_targets:
        try:
            with socket.socket(socket.AF_INET, socket.SOCK_DGRAM) as sock:
                sock.settimeout(0.2)
                sock.connect((target_ip, target_port))
                candidate = sock.getsockname()[0]
                if candidate and not candidate.startswith("127.") and not candidate.startswith("169.254."):
                    return candidate
        except OSError:
            continue

    for ip in get_all_local_ipv4s():
        return ip
    return "127.0.0.1"


def get_all_local_ipv4s() -> list[str]:
    """Return all detected non-loopback IPv4 addresses on this machine."""
    found: list[str] = []
    try:
        hostname = socket.gethostname()
        for info in socket.getaddrinfo(hostname, None, socket.AF_INET):
            ip = info[4][0]
            if ip and not ip.startswith("127.") and not ip.startswith("169.254.") and ip not in found:
                found.append(ip)
    except OSError:
        pass
    return found


def format_file_size(size_bytes: int) -> str:
    """Format byte size into a human-readable string."""
    if size_bytes < 1024:
        return f"{size_bytes} B"
    if size_bytes < 1024 * 1024:
        return f"{size_bytes / 1024:.1f} KB"
    return f"{size_bytes / (1024 * 1024):.2f} MB"


class NetworkMonitor:
    """Thread-safe tracker for active Socket.IO clients and application-level network events."""

    def __init__(self, max_events: int = 500) -> None:
        self._lock = threading.Lock()
        self.started_at = db.utc_now_iso()
        self._event_seq = 0
        self._clients: dict[str, dict[str, Any]] = {}
        self._user_sids: dict[int, set[str]] = {}
        self._events: deque[dict[str, Any]] = deque(maxlen=max_events)
        self._stats = {
            "total_connections": 0,
            "total_disconnections": 0,
            "total_messages": 0,
            "total_uploads": 0,
            "total_downloads": 0,
        }

    def add_client(self, sid: str, user_id: int, username: str, client_ip: str) -> tuple[dict[str, Any], bool]:
        """Register a connected Socket.IO client; returns (client_info, became_online)."""
        now = db.utc_now_iso()
        with self._lock:
            client_info = {
                "sid": sid,
                "sid_short": sid[:8],
                "user_id": user_id,
                "username": username,
                "client_ip": client_ip,
                "connected_at": now,
            }
            self._clients[sid] = client_info
            sids = self._user_sids.setdefault(user_id, set())
            became_online = len(sids) == 0
            sids.add(sid)
            self._stats["total_connections"] += 1
        return client_info, became_online

    def remove_client(self, sid: str) -> tuple[Optional[dict[str, Any]], bool]:
        """Unregister a Socket.IO client; returns (client_info, became_offline)."""
        with self._lock:
            client_info = self._clients.pop(sid, None)
            if client_info is None:
                return None, False
            user_id = client_info["user_id"]
            sids = self._user_sids.get(user_id)
            became_offline = False
            if sids is not None:
                sids.discard(sid)
                if len(sids) == 0:
                    self._user_sids.pop(user_id, None)
                    became_offline = True
            self._stats["total_disconnections"] += 1
        return client_info, became_offline

    def record_event(
        self,
        event_type: str,
        username: str,
        client_ip: str,
        details: str,
        size_bytes: Optional[int] = None,
        stat_key: Optional[str] = None,
    ) -> dict[str, Any]:
        """Append an application-level event and return it."""
        now = db.utc_now_iso()
        with self._lock:
            self._event_seq += 1
            if stat_key and stat_key in self._stats:
                self._stats[stat_key] += 1
            entry = {
                "id": self._event_seq,
                "event_type": event_type,
                "username": username,
                "client_ip": client_ip,
                "details": details,
                "size_bytes": size_bytes,
                "size_display": format_file_size(size_bytes) if size_bytes is not None else "-",
                "timestamp": now,
            }
            self._events.appendleft(entry)
            return entry

    def snapshot(self, host: str, port: int, lan_ip: str, all_ips: list[str]) -> dict[str, Any]:
        with self._lock:
            return {
                "server": {
                    "status": "Running",
                    "bind_host": host,
                    "lan_ip": lan_ip,
                    "all_ipv4s": all_ips,
                    "port": port,
                    "connection_url": f"http://{lan_ip}:{port}",
                    "started_at": self.started_at,
                },
                "stats": dict(self._stats),
                "connected_clients": list(self._clients.values()),
                "events": list(self._events),
            }


def create_app(test_config: Optional[dict[str, Any]] = None) -> tuple[Flask, SocketIO]:
    """Application factory creating configured Flask app and SocketIO instance."""
    app = Flask(__name__, instance_relative_config=True)
    app.config.from_object(Config)
    if test_config:
        app.config.update(test_config)

    Path(app.config["UPLOAD_FOLDER"]).mkdir(parents=True, exist_ok=True)
    db.init_db(app.config["DATABASE_PATH"])

    socketio = SocketIO(
        app,
        async_mode="threading",
        cors_allowed_origins="*",
        max_http_buffer_size=app.config["MAX_CONTENT_LENGTH"],
    )
    monitor = NetworkMonitor()
    monitor.record_event(
        event_type="SERVER_STARTED",
        username="SYSTEM",
        client_ip=app.config["HOST"],
        details=f"Server initialized on port {app.config['PORT']}",
    )
    app.extensions["network_monitor"] = monitor

    def db_path() -> str:
        return app.config["DATABASE_PATH"]

    def allowed_file(filename: str) -> bool:
        if "." not in filename:
            return False
        ext = filename.rsplit(".", 1)[1].lower()
        return ext in app.config["ALLOWED_EXTENSIONS"]

    def get_current_user() -> Optional[dict[str, Any]]:
        uid = session.get("user_id")
        if not uid:
            return None
        return db.get_user_by_id(db_path(), int(uid))

    def get_client_ip() -> str:
        return request.remote_addr or "127.0.0.1"

    def ensure_csrf_token() -> str:
        token = session.get("csrf_token")
        if not token:
            token = secrets.token_hex(24)
            session["csrf_token"] = token
        return token

    def validate_csrf() -> bool:
        if not app.config.get("CSRF_ENABLED", True):
            return True
        expected = session.get("csrf_token")
        provided = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token")
        if not expected or not provided:
            return False
        return secrets.compare_digest(str(expected), str(provided))

    def login_required(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            user = get_current_user()
            if user is None:
                session.clear()
                if request.path.startswith("/api/") or request.path.startswith("/files/upload"):
                    return jsonify({"error": "Authentication required."}), 401
                flash("Please sign in to access this page.")
                return redirect(url_for("login"))
            return fn(*args, **kwargs)

        return wrapper

    def admin_required(fn):
        @wraps(fn)
        def wrapper(*args, **kwargs):
            user = get_current_user()
            if user is None:
                session.clear()
                flash("Please sign in to access this page.")
                return redirect(url_for("login"))
            if not user["is_admin"]:
                abort(403)
            return fn(*args, **kwargs)

        return wrapper

    @app.before_request
    def _before_request() -> None:
        ensure_csrf_token()

    @app.after_request
    def _security_headers(response):
        response.headers["X-Content-Type-Options"] = "nosniff"
        response.headers["X-Frame-Options"] = "SAMEORIGIN"
        response.headers["Referrer-Policy"] = "same-origin"
        return response

    @app.context_processor
    def _inject_globals() -> dict[str, Any]:
        lan_ip = detect_lan_ipv4()
        port = app.config["PORT"]
        return {
            "current_user": get_current_user(),
            "csrf_token": ensure_csrf_token(),
            "lan_ip": lan_ip,
            "server_port": port,
            "server_url": f"http://{lan_ip}:{port}",
            "max_upload_mb": app.config["MAX_UPLOAD_MB"],
            "format_file_size": format_file_size,
        }

    @app.errorhandler(RequestEntityTooLarge)
    def _handle_file_too_large(_err):
        msg = f"File exceeds the maximum upload limit of {app.config['MAX_UPLOAD_MB']} MB."
        if request.path.startswith("/api/") or request.path.startswith("/files/"):
            return jsonify({"error": msg}), 413
        flash(msg)
        return redirect(request.referrer or url_for("dashboard"))

    @app.errorhandler(403)
    def _handle_forbidden(_err):
        if request.path.startswith("/api/") or request.path.startswith("/files/"):
            return jsonify({"error": "Access denied."}), 403
        return render_template("error.html", code=403, title="Access Denied", message="You do not have permission to view this resource."), 403

    @app.errorhandler(404)
    def _handle_not_found(_err):
        if request.path.startswith("/api/"):
            return jsonify({"error": "Resource not found."}), 404
        return render_template("error.html", code=404, title="Not Found", message="The requested resource could not be found."), 404

    # -------------------- PUBLIC & AUTH ROUTES --------------------

    @app.route("/")
    def index():
        return render_template("index.html")

    @app.route("/login", methods=["GET", "POST"])
    def login():
        if get_current_user() is not None:
            return redirect(url_for("dashboard"))

        if request.method == "POST":
            if not validate_csrf():
                flash("Invalid security token. Please refresh and try again.")
                return render_template("login.html", active_tab="login"), 400

            username = (request.form.get("username") or "").strip()
            password = request.form.get("password") or ""

            if not username or not password:
                flash("Username and password are required.")
                return render_template("login.html", active_tab="login"), 400

            user = db.authenticate_user(db_path(), username, password)
            if user is None:
                flash("Invalid username or password.")
                return render_template("login.html", active_tab="login"), 401

            session.clear()
            session["user_id"] = user["id"]
            session["username"] = user["username"]
            session.permanent = True
            ensure_csrf_token()
            db.set_user_online(db_path(), user["id"], True)

            event = monitor.record_event(
                event_type="USER_LOGIN",
                username=user["username"],
                client_ip=get_client_ip(),
                details="Authenticated via web login",
            )
            socketio.emit("network_event", event, room="network_monitor")
            socketio.emit(
                "user_status_changed",
                {"user_id": user["id"], "username": user["username"], "is_online": True},
            )
            return redirect(url_for("dashboard"))

        return render_template("login.html", active_tab="login")

    @app.route("/register", methods=["GET", "POST"])
    def register():
        if get_current_user() is not None:
            return redirect(url_for("dashboard"))

        if request.method == "GET":
            return render_template("login.html", active_tab="register")

        if not validate_csrf():
            flash("Invalid security token. Please refresh and try again.")
            return render_template("login.html", active_tab="register"), 400

        username = (request.form.get("username") or "").strip()
        password = request.form.get("password") or ""
        confirm_password = request.form.get("confirm_password") or ""

        if not USERNAME_RE.match(username):
            flash("Username must be 3-24 characters using letters, numbers, underscores, or hyphens.")
            return render_template("login.html", active_tab="register"), 400

        if len(password) < 6 or len(password) > 128:
            flash("Password must be between 6 and 128 characters.")
            return render_template("login.html", active_tab="register"), 400

        if password != confirm_password:
            flash("Passwords do not match.")
            return render_template("login.html", active_tab="register"), 400

        if db.get_user_by_username(db_path(), username) is not None:
            flash("That username is already taken. Please choose another.")
            return render_template("login.html", active_tab="register"), 409

        user = db.create_user(db_path(), username, password)
        session.clear()
        session["user_id"] = user["id"]
        session["username"] = user["username"]
        session.permanent = True
        ensure_csrf_token()
        db.set_user_online(db_path(), user["id"], True)

        role_note = " (assigned administrator role as first user)" if user["is_admin"] else ""
        event = monitor.record_event(
            event_type="USER_REGISTERED",
            username=user["username"],
            client_ip=get_client_ip(),
            details=f"Registered new LAN account{role_note}",
        )
        socketio.emit("network_event", event, room="network_monitor")
        socketio.emit(
            "user_status_changed",
            {"user_id": user["id"], "username": user["username"], "is_online": True},
        )
        flash(f"Welcome, {user['username']}! Your account is ready.{role_note}")
        return redirect(url_for("dashboard"))

    @app.route("/logout", methods=["POST"])
    def logout():
        if not validate_csrf():
            abort(403)
        user = get_current_user()
        if user is not None:
            db.set_user_online(db_path(), user["id"], False)
            event = monitor.record_event(
                event_type="USER_LOGOUT",
                username=user["username"],
                client_ip=get_client_ip(),
                details="Signed out of session",
            )
            socketio.emit("network_event", event, room="network_monitor")
            socketio.emit(
                "user_status_changed",
                {"user_id": user["id"], "username": user["username"], "is_online": False},
            )
        session.clear()
        flash("You have been logged out.")
        return redirect(url_for("login"))

    # -------------------- DASHBOARD & CHAT PAGES --------------------

    @app.route("/dashboard")
    @login_required
    def dashboard():
        user = get_current_user()
        users = db.list_other_users_with_unread(db_path(), user["id"])
        groups = db.list_user_groups(db_path(), user["id"])
        recent_files = db.list_recent_files_for_user(db_path(), user["id"], limit=10)
        return render_template(
            "dashboard.html",
            users=users,
            groups=groups,
            recent_files=recent_files,
        )

    @app.route("/chat/private")
    @app.route("/chat/private/<int:peer_id>")
    @login_required
    def private_chat(peer_id: Optional[int] = None):
        user = get_current_user()
        users = db.list_other_users_with_unread(db_path(), user["id"])
        selected_peer = None
        messages: list[dict[str, Any]] = []

        if peer_id is not None:
            if peer_id == user["id"]:
                flash("Select another user to start a private conversation.")
                return redirect(url_for("private_chat"))
            selected_peer = db.get_user_by_id(db_path(), peer_id)
            if selected_peer is None:
                abort(404)
            db.mark_private_messages_read(db_path(), user["id"], peer_id)
            messages = db.get_private_messages(db_path(), user["id"], peer_id)
            # Refresh unread counts after marking current chat read
            users = db.list_other_users_with_unread(db_path(), user["id"])

        return render_template(
            "private_chat.html",
            users=users,
            selected_peer=selected_peer,
            messages=messages,
        )

    @app.route("/api/private/<int:peer_id>/messages", methods=["GET", "POST"])
    @login_required
    def api_private_messages(peer_id: int):
        user = get_current_user()
        if peer_id == user["id"]:
            return jsonify({"error": "Cannot chat with yourself."}), 400
        peer = db.get_user_by_id(db_path(), peer_id)
        if peer is None:
            return jsonify({"error": "Recipient not found."}), 404

        if request.method == "GET":
            db.mark_private_messages_read(db_path(), user["id"], peer_id)
            msgs = db.get_private_messages(db_path(), user["id"], peer_id)
            return jsonify({"peer": peer, "messages": msgs})

        if not validate_csrf():
            return jsonify({"error": "Invalid CSRF token."}), 403

        data = request.get_json(silent=True) or request.form
        content = (data.get("content") or "").strip()
        if not content or len(content) > 2000:
            return jsonify({"error": "Message must be between 1 and 2000 characters."}), 400

        saved = db.save_private_message(db_path(), user["id"], peer_id, content)
        socketio.emit("private_message", saved, room=f"user_{user['id']}")
        socketio.emit("private_message", saved, room=f"user_{peer_id}")

        event = monitor.record_event(
            event_type="PRIVATE_MESSAGE_SENT",
            username=user["username"],
            client_ip=get_client_ip(),
            details=f"To {peer['username']}",
            size_bytes=len(content.encode("utf-8")),
            stat_key="total_messages",
        )
        socketio.emit("network_event", event, room="network_monitor")
        return jsonify({"message": saved}), 201

    @app.route("/chat/groups")
    @app.route("/chat/groups/<int:group_id>")
    @login_required
    def group_chat(group_id: Optional[int] = None):
        user = get_current_user()
        groups = db.list_user_groups(db_path(), user["id"])
        all_users = db.list_other_users_with_unread(db_path(), user["id"])
        selected_group = None
        members: list[dict[str, Any]] = []
        non_members: list[dict[str, Any]] = []
        messages: list[dict[str, Any]] = []

        if group_id is not None:
            selected_group = db.get_group_by_id(db_path(), group_id)
            if selected_group is None:
                abort(404)
            if not db.is_group_member(db_path(), group_id, user["id"]):
                abort(403)
            members = db.get_group_members(db_path(), group_id)
            member_ids = {m["id"] for m in members}
            non_members = [u for u in all_users if u["id"] not in member_ids]
            messages = db.get_group_messages(db_path(), group_id)

        return render_template(
            "group_chat.html",
            groups=groups,
            all_users=all_users,
            selected_group=selected_group,
            members=members,
            non_members=non_members,
            messages=messages,
        )

    @app.route("/groups/create", methods=["POST"])
    @login_required
    def create_group_route():
        if not validate_csrf():
            flash("Invalid security token.")
            return redirect(url_for("group_chat"))

        user = get_current_user()
        name = (request.form.get("name") or "").strip()
        if not GROUP_NAME_RE.match(name):
            flash("Group name must be 2-40 characters (letters, numbers, spaces, _, ., -).")
            return redirect(url_for("group_chat"))

        raw_member_ids = request.form.getlist("member_ids")
        valid_member_ids: list[int] = []
        for raw_id in raw_member_ids:
            try:
                uid = int(raw_id)
            except ValueError:
                continue
            if db.get_user_by_id(db_path(), uid) is not None:
                valid_member_ids.append(uid)

        try:
            group = db.create_group(db_path(), name, user["id"], valid_member_ids)
        except Exception:
            flash("A group with that name already exists.")
            return redirect(url_for("group_chat"))

        event = monitor.record_event(
            event_type="GROUP_CREATED",
            username=user["username"],
            client_ip=get_client_ip(),
            details=f"Created group '{group['name']}'",
        )
        socketio.emit("network_event", event, room="network_monitor")
        flash(f"Group '{group['name']}' created.")
        return redirect(url_for("group_chat", group_id=group["id"]))

    @app.route("/groups/<int:group_id>/members", methods=["POST"])
    @login_required
    def add_group_member_route(group_id: int):
        if not validate_csrf():
            abort(403)

        user = get_current_user()
        group = db.get_group_by_id(db_path(), group_id)
        if group is None:
            abort(404)
        if not db.is_group_member(db_path(), group_id, user["id"]):
            abort(403)

        raw_user_id = request.form.get("user_id")
        try:
            new_uid = int(raw_user_id or "")
        except ValueError:
            flash("Select a valid user to add.")
            return redirect(url_for("group_chat", group_id=group_id))

        target_user = db.get_user_by_id(db_path(), new_uid)
        if target_user is None:
            flash("Selected user does not exist.")
            return redirect(url_for("group_chat", group_id=group_id))

        added = db.add_group_member(db_path(), group_id, new_uid)
        if added:
            event = monitor.record_event(
                event_type="GROUP_MEMBER_ADDED",
                username=user["username"],
                client_ip=get_client_ip(),
                details=f"Added {target_user['username']} to '{group['name']}'",
            )
            socketio.emit("network_event", event, room="network_monitor")
            socketio.emit(
                "group_member_added",
                {"group_id": group_id, "user": target_user},
                room=f"group_{group_id}",
            )
            flash(f"Added {target_user['username']} to {group['name']}.")
        else:
            flash(f"{target_user['username']} is already a member.")
        return redirect(url_for("group_chat", group_id=group_id))

    @app.route("/api/groups/<int:group_id>/messages", methods=["GET", "POST"])
    @login_required
    def api_group_messages(group_id: int):
        user = get_current_user()
        group = db.get_group_by_id(db_path(), group_id)
        if group is None:
            return jsonify({"error": "Group not found."}), 404
        if not db.is_group_member(db_path(), group_id, user["id"]):
            return jsonify({"error": "Only group members can access this group."}), 403

        if request.method == "GET":
            return jsonify({"group": group, "messages": db.get_group_messages(db_path(), group_id)})

        if not validate_csrf():
            return jsonify({"error": "Invalid CSRF token."}), 403

        data = request.get_json(silent=True) or request.form
        content = (data.get("content") or "").strip()
        if not content or len(content) > 2000:
            return jsonify({"error": "Message must be between 1 and 2000 characters."}), 400

        saved = db.save_group_message(db_path(), user["id"], group_id, content)
        socketio.emit("group_message", saved, room=f"group_{group_id}")

        event = monitor.record_event(
            event_type="GROUP_MESSAGE_SENT",
            username=user["username"],
            client_ip=get_client_ip(),
            details=f"In group '{group['name']}'",
            size_bytes=len(content.encode("utf-8")),
            stat_key="total_messages",
        )
        socketio.emit("network_event", event, room="network_monitor")
        return jsonify({"message": saved}), 201

    # -------------------- FILE SHARING --------------------

    @app.route("/files/upload", methods=["POST"])
    @login_required
    def upload_file():
        if not validate_csrf():
            return jsonify({"error": "Invalid CSRF token."}), 403

        user = get_current_user()
        target_type = (request.form.get("target_type") or "").strip()
        raw_target_id = (request.form.get("target_id") or "").strip()
        caption = (request.form.get("caption") or "").strip()

        try:
            target_id = int(raw_target_id)
        except ValueError:
            return jsonify({"error": "Invalid chat target."}), 400

        if target_type not in {"private", "group"}:
            return jsonify({"error": "Target type must be private or group."}), 400

        peer = None
        group = None
        if target_type == "private":
            if target_id == user["id"]:
                return jsonify({"error": "Cannot upload a private file to yourself."}), 400
            peer = db.get_user_by_id(db_path(), target_id)
            if peer is None:
                return jsonify({"error": "Recipient not found."}), 404
        else:
            group = db.get_group_by_id(db_path(), target_id)
            if group is None:
                return jsonify({"error": "Group not found."}), 404
            if not db.is_group_member(db_path(), target_id, user["id"]):
                return jsonify({"error": "Only group members can share files in this group."}), 403

        uploaded = request.files.get("file")
        if uploaded is None or not uploaded.filename:
            return jsonify({"error": "No file selected."}), 400

        safe_original = secure_filename(uploaded.filename)
        if not safe_original or not allowed_file(safe_original):
            allowed_list = ", ".join(sorted(app.config["ALLOWED_EXTENSIONS"]))
            return jsonify({"error": f"Unsupported file type. Allowed: {allowed_list}"}), 400

        stored_name = f"{uuid.uuid4().hex[:12]}_{safe_original}"
        upload_root = Path(app.config["UPLOAD_FOLDER"]).resolve()
        destination = (upload_root / stored_name).resolve()
        if destination.parent != upload_root:
            return jsonify({"error": "Invalid file path."}), 400

        uploaded.save(destination)
        file_size = destination.stat().st_size
        if file_size == 0:
            destination.unlink(missing_ok=True)
            return jsonify({"error": "Empty files cannot be uploaded."}), 400
        if file_size > app.config["MAX_CONTENT_LENGTH"]:
            destination.unlink(missing_ok=True)
            return jsonify({"error": f"File exceeds {app.config['MAX_UPLOAD_MB']} MB limit."}), 413

        mime_type = uploaded.mimetype or "application/octet-stream"
        receiver_id = target_id if target_type == "private" else None
        group_id = target_id if target_type == "group" else None

        file_record = db.save_file_record(
            db_path(),
            original_filename=safe_original,
            stored_filename=stored_name,
            file_size=file_size,
            mime_type=mime_type,
            uploader_id=user["id"],
            receiver_id=receiver_id,
            group_id=group_id,
        )

        msg_text = caption if caption else f"Shared file: {safe_original}"
        if target_type == "private":
            saved_msg = db.save_private_message(db_path(), user["id"], target_id, msg_text, file_id=file_record["id"])
            socketio.emit("private_message", saved_msg, room=f"user_{user['id']}")
            socketio.emit("private_message", saved_msg, room=f"user_{target_id}")
            target_desc = f"to {peer['username']}"
        else:
            saved_msg = db.save_group_message(db_path(), user["id"], target_id, msg_text, file_id=file_record["id"])
            socketio.emit("group_message", saved_msg, room=f"group_{target_id}")
            target_desc = f"in group '{group['name']}'"

        event = monitor.record_event(
            event_type="FILE_UPLOADED",
            username=user["username"],
            client_ip=get_client_ip(),
            details=f"{safe_original} ({target_desc})",
            size_bytes=file_size,
            stat_key="total_uploads",
        )
        socketio.emit("network_event", event, room="network_monitor")

        return jsonify({"file": file_record, "message": saved_msg}), 201

    @app.route("/files/download/<int:file_id>")
    @login_required
    def download_file(file_id: int):
        user = get_current_user()
        file_rec = db.get_file_by_id(db_path(), file_id)
        if file_rec is None:
            abort(404)

        if file_rec["group_id"] is not None:
            if not db.is_group_member(db_path(), file_rec["group_id"], user["id"]):
                abort(403)
        else:
            if user["id"] not in (file_rec["uploader_id"], file_rec["receiver_id"]):
                abort(403)

        upload_root = Path(app.config["UPLOAD_FOLDER"]).resolve()
        file_path = (upload_root / file_rec["stored_filename"]).resolve()
        if file_path.parent != upload_root or not file_path.exists():
            abort(404)

        event = monitor.record_event(
            event_type="FILE_DOWNLOADED",
            username=user["username"],
            client_ip=get_client_ip(),
            details=f"Downloaded {file_rec['original_filename']}",
            size_bytes=file_rec["file_size"],
            stat_key="total_downloads",
        )
        socketio.emit("network_event", event, room="network_monitor")

        return send_from_directory(
            str(upload_root),
            file_rec["stored_filename"],
            as_attachment=True,
            download_name=file_rec["original_filename"],
        )

    # -------------------- NETWORK MONITOR & ADMIN --------------------

    @app.route("/network-monitor")
    @login_required
    def network_monitor_page():
        lan_ip = detect_lan_ipv4()
        all_ips = get_all_local_ipv4s()
        snapshot = monitor.snapshot(app.config["HOST"], app.config["PORT"], lan_ip, all_ips)
        return render_template("network_monitor.html", snapshot=snapshot)

    @app.route("/api/network-monitor")
    @login_required
    def api_network_monitor():
        lan_ip = detect_lan_ipv4()
        all_ips = get_all_local_ipv4s()
        return jsonify(monitor.snapshot(app.config["HOST"], app.config["PORT"], lan_ip, all_ips))

    @app.route("/admin/database")
    @admin_required
    def admin_database():
        snapshot = db.get_admin_database_snapshot(db_path())
        return render_template("admin_database.html", db_snapshot=snapshot, db_file=db_path())

    # -------------------- SOCKET.IO HANDLERS --------------------

    @socketio.on("connect")
    def handle_connect():
        uid = session.get("user_id")
        if not uid:
            return False
        user = db.get_user_by_id(db_path(), int(uid))
        if user is None:
            return False

        client_ip = request.remote_addr or "127.0.0.1"
        client_info, became_online = monitor.add_client(request.sid, user["id"], user["username"], client_ip)
        if became_online:
            db.set_user_online(db_path(), user["id"], True)

        join_room(f"user_{user['id']}")
        for grp in db.list_user_groups(db_path(), user["id"]):
            join_room(f"group_{grp['id']}")

        event = monitor.record_event(
            event_type="CLIENT_CONNECTED",
            username=user["username"],
            client_ip=client_ip,
            details=f"Socket.IO session {client_info['sid_short']} connected",
        )
        emit("network_event", event, room="network_monitor")
        emit(
            "client_list_update",
            monitor.snapshot(
                app.config["HOST"],
                app.config["PORT"],
                detect_lan_ipv4(),
                get_all_local_ipv4s(),
            ),
            room="network_monitor",
        )
        emit(
            "user_status_changed",
            {"user_id": user["id"], "username": user["username"], "is_online": True},
            broadcast=True,
            include_self=False,
        )

    @socketio.on("disconnect")
    def handle_disconnect():
        client_info, became_offline = monitor.remove_client(request.sid)
        if client_info is None:
            return

        if became_offline:
            db.set_user_online(db_path(), client_info["user_id"], False)

        event = monitor.record_event(
            event_type="CLIENT_DISCONNECTED",
            username=client_info["username"],
            client_ip=client_info["client_ip"],
            details=f"Socket.IO session {client_info['sid_short']} disconnected",
        )
        emit("network_event", event, room="network_monitor")
        emit(
            "client_list_update",
            monitor.snapshot(
                app.config["HOST"],
                app.config["PORT"],
                detect_lan_ipv4(),
                get_all_local_ipv4s(),
            ),
            room="network_monitor",
        )
        if became_offline:
            emit(
                "user_status_changed",
                {
                    "user_id": client_info["user_id"],
                    "username": client_info["username"],
                    "is_online": False,
                },
                broadcast=True,
            )

    @socketio.on("join_monitor")
    def handle_join_monitor():
        uid = session.get("user_id")
        if not uid:
            return
        join_room("network_monitor")
        emit(
            "client_list_update",
            monitor.snapshot(
                app.config["HOST"],
                app.config["PORT"],
                detect_lan_ipv4(),
                get_all_local_ipv4s(),
            ),
        )

    @socketio.on("join_private")
    def handle_join_private(data):
        uid = session.get("user_id")
        if not uid:
            return
        join_room(f"user_{uid}")
        peer_id = (data or {}).get("peer_id")
        if peer_id:
            try:
                db.mark_private_messages_read(db_path(), int(uid), int(peer_id))
            except (TypeError, ValueError):
                pass

    @socketio.on("mark_private_read")
    def handle_mark_private_read(data):
        uid = session.get("user_id")
        if not uid:
            return
        peer_id = (data or {}).get("peer_id")
        try:
            db.mark_private_messages_read(db_path(), int(uid), int(peer_id))
        except (TypeError, ValueError):
            pass

    @socketio.on("private_message")
    def handle_private_message(data):
        uid = session.get("user_id")
        if not uid:
            emit("chat_error", {"error": "Authentication required."})
            return
        sender = db.get_user_by_id(db_path(), int(uid))
        if sender is None:
            return

        payload = data or {}
        try:
            receiver_id = int(payload.get("receiver_id"))
        except (TypeError, ValueError):
            emit("chat_error", {"error": "Invalid recipient."})
            return

        if receiver_id == sender["id"]:
            emit("chat_error", {"error": "Cannot send a private message to yourself."})
            return

        receiver = db.get_user_by_id(db_path(), receiver_id)
        if receiver is None:
            emit("chat_error", {"error": "Recipient not found."})
            return

        content = (payload.get("content") or "").strip()
        if not content or len(content) > 2000:
            emit("chat_error", {"error": "Message must be between 1 and 2000 characters."})
            return

        saved = db.save_private_message(db_path(), sender["id"], receiver_id, content)
        emit("private_message", saved, room=f"user_{sender['id']}")
        emit("private_message", saved, room=f"user_{receiver_id}")

        event = monitor.record_event(
            event_type="PRIVATE_MESSAGE_SENT",
            username=sender["username"],
            client_ip=request.remote_addr or "127.0.0.1",
            details=f"To {receiver['username']}",
            size_bytes=len(content.encode("utf-8")),
            stat_key="total_messages",
        )
        emit("network_event", event, room="network_monitor")

    @socketio.on("join_group")
    def handle_join_group(data):
        uid = session.get("user_id")
        if not uid:
            return
        try:
            group_id = int((data or {}).get("group_id"))
        except (TypeError, ValueError):
            return
        if db.is_group_member(db_path(), group_id, int(uid)):
            join_room(f"group_{group_id}")

    @socketio.on("group_message")
    def handle_group_message(data):
        uid = session.get("user_id")
        if not uid:
            emit("chat_error", {"error": "Authentication required."})
            return
        sender = db.get_user_by_id(db_path(), int(uid))
        if sender is None:
            return

        payload = data or {}
        try:
            group_id = int(payload.get("group_id"))
        except (TypeError, ValueError):
            emit("chat_error", {"error": "Invalid group."})
            return

        group = db.get_group_by_id(db_path(), group_id)
        if group is None or not db.is_group_member(db_path(), group_id, sender["id"]):
            emit("chat_error", {"error": "Access denied: you are not a member of this group."})
            return

        content = (payload.get("content") or "").strip()
        if not content or len(content) > 2000:
            emit("chat_error", {"error": "Message must be between 1 and 2000 characters."})
            return

        saved = db.save_group_message(db_path(), sender["id"], group_id, content)
        emit("group_message", saved, room=f"group_{group_id}")

        event = monitor.record_event(
            event_type="GROUP_MESSAGE_SENT",
            username=sender["username"],
            client_ip=request.remote_addr or "127.0.0.1",
            details=f"In group '{group['name']}'",
            size_bytes=len(content.encode("utf-8")),
            stat_key="total_messages",
        )
        emit("network_event", event, room="network_monitor")

    return app, socketio


app, socketio = create_app()


def _print_startup_banner(host: str, port: int) -> None:
    lan_ip = detect_lan_ipv4()
    all_ips = get_all_local_ipv4s()
    print("=" * 68)
    print("  LAN-Chat | Offline LAN Real-Time Chat & File Sharing Server")
    print("=" * 68)
    print(f"  Bind Address   : {host}:{port}")
    print(f"  Local URL      : http://127.0.0.1:{port}")
    print(f"  LAN Share URL  : http://{lan_ip}:{port}")
    if all_ips:
        print(f"  All IPv4s      : {', '.join(all_ips)}")
    print(f"  SQLite DB      : {app.config['DATABASE_PATH']}")
    print(f"  Uploads Folder : {app.config['UPLOAD_FOLDER']}")
    print("=" * 68)
    print("  Share the LAN Share URL with other computers on the same Wi-Fi/LAN.")
    print("  Press Ctrl+C to stop the server.")
    print("=" * 68)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description="Offline LAN Real-Time Chat Server")
    parser.add_argument("--host", default=app.config["HOST"], help="Host IP to bind (default: 0.0.0.0)")
    parser.add_argument("--port", type=int, default=app.config["PORT"], help="TCP port to listen on (default: 5000)")
    args = parser.parse_args()

    app.config["PORT"] = args.port
    _print_startup_banner(args.host, args.port)
    socketio.run(app, host=args.host, port=args.port, debug=False, allow_unsafe_werkzeug=True)

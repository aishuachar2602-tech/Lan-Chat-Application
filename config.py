import os
import secrets
from pathlib import Path

BASE_DIR = Path(__file__).resolve().parent
INSTANCE_DIR = BASE_DIR / "instance"
UPLOAD_DIR = BASE_DIR / "uploads"
DATABASE_PATH = INSTANCE_DIR / "chat.db"


def _load_or_create_secret_key() -> str:
    """Return SECRET_KEY from environment or persist a local key in instance/."""
    env_key = os.environ.get("CHAT_SECRET_KEY")
    if env_key:
        return env_key

    INSTANCE_DIR.mkdir(parents=True, exist_ok=True)
    key_file = INSTANCE_DIR / ".secret_key"
    if key_file.exists():
        stored = key_file.read_text(encoding="utf-8").strip()
        if stored:
            return stored

    generated = secrets.token_hex(32)
    key_file.write_text(generated, encoding="utf-8")
    return generated


class Config:
    SECRET_KEY = _load_or_create_secret_key()
    HOST = os.environ.get("CHAT_HOST", "0.0.0.0")
    PORT = int(os.environ.get("CHAT_PORT", "5000"))

    DATABASE_PATH = str(DATABASE_PATH)
    UPLOAD_FOLDER = str(UPLOAD_DIR)

    MAX_UPLOAD_MB = int(os.environ.get("MAX_UPLOAD_MB", "10"))
    MAX_CONTENT_LENGTH = MAX_UPLOAD_MB * 1024 * 1024

    ALLOWED_EXTENSIONS = {
        "txt",
        "pdf",
        "png",
        "jpg",
        "jpeg",
        "gif",
        "zip",
        "csv",
        "json",
        "md",
        "doc",
        "docx",
        "xls",
        "xlsx",
        "ppt",
        "pptx",
        "py",
        "c",
        "cpp",
        "html",
        "css",
        "js",
    }

    SESSION_COOKIE_HTTPONLY = True
    SESSION_COOKIE_SAMESITE = "Lax"
    SESSION_COOKIE_SECURE = False  # LAN HTTP uses http://SERVER_LAN_IP:5000
    PERMANENT_SESSION_LIFETIME = 86400

"""
NEXORA Drive for Desktop — Server API (additive, non-destructive).

Provides:
  - Device registration + long-lived refresh tokens (stored hashed)
  - Access tokens (short-lived) for API calls
  - File / folder listing, metadata, download (streaming), upload (reuses existing chunked system)
  - Delta / change feed for efficient sync
  - Device management & revocation
  - App version / feature gating by plan

Does NOT touch existing web sessions, files, folders, subscriptions, or UI.
All new tables are created only if missing. Existing data is never modified.
"""
from __future__ import annotations

import hashlib
import json
import os
import re
import secrets
import time
from datetime import datetime, timedelta
from functools import wraps

from flask import Blueprint, request, jsonify, g, Response, stream_with_context, abort
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.utils import secure_filename

import app as core

bp = Blueprint("desktop", __name__, url_prefix="/api/desktop/v1")

db = core.db
now = core.now
GB = core.GB
FMT = core.FMT
STORAGE = core.STORAGE

# ---------------------------------------------------------------------------
# Constants
# ---------------------------------------------------------------------------
ACCESS_TOKEN_TTL = 3600          # 1 hour
REFRESH_TOKEN_TTL_DAYS = 90
MAX_DEVICES_FREE = 1
MAX_DEVICES_PRO = 5
MIN_APP_VERSION = "1.0.0"
DEVICE_NAME_MAX = 80
TOKEN_BYTES = 32

# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------
def err(msg: str, code: int = 400, **extra):
    return jsonify(error=msg, **extra), code


def ok(**data):
    return jsonify(ok=True, **data)


def _hash_token(raw: str) -> str:
    return hashlib.sha256(raw.encode("utf-8")).hexdigest()


def _new_token() -> str:
    return secrets.token_urlsafe(TOKEN_BYTES)


def _parse_version(v: str) -> tuple:
    parts = re.findall(r"\d+", v or "0")
    return tuple(int(x) for x in (parts + ["0", "0", "0"])[:3])


def _version_ok(client_ver: str) -> bool:
    min_v = core.S().get("desktop_min_version") or MIN_APP_VERSION
    return _parse_version(client_ver) >= _parse_version(min_v)


def _desktop_enabled() -> bool:
    return (core.S().get("desktop_enabled") or "1") == "1"


def _max_devices(u) -> int:
    if core.user_is_pro(u):
        return int(core.S().get("desktop_max_devices_pro") or MAX_DEVICES_PRO)
    return int(core.S().get("desktop_max_devices_free") or MAX_DEVICES_FREE)


def _device_feature_allowed(u, feature: str) -> bool:
    """Server-side plan gating for desktop features."""
    if not core.user_is_pro(u) and feature in ("streaming", "selective_sync", "bandwidth_limit", "offline_pin"):
        # Free users still get basic sync; advanced features are Pro
        policy = core.feature_policy()
        if not policy.get(f"desktop_{feature}", False):
            return False
    return True


# ---------------------------------------------------------------------------
# Schema (additive only)
# ---------------------------------------------------------------------------
def ensure_desktop_schema():
    c = db()
    c.execute("""
    CREATE TABLE IF NOT EXISTS desktop_devices(
        id INTEGER PRIMARY KEY,
        user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
        device_id TEXT UNIQUE NOT NULL,
        device_name TEXT NOT NULL,
        platform TEXT DEFAULT 'windows',
        app_version TEXT,
        refresh_token_hash TEXT NOT NULL,
        refresh_expires TEXT NOT NULL,
        access_jti TEXT,
        last_seen TEXT,
        last_ip TEXT,
        created TEXT NOT NULL,
        revoked_at TEXT,
        user_agent TEXT
    )
    """)
    c.execute("CREATE INDEX IF NOT EXISTS ix_desk_dev_user ON desktop_devices(user_id)")
    c.execute("CREATE INDEX IF NOT EXISTS ix_desk_dev_id ON desktop_devices(device_id)")

    c.execute("""
    CREATE TABLE IF NOT EXISTS desktop_access_tokens(
        jti TEXT PRIMARY KEY,
        device_id TEXT NOT NULL,
        user_id INTEGER NOT NULL,
        expires TEXT NOT NULL,
        revoked INTEGER DEFAULT 0
    )
    """)

    # Optional change log for efficient delta sync (populated on file/folder mutations)
    c.execute("""
    CREATE TABLE IF NOT EXISTS desktop_changes(
        id INTEGER PRIMARY KEY,
        user_id INTEGER NOT NULL,
        path TEXT NOT NULL,
        kind TEXT NOT NULL,          -- create|update|delete|rename|move
        file_id INTEGER,
        folder_id INTEGER,
        meta TEXT,                   -- JSON snapshot of name/size/mtime etc.
        ts TEXT NOT NULL
    )
    """)
    c.execute("CREATE INDEX IF NOT EXISTS ix_desk_chg_user_ts ON desktop_changes(user_id, id)")

    # Seed settings if missing
    for k, v in (
        ("desktop_enabled", "1"),
        ("desktop_min_version", MIN_APP_VERSION),
        ("desktop_latest_version", "1.0.0"),
        ("desktop_download_url", ""),
        ("desktop_max_devices_free", str(MAX_DEVICES_FREE)),
        ("desktop_max_devices_pro", str(MAX_DEVICES_PRO)),
        ("desktop_changelog", "Initial NEXORA Drive for Desktop release."),
    ):
        if not c.execute("SELECT 1 FROM settings WHERE key=?", (k,)).fetchone():
            c.execute("INSERT INTO settings(key, draft, live) VALUES(?,?,?)", (k, v, v))


# Call once at import / startup (safe, idempotent)
try:
    with core.app.app_context():
        ensure_desktop_schema()
except Exception:
    pass  # will be created on first request if needed


# ---------------------------------------------------------------------------
# Auth decorators
# ---------------------------------------------------------------------------
def require_desktop_auth(f):
    """Validates Bearer access token issued by this API."""
    @wraps(f)
    def wrapper(*a, **k):
        if not _desktop_enabled():
            return err("Desktop application is currently disabled by the administrator.", 403)
        auth = request.headers.get("Authorization") or ""
        if not auth.lower().startswith("bearer "):
            return err("Missing or invalid Authorization header.", 401)
        token = auth[7:].strip()
        if not token:
            return err("Empty token.", 401)
        # Access tokens are opaque: we look up by jti that was embedded at issue time.
        # Format: <jti>.<random>  — we store only the jti part hashed? Simpler: store full hash.
        th = _hash_token(token)
        row = db().execute(
            "SELECT a.*, d.device_id, d.revoked_at AS dev_revoked, d.app_version "
            "FROM desktop_access_tokens a "
            "JOIN desktop_devices d ON d.device_id = a.device_id "
            "WHERE a.jti=? AND a.revoked=0",
            (th,)
        ).fetchone()
        # Fallback: if we stored raw jti as the token itself (simpler implementation)
        if not row:
            row = db().execute(
                "SELECT a.*, d.device_id, d.revoked_at AS dev_revoked, d.app_version "
                "FROM desktop_access_tokens a "
                "JOIN desktop_devices d ON d.device_id = a.device_id "
                "WHERE a.jti=? AND a.revoked=0",
                (token,)
            ).fetchone()
        if not row:
            return err("Invalid or expired access token.", 401)
        if row["dev_revoked"]:
            return err("Device has been revoked. Please sign in again.", 401)
        if row["expires"] < now():
            return err("Access token expired.", 401)

        u = db().execute("SELECT * FROM users WHERE id=? AND status='active' AND role='user'", (row["user_id"],)).fetchone()
        if not u:
            return err("User account inactive.", 401)
        g.desktop_user = dict(u)
        g.desktop_user["quota"] = core.quota_of(u)
        g.desktop_device_id = row["device_id"]
        g.desktop_app_version = row["app_version"]

        # Touch last_seen
        db().execute(
            "UPDATE desktop_devices SET last_seen=?, last_ip=? WHERE device_id=?",
            (now(), request.remote_addr, row["device_id"])
        )
        return f(*a, **k)
    return wrapper


# ---------------------------------------------------------------------------
# Token issuance helpers
# ---------------------------------------------------------------------------
def _issue_tokens(user_id: int, device_id: str, app_version: str | None = None):
    """Create refresh + access tokens for a device. Returns (access, refresh, expires_in)."""
    c = db()
    refresh_raw = _new_token()
    refresh_hash = _hash_token(refresh_raw)
    refresh_exp = (datetime.utcnow() + timedelta(days=REFRESH_TOKEN_TTL_DAYS)).strftime(FMT)

    access_raw = _new_token()
    access_exp = (datetime.utcnow() + timedelta(seconds=ACCESS_TOKEN_TTL)).strftime(FMT)

    # Store access token under its own value as jti (opaque)
    c.execute(
        "INSERT OR REPLACE INTO desktop_access_tokens(jti, device_id, user_id, expires, revoked) VALUES(?,?,?,?,0)",
        (access_raw, device_id, user_id, access_exp)
    )
    c.execute(
        "UPDATE desktop_devices SET refresh_token_hash=?, refresh_expires=?, app_version=?, last_seen=? WHERE device_id=?",
        (refresh_hash, refresh_exp, (app_version or "")[:32], now(), device_id)
    )
    return access_raw, refresh_raw, ACCESS_TOKEN_TTL


# ---------------------------------------------------------------------------
# Public endpoints (no auth)
# ---------------------------------------------------------------------------
@bp.route("/status")
def status():
    """Public: is desktop enabled + latest version info."""
    ensure_desktop_schema()
    S = core.S()
    return ok(
        enabled=_desktop_enabled(),
        min_version=S.get("desktop_min_version") or MIN_APP_VERSION,
        latest_version=S.get("desktop_latest_version") or "1.0.0",
        download_url=S.get("desktop_download_url") or "",
        changelog=S.get("desktop_changelog") or "",
    )


@bp.route("/auth/login", methods=["POST"])
def login():
    """
    Exchange username + password for device registration + tokens.
    Body JSON: { username, password, device_id, device_name, app_version, platform? }
    """
    ensure_desktop_schema()
    if not _desktop_enabled():
        return err("Desktop application is currently disabled by the administrator.", 403)

    j = request.get_json(silent=True) or {}
    username = (j.get("username") or "").strip()
    password = j.get("password") or ""
    device_id = (j.get("device_id") or "").strip()[:64]
    device_name = (j.get("device_name") or "Windows PC")[:DEVICE_NAME_MAX]
    app_version = (j.get("app_version") or "0.0.0")[:32]
    platform = (j.get("platform") or "windows")[:32]

    if not username or not password:
        return err("Username and password required.")
    if not device_id or not re.fullmatch(r"[A-Za-z0-9_\-]{8,64}", device_id):
        return err("Valid device_id required (8-64 alphanumeric).")

    if not _version_ok(app_version):
        return err(
            f"App version {app_version} is no longer supported. Please update to "
            f"{core.S().get('desktop_min_version') or MIN_APP_VERSION} or newer.",
            426
        )

    u = db().execute(
        "SELECT * FROM users WHERE (username=? OR email=?) AND role='user' AND status='active'",
        (username, username)
    ).fetchone()
    if not u or not check_password_hash(u["pw"], password):
        # Same generic message as web to avoid user enumeration
        return err("Invalid username or password.", 401)

    u = dict(u)
    u["quota"] = core.quota_of(u)

    # Device limit
    active = db().execute(
        "SELECT COUNT(*) FROM desktop_devices WHERE user_id=? AND revoked_at IS NULL",
        (u["id"],)
    ).fetchone()[0]
    existing = db().execute(
        "SELECT * FROM desktop_devices WHERE device_id=?", (device_id,)
    ).fetchone()

    if existing:
        if existing["user_id"] != u["id"]:
            return err("This device is registered to another account.", 403)
        if existing["revoked_at"]:
            # Re-activate
            db().execute(
                "UPDATE desktop_devices SET revoked_at=NULL, device_name=?, platform=?, last_ip=?, user_agent=? WHERE device_id=?",
                (device_name, platform, request.remote_addr, (request.user_agent.string or "")[:200], device_id)
            )
        else:
            db().execute(
                "UPDATE desktop_devices SET device_name=?, platform=?, last_ip=?, user_agent=? WHERE device_id=?",
                (device_name, platform, request.remote_addr, (request.user_agent.string or "")[:200], device_id)
            )
    else:
        if active >= _max_devices(u):
            return err(
                f"Device limit reached ({_max_devices(u)}). "
                "Revoke an existing device from the web dashboard or upgrade your plan.",
                403
            )
        db().execute(
            """INSERT INTO desktop_devices
               (user_id, device_id, device_name, platform, app_version, refresh_token_hash,
                refresh_expires, last_seen, last_ip, created, user_agent)
               VALUES(?,?,?,?,?,'pending','1970-01-01',?,?,?,?)""",
            (u["id"], device_id, device_name, platform, app_version,
             now(), request.remote_addr, now(), (request.user_agent.string or "")[:200])
        )

    access, refresh, expires_in = _issue_tokens(u["id"], device_id, app_version)

    return ok(
        access_token=access,
        refresh_token=refresh,
        expires_in=expires_in,
        token_type="Bearer",
        user={
            "id": u["id"],
            "uuid": u["uuid"],
            "username": u["username"],
            "email": u["email"],
            "full_name": u["full_name"],
            "plan": u["plan"],
            "is_pro": core.user_is_pro(u),
            "quota": u["quota"],
            "used": core.used(u["id"]),
        },
        device_id=device_id,
    )


@bp.route("/auth/refresh", methods=["POST"])
def refresh():
    """Exchange refresh token for a new access token."""
    ensure_desktop_schema()
    j = request.get_json(silent=True) or {}
    refresh_raw = (j.get("refresh_token") or "").strip()
    device_id = (j.get("device_id") or "").strip()
    if not refresh_raw or not device_id:
        return err("refresh_token and device_id required.")

    rh = _hash_token(refresh_raw)
    row = db().execute(
        "SELECT * FROM desktop_devices WHERE device_id=? AND revoked_at IS NULL",
        (device_id,)
    ).fetchone()
    if not row or row["refresh_token_hash"] != rh:
        return err("Invalid refresh token.", 401)
    if row["refresh_expires"] < now():
        return err("Refresh token expired. Please sign in again.", 401)

    u = db().execute("SELECT * FROM users WHERE id=? AND status='active' AND role='user'", (row["user_id"],)).fetchone()
    if not u:
        return err("User account inactive.", 401)

    access, new_refresh, expires_in = _issue_tokens(u["id"], device_id, row["app_version"])
    return ok(
        access_token=access,
        refresh_token=new_refresh,
        expires_in=expires_in,
        token_type="Bearer",
    )


@bp.route("/auth/logout", methods=["POST"])
@require_desktop_auth
def logout():
    """Revoke current device (or just the access token)."""
    j = request.get_json(silent=True) or {}
    revoke_device = bool(j.get("revoke_device", True))
    device_id = g.desktop_device_id
    if revoke_device:
        db().execute(
            "UPDATE desktop_devices SET revoked_at=? WHERE device_id=?",
            (now(), device_id)
        )
        db().execute(
            "UPDATE desktop_access_tokens SET revoked=1 WHERE device_id=?",
            (device_id,)
        )
    else:
        # Only invalidate current access tokens
        db().execute(
            "UPDATE desktop_access_tokens SET revoked=1 WHERE device_id=?",
            (device_id,)
        )
    return ok(message="Signed out.")


# ---------------------------------------------------------------------------
# Account / quota
# ---------------------------------------------------------------------------
@bp.route("/me")
@require_desktop_auth
def me():
    u = g.desktop_user
    used = core.used(u["id"])
    return ok(
        user={
            "id": u["id"],
            "uuid": u["uuid"],
            "username": u["username"],
            "email": u["email"],
            "full_name": u["full_name"],
            "plan": u["plan"],
            "is_pro": core.user_is_pro(u),
            "quota": u["quota"],
            "used": used,
            "free": max(u["quota"] - used, 0),
        },
        device_id=g.desktop_device_id,
        features={
            "streaming": _device_feature_allowed(u, "streaming"),
            "selective_sync": _device_feature_allowed(u, "selective_sync"),
            "bandwidth_limit": _device_feature_allowed(u, "bandwidth_limit"),
            "offline_pin": _device_feature_allowed(u, "offline_pin"),
            "versions": core.can_use(u, "versions") if hasattr(core, "can_use") else core.user_is_pro(u),
        },
    )


# ---------------------------------------------------------------------------
# File system listing & metadata
# ---------------------------------------------------------------------------
def _folder_path(folder_id, user_id):
    """Build logical path string for a folder (e.g. /Documents/Work)."""
    parts = []
    fid = folder_id
    seen = set()
    while fid:
        if fid in seen:
            break
        seen.add(fid)
        row = db().execute(
            "SELECT id, parent_id, name FROM folders WHERE id=? AND user_id=?",
            (fid, user_id)
        ).fetchone()
        if not row:
            break
        parts.append(row["name"])
        fid = row["parent_id"]
    return "/" + "/".join(reversed(parts)) if parts else "/"


@bp.route("/fs/list")
@require_desktop_auth
def fs_list():
    """
    List children of a folder.
    Query: path=/ or folder_id=123  (path takes precedence if both given)
    """
    u = g.desktop_user
    path = (request.args.get("path") or "/").strip()
    folder_id = request.args.get("folder_id", type=int)

    parent_id = None
    if path and path != "/":
        # Resolve path to folder_id
        parts = [p for p in path.strip("/").split("/") if p]
        parent_id = None
        for name in parts:
            row = db().execute(
                "SELECT id FROM folders WHERE user_id=? AND parent_id IS ? AND name=?",
                (u["id"], parent_id, name)
            ).fetchone()
            if not row:
                return err("Path not found.", 404)
            parent_id = row["id"]
        folder_id = parent_id
    elif folder_id is not None:
        if folder_id == 0:
            folder_id = None
        else:
            row = db().execute(
                "SELECT id FROM folders WHERE id=? AND user_id=?", (folder_id, u["id"])
            ).fetchone()
            if not row:
                return err("Folder not found.", 404)

    blocked = core.closed_folders(u)
    if folder_id in blocked:
        return err("Open protected folders in the web app.", 403)
    # Folders
    folders = []
    q = "SELECT id, name, parent_id, created FROM folders WHERE user_id=? AND parent_id IS ?"
    for r in db().execute(q, (u["id"], folder_id)).fetchall():
        if r["id"] in blocked: continue
        folders.append({
            "id": r["id"],
            "name": r["name"],
            "type": "folder",
            "path": _folder_path(r["id"], u["id"]),
            "created": r["created"],
        })

    # Files (not deleted)
    files = []
    q = """SELECT id, name, size, ext, fav, created, modified, stored, sha256
           FROM files WHERE user_id=? AND folder_id IS ? AND deleted_at IS NULL"""
    for r in db().execute(q, (u["id"], folder_id)).fetchall():
        files.append({
            "id": r["id"],
            "name": r["name"],
            "type": "file",
            "size": r["size"],
            "ext": r["ext"],
            "favorite": bool(r["fav"]),
            "created": r["created"],
            "modified": r["modified"] or r["created"],
            "sha256": r["sha256"],
            "path": (_folder_path(folder_id, u["id"]).rstrip("/") + "/" + r["name"]) if folder_id else ("/" + r["name"]),
        })

    return ok(
        path=_folder_path(folder_id, u["id"]) if folder_id else "/",
        folder_id=folder_id,
        folders=folders,
        files=files,
    )


@bp.route("/fs/stat")
@require_desktop_auth
def fs_stat():
    """Return metadata for a single path or id."""
    u = g.desktop_user
    file_id = request.args.get("file_id", type=int)
    folder_id = request.args.get("folder_id", type=int)
    path = (request.args.get("path") or "").strip()

    if file_id:
        r = db().execute(
            "SELECT * FROM files WHERE id=? AND user_id=? AND deleted_at IS NULL",
            (file_id, u["id"])
        ).fetchone()
        if not r or r["folder_id"] in core.closed_folders(u):
            return err("File not found.", 404)
        return ok(item={
            "id": r["id"], "name": r["name"], "type": "file", "size": r["size"],
            "ext": r["ext"], "created": r["created"], "modified": r["modified"] or r["created"],
            "sha256": r["sha256"], "folder_id": r["folder_id"],
        })

    if folder_id is not None:
        if folder_id == 0:
            return ok(item={"id": None, "name": "", "type": "folder", "path": "/"})
        r = db().execute(
            "SELECT * FROM folders WHERE id=? AND user_id=?", (folder_id, u["id"])
        ).fetchone()
        if not r or r["id"] in core.closed_folders(u):
            return err("Folder not found.", 404)
        return ok(item={
            "id": r["id"], "name": r["name"], "type": "folder",
            "path": _folder_path(r["id"], u["id"]), "parent_id": r["parent_id"],
            "created": r["created"],
        })

    return err("Provide file_id, folder_id or path.")


# ---------------------------------------------------------------------------
# Download (streaming)
# ---------------------------------------------------------------------------
@bp.route("/fs/download/<int:file_id>")
@require_desktop_auth
def fs_download(file_id):
    u = g.desktop_user
    r = db().execute(
        "SELECT * FROM files WHERE id=? AND user_id=? AND deleted_at IS NULL",
        (file_id, u["id"])
    ).fetchone()
    if not r or r["folder_id"] in core.closed_folders(u):
        return err("File not found.", 404)

    path = core.fpath(u["uuid"], r["stored"])
    if not os.path.isfile(path):
        return err("File data missing on server.", 404)

    # Support Range requests for resumable / partial downloads
    size = r["size"]
    range_header = request.headers.get("Range")
    start, end = 0, size - 1
    status = 200
    if range_header and range_header.startswith("bytes="):
        try:
            spec = range_header[6:].split("-")
            if spec[0]:
                start = int(spec[0])
            if len(spec) > 1 and spec[1]:
                end = int(spec[1])
            if start < 0 or end >= size or start > end:
                return Response(status=416, headers={"Content-Range": f"bytes */{size}"})
            status = 206
        except ValueError:
            pass

    length = end - start + 1

    def generate():
        with open(path, "rb") as f:
            f.seek(start)
            remaining = length
            while remaining > 0:
                chunk = f.read(min(1024 * 1024, remaining))
                if not chunk:
                    break
                remaining -= len(chunk)
                yield chunk

    headers = {
        "Content-Type": "application/octet-stream",
        "Content-Disposition": f'attachment; filename="{r["name"]}"',
        "Content-Length": str(length),
        "Accept-Ranges": "bytes",
    }
    if status == 206:
        headers["Content-Range"] = f"bytes {start}-{end}/{size}"

    return Response(stream_with_context(generate()), status=status, headers=headers)


# ---------------------------------------------------------------------------
# Mutations (create folder, rename, move, delete) — ownership enforced
# ---------------------------------------------------------------------------
@bp.route("/fs/mkdir", methods=["POST"])
@require_desktop_auth
def fs_mkdir():
    u = g.desktop_user
    j = request.get_json(silent=True) or {}
    name = secure_filename(str(j.get("name") or "").strip()) or "New Folder"
    parent_id = j.get("parent_id")
    if parent_id is not None:
        parent_id = int(parent_id) or None
        if parent_id in core.closed_folders(u):
            return err("Open protected folders in the web app.", 403)
        if parent_id and not db().execute(
            "SELECT 1 FROM folders WHERE id=? AND user_id=?", (parent_id, u["id"])
        ).fetchone():
            return err("Parent folder not found.", 404)

    # Prevent duplicate name in same parent
    exists = db().execute(
        "SELECT 1 FROM folders WHERE user_id=? AND parent_id IS ? AND name=?",
        (u["id"], parent_id, name)
    ).fetchone()
    if exists:
        return err("A folder with that name already exists.", 409)

    db().execute(
        "INSERT INTO folders(user_id, parent_id, name, created) VALUES(?,?,?,?)",
        (u["id"], parent_id, name, now())
    )
    fid = db().execute("SELECT last_insert_rowid()").fetchone()[0]
    _record_change(u["id"], "create", folder_id=fid, path=_folder_path(fid, u["id"]))
    return ok(folder={"id": fid, "name": name, "parent_id": parent_id})


@bp.route("/fs/rename", methods=["POST"])
@require_desktop_auth
def fs_rename():
    u = g.desktop_user
    j = request.get_json(silent=True) or {}
    new_name = secure_filename(str(j.get("name") or "").strip())
    if not new_name:
        return err("New name required.")

    file_id = j.get("file_id")
    folder_id = j.get("folder_id")

    if file_id:
        r = db().execute(
            "SELECT * FROM files WHERE id=? AND user_id=? AND deleted_at IS NULL",
            (int(file_id), u["id"])
        ).fetchone()
        if not r or r["folder_id"] in core.closed_folders(u):
            return err("File not found.", 404)
        db().execute("UPDATE files SET name=? WHERE id=?", (new_name, r["id"]))
        _record_change(u["id"], "rename", file_id=r["id"], meta=json.dumps({"old": r["name"], "new": new_name}))
        return ok(name=new_name)

    if folder_id:
        r = db().execute(
            "SELECT * FROM folders WHERE id=? AND user_id=?", (int(folder_id), u["id"])
        ).fetchone()
        if not r or r["id"] in core.closed_folders(u):
            return err("Folder not found.", 404)
        db().execute("UPDATE folders SET name=? WHERE id=?", (new_name, r["id"]))
        _record_change(u["id"], "rename", folder_id=r["id"], meta=json.dumps({"old": r["name"], "new": new_name}))
        return ok(name=new_name)

    return err("Provide file_id or folder_id.")


@bp.route("/fs/delete", methods=["POST"])
@require_desktop_auth
def fs_delete():
    """Soft-delete file or hard-delete empty folder (same rules as web)."""
    u = g.desktop_user
    j = request.get_json(silent=True) or {}
    file_id = j.get("file_id")
    folder_id = j.get("folder_id")

    if file_id:
        r = db().execute(
            "SELECT * FROM files WHERE id=? AND user_id=? AND deleted_at IS NULL",
            (int(file_id), u["id"])
        ).fetchone()
        if not r or r["folder_id"] in core.closed_folders(u):
            return err("File not found.", 404)
        db().execute("UPDATE files SET deleted_at=? WHERE id=?", (now(), r["id"]))
        _record_change(u["id"], "delete", file_id=r["id"])
        return ok(deleted=True)

    if folder_id:
        fid = int(folder_id)
        r = db().execute(
            "SELECT * FROM folders WHERE id=? AND user_id=?", (fid, u["id"])
        ).fetchone()
        if not r or r["id"] in core.closed_folders(u):
            return err("Folder not found.", 404)
        # Only allow if empty
        has_files = db().execute(
            "SELECT 1 FROM files WHERE folder_id=? AND deleted_at IS NULL LIMIT 1", (fid,)
        ).fetchone()
        has_sub = db().execute(
            "SELECT 1 FROM folders WHERE parent_id=? LIMIT 1", (fid,)
        ).fetchone()
        if has_files or has_sub:
            return err("Folder is not empty.", 409)
        db().execute("DELETE FROM folders WHERE id=?", (fid,))
        _record_change(u["id"], "delete", folder_id=fid)
        return ok(deleted=True)

    return err("Provide file_id or folder_id.")


# ---------------------------------------------------------------------------
# Delta / change feed
# ---------------------------------------------------------------------------
def _record_change(user_id, kind, path=None, file_id=None, folder_id=None, meta=None):
    try:
        db().execute(
            "INSERT INTO desktop_changes(user_id, path, kind, file_id, folder_id, meta, ts) VALUES(?,?,?,?,?,?,?)",
            (user_id, path or "", kind, file_id, folder_id, meta, now())
        )
    except Exception:
        pass  # never break main flow


@bp.route("/fs/delta")
@require_desktop_auth
def fs_delta():
    """
    Return changes since a cursor (change id).
    Query: since=<id>  (0 = full snapshot not supported here; client should list first)
    """
    u = g.desktop_user
    since = request.args.get("since", 0, type=int)
    limit = min(request.args.get("limit", 500, type=int), 2000)

    rows = db().execute(
        "SELECT * FROM desktop_changes WHERE user_id=? AND id>? ORDER BY id LIMIT ?",
        (u["id"], since, limit)
    ).fetchall()

    changes = []
    last_id = since
    for r in rows:
        changes.append({
            "id": r["id"],
            "kind": r["kind"],
            "path": r["path"],
            "file_id": r["file_id"],
            "folder_id": r["folder_id"],
            "meta": json.loads(r["meta"]) if r["meta"] else None,
            "ts": r["ts"],
        })
        last_id = r["id"]

    return ok(changes=changes, cursor=last_id, has_more=len(rows) == limit)


# ---------------------------------------------------------------------------
# Upload bridge — reuses existing /upload/* chunked API after auth
# The desktop client should:
#   1. Obtain access token from this API
#   2. Call existing /upload/init, /upload/<sid>/chunk/..., /upload/<sid>/complete
#      with the same Authorization: Bearer <access_token>
# To make that work we also accept desktop Bearer tokens in the uploads blueprint.
# ---------------------------------------------------------------------------

# ---------------------------------------------------------------------------
# Device list (for the signed-in user)
# ---------------------------------------------------------------------------
@bp.route("/devices")
@require_desktop_auth
def devices():
    u = g.desktop_user
    rows = db().execute(
        "SELECT device_id, device_name, platform, app_version, last_seen, last_ip, created, revoked_at "
        "FROM desktop_devices WHERE user_id=? ORDER BY last_seen DESC",
        (u["id"],)
    ).fetchall()
    return ok(devices=[dict(r) for r in rows], max_devices=_max_devices(u))


@bp.route("/devices/<device_id>/revoke", methods=["POST"])
@require_desktop_auth
def revoke_device(device_id):
    u = g.desktop_user
    row = db().execute(
        "SELECT * FROM desktop_devices WHERE device_id=? AND user_id=?",
        (device_id, u["id"])
    ).fetchone()
    if not row:
        return err("Device not found.", 404)
    db().execute(
        "UPDATE desktop_devices SET revoked_at=? WHERE device_id=?",
        (now(), device_id)
    )
    db().execute(
        "UPDATE desktop_access_tokens SET revoked=1 WHERE device_id=?",
        (device_id,)
    )
    return ok(revoked=True)


# ---------------------------------------------------------------------------
# Hook for uploads.py to accept desktop Bearer tokens
# ---------------------------------------------------------------------------
def desktop_user_from_bearer():
    """Called from uploads.py / other APIs to resolve a desktop access token."""
    if not _desktop_enabled(): return None
    auth = request.headers.get("Authorization") or ""
    if not auth.lower().startswith("bearer "):
        return None
    token = auth[7:].strip()
    if not token:
        return None
    row = db().execute(
        "SELECT a.user_id, a.expires, a.revoked, d.revoked_at AS dev_revoked "
        "FROM desktop_access_tokens a "
        "JOIN desktop_devices d ON d.device_id = a.device_id "
        "WHERE a.jti=? AND a.revoked=0",
        (token,)
    ).fetchone()
    if not row or row["revoked"] or row["dev_revoked"] or row["expires"] < now():
        return None
    u = db().execute("SELECT * FROM users WHERE id=? AND status='active' AND role='user'", (row["user_id"],)).fetchone()
    if not u:
        return None
    return dict(u)

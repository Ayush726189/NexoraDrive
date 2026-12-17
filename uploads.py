"""Chunked, resumable uploads (up to the admin-configured max, default 20 GB).
Chunks are streamed straight to a sparse part file at their offset (no RAM buffering, no second copy on assembly).
State lives in the database + part file on disk, so server restarts and network drops are safe."""
import os, re, uuid, hashlib, shutil
from datetime import datetime, timedelta
from flask import Blueprint, request, jsonify
import app as core

bp = Blueprint("up", __name__)
db, now, GB, FMT = core.db, core.now, core.GB, core.FMT
MIN_CHUNK = 8 * 1024 * 1024
SID = re.compile(r"^[0-9a-f]{32}$")

def err(msg, code=400, **k): return jsonify(error=msg, **k), code
def chunk_size_for(size): return max(MIN_CHUNK, -(-size // 4000))        # never more than ~4000 chunks
def part_path(u, sid): return os.path.join(core.STORAGE, "users", u["uuid"], "temporary", sid + ".part")
def reserved(uid): return db().execute("SELECT COALESCE(SUM(size),0) FROM upload_sessions WHERE user_id=? AND status='active'", (uid,)).fetchone()[0]
def pending_disk(): return db().execute("SELECT COALESCE(SUM(size-bytes),0) FROM upload_sessions WHERE status='active'").fetchone()[0]

def content_ok(ext, head):
    sigs = core.SIGS.get(ext)
    return not ((sigs and not any(head.startswith(s) for s in sigs)) or (ext == "mp4" and head[4:8] != b"ftyp") or (ext in ("txt", "csv") and b"\x00" in head))

def drop_session(s, status):
    u = db().execute("SELECT uuid FROM users WHERE id=?", (s["user_id"],)).fetchone()
    if u:
        try: os.remove(os.path.join(core.STORAGE, "users", u[0], "temporary", s["id"] + ".part"))
        except OSError: pass
    db().execute("DELETE FROM upload_chunks WHERE sid=?", (s["id"],)); db().execute("UPDATE upload_sessions SET status=?, updated=? WHERE id=?", (status, now(), s["id"]))

def purge_expired():
    """Abandoned uploads are cleaned up after the configured retention period; their quota reservation is released."""
    hrs = float(core.S().get("upload_retention_hours") or 48); cut = (datetime.utcnow() - timedelta(hours=hrs)).strftime(FMT)
    n = 0
    for s in db().execute("SELECT * FROM upload_sessions WHERE status='active' AND updated<?", (cut,)).fetchall(): drop_session(s, "expired"); n += 1
    db().execute("DELETE FROM upload_sessions WHERE status!='active' AND updated<?", ((datetime.utcnow() - timedelta(days=30)).strftime(FMT),))
    return n

def api_user():
    """Resolve user from web session OR from NEXORA Drive desktop Bearer token."""
    u = core.cur_user()
    if u and not u.get("must_change"):
        return u
    # Desktop client: Authorization: Bearer <access_token>
    try:
        from desktop_api import desktop_user_from_bearer
        du = desktop_user_from_bearer()
        if du:
            du = dict(du)
            du["quota"] = core.quota_of(du)
            return du
    except Exception:
        pass
    return None

def mine(sid):
    u = api_user()
    if not u: return None, None, err("Login required.", 401)
    if not SID.match(sid): return u, None, err("Unknown upload.", 404)
    s = db().execute("SELECT * FROM upload_sessions WHERE id=? AND user_id=?", (sid, u["id"])).fetchone()   # ownership enforced here
    if s and s["folder_id"] in core.closed_folders(u) and request.endpoint!="up.cancel": return u, None, err("Unlock the folder first.", 403)
    return (u, s, None) if s else (u, None, err("Unknown upload.", 404))

def ensure_folders(uid, parent, relpath):
    parts = [core.studio.display_name(p)[:80] or "folder" for p in relpath.split("/")[:-1] if p not in ("", ".", "..")]
    for name in parts:
        r = db().execute("SELECT id FROM folders WHERE user_id=? AND parent_id IS ? AND name=?", (uid, parent, name)).fetchone()
        if r: parent = r[0]
        else:
            db().execute("INSERT INTO folders(user_id,parent_id,name,created) VALUES(?,?,?,?)", (uid, parent, name, now())); parent = db().execute("SELECT last_insert_rowid()").fetchone()[0]
    return parent

def info(s, resumed=False):
    got = [r[0] for r in db().execute("SELECT idx FROM upload_chunks WHERE sid=? ORDER BY idx", (s["id"],))]
    return dict(id=s["id"], chunk_size=s["chunk_size"], total=s["total"], size=s["size"], status=s["status"], received=got, resumed=resumed)

@bp.route("/upload/init", methods=["POST"])
def init():
    u = api_user()
    if not u: return err("Login required.", 401)
    j = request.get_json(silent=True) or {}
    rel = str(j.get("relpath") or j.get("name") or ""); name = core.studio.display_name(str(j.get("name", ""))) or "file"
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    try: size = int(j.get("size", 0)); folder = int(j["folder"]) if j.get("folder") else None
    except (TypeError, ValueError): return err("Invalid request.")
    S = core.S(); fp = str(j.get("fingerprint", ""))[:200]
    if ext not in core.ALLOWED or ext not in S["allowed_types"].split(","): return err(f"{name}: file type not allowed.")
    if size <= 0: return err(f"{name}: file is empty.")
    maxb = int(float(S.get("max_file_gb") or 20) * GB)
    if size > maxb: return err(f"{name}: larger than the {core.fmt(maxb)} per-file limit.", 413)
    purge_expired()
    c = db()
    if folder and not c.execute("SELECT 1 FROM folders WHERE id=? AND user_id=?", (folder, u["id"])).fetchone(): return err("Unknown folder.", 404)
    if folder in core.closed_folders(u): return err("Unlock this folder first.", 403)
    if len(rel)>4096 or any(len(part)>80 for part in rel.split("/")[:-1]):
        return err("Shorten the folder path and try again.")
    dest=folder
    for part in rel.split("/")[:-1]:
        if part in ("",".",".."):continue
        child=c.execute("SELECT id FROM folders WHERE user_id=? AND parent_id IS ? AND name=?",(u["id"],dest,core.studio.display_name(part) or "folder")).fetchone()
        if not child: break
        dest=child[0]
        if dest in core.closed_folders(u):return err("Unlock the folder first.",403)
    old = c.execute("SELECT * FROM upload_sessions WHERE user_id=? AND status='active' AND name=? AND size=? AND fingerprint=? AND folder_id IS ? AND relpath=?", (u["id"], name, size, fp, dest, rel)).fetchone()
    if old: return jsonify(info(old, True))                                       # resume an interrupted upload
    c.execute("BEGIN IMMEDIATE")                                                  # atomic: concurrent uploads cannot oversubscribe the quota
    try:
        if core.used(u["id"]) + reserved(u["id"]) + size > u["quota"]:
            c.execute("ROLLBACK"); free = max(u["quota"] - core.used(u["id"]) - reserved(u["id"]), 0)
            return err(f"{name}: not enough storage space ({core.fmt(free)} available).", 413, kind="quota")
        free_disk = shutil.disk_usage(core.STORAGE).free - pending_disk() - int(float(S.get("disk_reserve_gb") or 1) * GB)
        if size > free_disk:
            c.execute("ROLLBACK"); return err(f"{name}: the server does not have enough free disk space for this upload.", 507, kind="disk")
        dest = ensure_folders(u["id"], folder, rel) if "/" in rel else folder
        if dest in core.closed_folders(u):
            c.execute("ROLLBACK")
            return err("Unlock the destination folder first.", 403)
        cs = chunk_size_for(size); sid = uuid.uuid4().hex
        c.execute("INSERT INTO upload_sessions(id,user_id,name,size,chunk_size,total,folder_id,relpath,fingerprint,created,updated) VALUES(?,?,?,?,?,?,?,?,?,?,?)",
                  (sid, u["id"], name, size, cs, -(-size // cs), dest, rel, fp, now(), now()))
        c.execute("COMMIT")
    except Exception:
        c.execute("ROLLBACK"); raise
    os.makedirs(os.path.join(core.STORAGE, "users", u["uuid"], "temporary"), exist_ok=True)
    return jsonify(info(c.execute("SELECT * FROM upload_sessions WHERE id=?", (sid,)).fetchone()))

@bp.route("/upload/<sid>/status")
def status(sid):
    u, s, e = mine(sid)
    return e or jsonify(info(s))

@bp.route("/upload/<sid>/chunk/<int:idx>", methods=["POST"])
def chunk(sid, idx):
    u, s, e = mine(sid)
    if e: return e
    if s["status"] != "active": return err("This upload is no longer active.", 409)
    if idx < 0 or idx >= s["total"]: return err("Chunk index out of range.")
    start = idx * s["chunk_size"]; expected = min(s["chunk_size"], s["size"] - start)
    if request.content_length is not None and request.content_length != expected: return err(f"Chunk must be exactly {expected} bytes.")
    path = part_path(u, sid)
    if not os.path.exists(path): open(path, "ab").close()
    h = hashlib.sha256(); n = 0
    with open(path, "r+b") as f:                                                  # streamed in 1 MiB blocks; never the whole chunk in RAM
        f.seek(start)
        while True:
            b = request.stream.read(1 << 20)
            if not b: break
            n += len(b)
            if n > expected: return err("Chunk too large.")
            h.update(b); f.write(b)
    if n != expected: return err(f"Chunk incomplete ({n} of {expected} bytes).")
    digest = h.hexdigest(); claimed = (request.headers.get("X-Chunk-SHA256") or "").lower()
    if claimed and claimed != digest: return err("Chunk failed its integrity check; please resend.", 422, retry=True)
    c = db(); prev = c.execute("SELECT sha256 FROM upload_chunks WHERE sid=? AND idx=?", (sid, idx)).fetchone()
    c.execute("INSERT OR REPLACE INTO upload_chunks VALUES(?,?,?,?)", (sid, idx, n, digest))
    c.execute("UPDATE upload_sessions SET received=(SELECT COUNT(*) FROM upload_chunks WHERE sid=?), bytes=(SELECT COALESCE(SUM(size),0) FROM upload_chunks WHERE sid=?), updated=? WHERE id=?", (sid, sid, now(), sid))
    try:
        import monitor as mon
        mon.on_chunk_received(u["id"], n)
    except Exception:
        pass
    return jsonify(ok=True, duplicate=bool(prev and prev[0] == digest), received=c.execute("SELECT received FROM upload_sessions WHERE id=?", (sid,)).fetchone()[0])

@bp.route("/upload/<sid>/complete", methods=["POST"])
def complete(sid):
    u, s, e = mine(sid)
    if e: return e
    c = db()
    if s["folder_id"] in core.closed_folders(u): return err("Unlock this folder first.", 403)
    if s["status"] == "complete":
        f = c.execute("SELECT id FROM files WHERE user_id=? AND stored=?", (u["id"], sid)).fetchone(); return jsonify(ok=True, file=f[0] if f else None)
    if s["status"] != "active": return err("This upload is no longer active.", 409)
    rows = c.execute("SELECT idx,sha256 FROM upload_chunks WHERE sid=? ORDER BY idx", (sid,)).fetchall()
    if len(rows) != s["total"]:
        have = {r[0] for r in rows}; return err("Some chunks are missing.", 409, missing=[i for i in range(s["total"]) if i not in have][:100])
    p = part_path(u, sid)
    if not os.path.isfile(p) or os.path.getsize(p) != s["size"]: return err("Assembled size does not match; please retry the upload.", 409)
    ext = s["name"].rsplit(".", 1)[-1].lower() if "." in s["name"] else ""
    with open(p, "rb") as fh: head = fh.read(16)
    if not content_ok(ext, head): drop_session(s, "cancelled"); return err(f"{s['name']}: content does not match its file type.", 422)
    digest = hashlib.sha256("".join(r[1] for r in rows).encode()).hexdigest()   # integrity digest over every verified chunk digest
    dest = core.fpath(u["uuid"], sid); os.makedirs(os.path.dirname(dest), exist_ok=True)
    c.execute("BEGIN IMMEDIATE")
    try:
        # Pro versioning: if same name already exists in this folder, snapshot it first
        existing = c.execute(
            "SELECT * FROM files WHERE user_id=? AND folder_id IS ? AND name=? AND deleted_at IS NULL",
            (u["id"], s["folder_id"], s["name"])
        ).fetchone()
        extra_quota = s["size"]
        if existing and core.user_is_pro(u):
            # versioning keeps old bytes on disk → need room for both until prune
            extra_quota = s["size"]  # new file size; old stays as version
        if core.used(u["id"]) + extra_quota > u["quota"]:
            c.execute("ROLLBACK"); return err("Not enough storage space to finish this upload.", 413, kind="quota")
        if existing and core.user_is_pro(u):
            try:
                core.save_file_version(u, existing, max_versions=5)
            except Exception:
                pass  # do not fail the upload if versioning fails
            # Replace existing record's stored file
            old_path = core.fpath(u["uuid"], existing["stored"])
            os.replace(p, dest)
            # remove previous primary blob if different path
            if existing["stored"] != sid and os.path.isfile(old_path):
                try: os.remove(old_path)
                except OSError: pass
            c.execute(
                "UPDATE files SET stored=?, size=?, ext=?, sha256=?, modified=? WHERE id=?",
                (sid, s["size"], ext, digest, now(), existing["id"])
            )
            file_id = existing["id"]
        else:
            os.replace(p, dest)  # same filesystem: instant, no copy of a 20 GB file
            c.execute(
                "INSERT INTO files(user_id,folder_id,name,stored,size,ext,created,sha256) VALUES(?,?,?,?,?,?,?,?)",
                (u["id"], s["folder_id"], s["name"], sid, s["size"], ext, now(), digest)
            )
            file_id = c.execute("SELECT id FROM files WHERE stored=?", (sid,)).fetchone()[0]
        c.execute("UPDATE upload_sessions SET status='complete', updated=? WHERE id=?", (now(), sid)); c.execute("COMMIT")
    except Exception:
        c.execute("ROLLBACK")
        if os.path.exists(dest) and not os.path.exists(p): os.replace(dest, p)
        raise
    c.execute("DELETE FROM upload_chunks WHERE sid=?", (sid,)); c.execute("INSERT INTO events(kind,user_id,ts) VALUES('upload',?,?)", (u["id"], now())); core.snap_usage(u["id"])
    return jsonify(ok=True, file=file_id, digest=digest)

@bp.route("/upload/<sid>/cancel", methods=["POST"])
def cancel(sid):
    u, s, e = mine(sid)
    if e: return e
    if s["status"] == "active": drop_session(s, "cancelled")
    return jsonify(ok=True)


@bp.route("/upload/sessions")
def list_sessions():
    """Active upload sessions for the current user (for manager / resume awareness)."""
    u = api_user()
    if not u:
        return err("Login required.", 401)
    rows = db().execute(
        "SELECT id, name, size, bytes, status, folder_id, relpath, created, updated, received, total "
        "FROM upload_sessions WHERE user_id=? AND status='active' ORDER BY updated DESC LIMIT 100",
        (u["id"],),
    ).fetchall()
    out = []
    for r in rows:
        size = r["size"] or 0
        done = r["bytes"] or 0
        out.append({
            "id": r["id"], "name": r["name"], "size": size, "bytes": done,
            "pct": int(done * 100 / size) if size else 0,
            "status": r["status"], "folder_id": r["folder_id"], "relpath": r["relpath"],
            "created": r["created"], "updated": r["updated"],
            "received": r["received"], "total": r["total"],
        })
    return jsonify(ok=True, sessions=out, parallel=core.upload_worker_count(u))

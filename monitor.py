"""Live transfer speed & server performance monitor (Pro).

All speeds are derived from real byte counters and timestamps.
Nothing is simulated or randomized.
"""
import os, time, secrets, threading
from collections import defaultdict, deque
from flask import Blueprint, request, jsonify, Response, stream_with_context, g
import app as core

bp = Blueprint("monitor", __name__)
db, now = core.db, core.now

# In-process rolling samples: user_id -> deque of (ts, up_bytes, down_bytes)
# Used for short-window server-observed throughput from this worker.
_LOCK = threading.Lock()
_SAMPLES = defaultdict(lambda: deque(maxlen=120))  # ~2 min at 1s
_PEAKS = defaultdict(lambda: {"up": 0.0, "down": 0.0})
_TOTALS = defaultdict(lambda: {"up": 0, "down": 0})
_ACTIVE = defaultdict(lambda: {"up": 0, "down": 0})
_LAST_CHUNK = {}  # sid -> (ts, bytes) for rate calc on chunk complete
_RATE_LIMIT = defaultdict(lambda: deque(maxlen=30))  # uid -> request timestamps


def _pro_user():
    u = core.cur_user()
    if not u or u.get("must_change"):
        return None
    if not core.user_is_pro(u):
        return None
    policy = core.feature_policy()
    if not policy.get("pro_speed_monitor", True):
        return None
    return u


def _rate_ok(uid, limit_per_min=60):
    t = time.time()
    q = _RATE_LIMIT[uid]
    while q and t - q[0] > 60:
        q.popleft()
    if len(q) >= limit_per_min:
        return False
    q.append(t)
    return True


def record_upload_bytes(uid, nbytes):
    """Called from upload chunk handler — real server ingress."""
    if nbytes <= 0:
        return
    t = time.time()
    with _LOCK:
        _TOTALS[uid]["up"] += nbytes
        _SAMPLES[uid].append((t, nbytes, 0))
        # instantaneous estimate vs last second window
        window = [s for s in _SAMPLES[uid] if t - s[0] <= 1.5]
        rate = sum(s[1] for s in window) / max(0.001, (window[-1][0] - window[0][0]) if len(window) > 1 else 1.0)
        if rate > _PEAKS[uid]["up"]:
            _PEAKS[uid]["up"] = rate


def record_download_bytes(uid, nbytes):
    """Called when a download is served — server egress estimate (file size at start)."""
    if nbytes <= 0:
        return
    t = time.time()
    with _LOCK:
        _TOTALS[uid]["down"] += nbytes
        _SAMPLES[uid].append((t, 0, nbytes))
        window = [s for s in _SAMPLES[uid] if t - s[0] <= 1.5]
        rate = sum(s[2] for s in window) / max(0.001, (window[-1][0] - window[0][0]) if len(window) > 1 else 1.0)
        if rate > _PEAKS[uid]["down"]:
            _PEAKS[uid]["down"] = rate


def set_active(uid, up=None, down=None):
    with _LOCK:
        if up is not None:
            _ACTIVE[uid]["up"] = max(0, int(up))
        if down is not None:
            _ACTIVE[uid]["down"] = max(0, int(down))


def _window_rate(uid, kind, seconds=5.0):
    t = time.time()
    with _LOCK:
        samples = list(_SAMPLES[uid])
    recent = [s for s in samples if t - s[0] <= seconds]
    if not recent:
        return 0.0
    if kind == "up":
        total = sum(s[1] for s in recent)
    else:
        total = sum(s[2] for s in recent)
    span = max(0.001, recent[-1][0] - recent[0][0]) if len(recent) > 1 else max(0.001, seconds)
    return total / span


def _history(uid, seconds=60):
    t = time.time()
    with _LOCK:
        samples = list(_SAMPLES[uid])
        peaks = dict(_PEAKS[uid])
        totals = dict(_TOTALS[uid])
        active = dict(_ACTIVE[uid])
    # Build 1s buckets for last N seconds
    buckets_up = [0.0] * seconds
    buckets_down = [0.0] * seconds
    for ts, ub, db_ in samples:
        i = int(t - ts)
        if 0 <= i < seconds:
            idx = seconds - 1 - i
            buckets_up[idx] += ub
            buckets_down[idx] += db_
    return {
        "up_history": buckets_up,
        "down_history": buckets_down,
        "peak_up": peaks.get("up", 0.0),
        "peak_down": peaks.get("down", 0.0),
        "total_up": totals.get("up", 0),
        "total_down": totals.get("down", 0),
        "active_up": active.get("up", 0),
        "active_down": active.get("down", 0),
    }


def _monitor_cfg():
    lim = core.feature_limits()
    return {
        "enabled": bool(core.feature_policy().get("pro_speed_monitor", True)),
        "interval_ms": max(500, min(5000, int(lim.get("speed_poll_ms", 1000)))),
        "history_sec": max(15, min(120, int(lim.get("speed_history_sec", 60)))),
        "speed_test": bool(core.feature_policy().get("pro_speed_test", True)),
        "server_metrics": bool(core.feature_policy().get("pro_server_metrics", True)),
    }


@bp.route("/api/monitor/ping")
def ping():
    """Latency probe — returns server receive time; client measures RTT."""
    u = _pro_user()
    if not u:
        return jsonify(error="Pro speed monitor required."), 403
    if not _rate_ok(u["id"], 120):
        return jsonify(error="Rate limited."), 429
    t0 = time.time()
    return jsonify(ok=True, server_ts=t0, cfg=_monitor_cfg())


@bp.route("/api/monitor/snapshot")
def snapshot():
    """Server-side transfer snapshot for the current Pro user."""
    u = _pro_user()
    if not u:
        return jsonify(error="Pro speed monitor required."), 403
    if not _rate_ok(u["id"], 90):
        return jsonify(error="Rate limited."), 429
    cfg = _monitor_cfg()
    hist = _history(u["id"], cfg["history_sec"])
    # Active upload sessions from DB (authoritative)
    rows = db().execute(
        "SELECT id, name, size, bytes, status, created, updated FROM upload_sessions "
        "WHERE user_id=? AND status='active' ORDER BY updated DESC LIMIT 50",
        (u["id"],),
    ).fetchall()
    transfers = []
    for r in rows:
        size = r["size"] or 0
        done = r["bytes"] or 0
        pct = int(done * 100 / size) if size else 0
        transfers.append({
            "id": r["id"],
            "name": r["name"],
            "type": "upload",
            "size": size,
            "transferred": done,
            "pct": pct,
            "status": r["status"],
            "started": r["created"],
            "updated": r["updated"],
        })
    up_rate = _window_rate(u["id"], "up", 3.0)
    down_rate = _window_rate(u["id"], "down", 3.0)
    # Average over history window
    up_hist = hist["up_history"]
    down_hist = hist["down_history"]
    avg_up = sum(up_hist) / max(1, len([x for x in up_hist if x > 0]) or 1)
    avg_down = sum(down_hist) / max(1, len([x for x in down_hist if x > 0]) or 1)
    # If mostly idle zeros, average of non-zero buckets is better already
    if sum(1 for x in up_hist if x > 0) == 0:
        avg_up = 0.0
    else:
        avg_up = sum(up_hist) / len(up_hist)
    if sum(1 for x in down_hist if x > 0) == 0:
        avg_down = 0.0
    else:
        avg_down = sum(down_hist) / len(down_hist)
    payload = {
        "ok": True,
        "source": "server",
        "ts": time.time(),
        "cfg": cfg,
        "current_up": up_rate,
        "current_down": down_rate,
        "avg_up": avg_up,
        "avg_down": avg_down,
        "peak_up": hist["peak_up"],
        "peak_down": hist["peak_down"],
        "total_up": hist["total_up"],
        "total_down": hist["total_down"],
        "active_up": len(transfers),
        "active_down": hist["active_down"],
        "active_transfers": len(transfers) + hist["active_down"],
        "up_history": up_hist,
        "down_history": down_hist,
        "transfers": transfers,
        "note": "Server metrics reflect data received/sent by this NEXORA process. Client-observed speeds may differ due to network buffering and browser behaviour.",
    }
    if cfg["server_metrics"]:
        try:
            disk = os.statvfs(core.STORAGE)
            payload["storage"] = {
                "free": disk.f_bavail * disk.f_frsize,
                "total": disk.f_blocks * disk.f_frsize,
            }
        except Exception:
            payload["storage"] = None
        payload["health"] = "ok"
    return jsonify(payload)


@bp.route("/api/monitor/client-report", methods=["POST"])
def client_report():
    """Accept client-observed transfer totals (authenticated). Used to refine active counts."""
    u = _pro_user()
    if not u:
        return jsonify(error="Pro speed monitor required."), 403
    if not _rate_ok(u["id"], 90):
        return jsonify(error="Rate limited."), 429
    j = request.get_json(silent=True) or {}
    try:
        up_n = max(0, min(32, int(j.get("active_up") or 0)))
        down_n = max(0, min(32, int(j.get("active_down") or 0)))
    except (TypeError, ValueError):
        return jsonify(error="Invalid payload."), 400
    set_active(u["id"], up=up_n, down=down_n)
    # Optional client peak reporting is ignored for server peaks (avoid pollution)
    return jsonify(ok=True)


@bp.route("/api/monitor/speedtest/download")
def speedtest_download():
    """Serve a fixed-size random payload for a real download throughput test."""
    u = _pro_user()
    if not u:
        return jsonify(error="Pro required."), 403
    if not _monitor_cfg()["speed_test"]:
        return jsonify(error="Speed test disabled."), 403
    if not _rate_ok(u["id"], 10):
        return jsonify(error="Rate limited."), 429
    # 2 MiB of random data — enough for a meaningful sample without heavy load
    size = 2 * 1024 * 1024
    data = os.urandom(size)
    record_download_bytes(u["id"], size)

    def generate():
        yield data

    return Response(
        stream_with_context(generate()),
        mimetype="application/octet-stream",
        headers={
            "Content-Length": str(size),
            "Cache-Control": "no-store",
            "X-Nexora-Speedtest": "1",
        },
    )


@bp.route("/api/monitor/speedtest/upload", methods=["POST"])
def speedtest_upload():
    """Accept a temporary upload body and discard it — measures real ingress."""
    u = _pro_user()
    if not u:
        return jsonify(error="Pro required."), 403
    if not _monitor_cfg()["speed_test"]:
        return jsonify(error="Speed test disabled."), 403
    if not _rate_ok(u["id"], 10):
        return jsonify(error="Rate limited."), 429
    max_size = 2 * 1024 * 1024
    n = 0
    t0 = time.time()
    while True:
        chunk = request.stream.read(65536)
        if not chunk:
            break
        n += len(chunk)
        if n > max_size:
            return jsonify(error="Test payload too large."), 413
    elapsed = max(0.001, time.time() - t0)
    record_upload_bytes(u["id"], n)
    return jsonify(ok=True, bytes=n, seconds=elapsed, bytes_per_sec=n / elapsed)


# Hook helpers for uploads.py
def on_chunk_received(uid, nbytes):
    record_upload_bytes(uid, nbytes)

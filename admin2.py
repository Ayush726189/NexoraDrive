"""Super Admin modules: Website Builder, Visual Effects, User Storage Control, Upload Manager, Email, Admin accounts."""
import os, re, json, secrets, shutil
from flask import request, redirect, url_for, render_template, flash, abort, send_file
from werkzeug.utils import secure_filename
from werkzeug.security import generate_password_hash
import app as core
import uploads
from admin import bp, need, log, adm, db, now, fmt, GB, one, page_of, publish_all, common_action, versions, set_quota, ROLE_PERMS

# ---------- Website builder (sections stored as versioned JSON in the settings table) ----------
SEC_SRC = {"features": "title_features", "steps": "title_how", "security": "title_security", "faq": "title_faq", "about": None}
LABEL = {"hero": "Hero", "features": "Features", "steps": "How it works", "pricing": "Pricing", "security": "Security", "faq": "FAQ", "stats": "Statistics", "testimonials": "Testimonials", "about": "About + contact", "install": "Install app", "custom": "Custom section"}
HINT = {"features": "One per line: Title|Description|icon", "steps": "One step per line", "security": "One per line: Title|Description|icon", "faq": "One per line: Question|Answer", "stats": "One per line: Value|Label", "testimonials": "One per line: Name|Quote|Role", "custom": "Free text (plain text, never HTML)", "about": "Paragraph text"}

def draft_layout(): return core.get_layout(core.S(live=False))
def save_layout(items):
    db().execute("UPDATE settings SET draft=? WHERE key='layout'", (json.dumps(items),))

def pack(s): return {k: s[k] for k in ("id", "type", "visible", "title", "body", "image", "bg", "align", "pad")}

@bp.route("/builder", methods=["GET", "POST"])
@need
def builder():
    items = [pack(s) for s in draft_layout()]; idx = lambda i: next((n for n, s in enumerate(items) if s["id"] == i), None)
    if request.method == "POST":
        f = request.form; a = f["action"]; i = idx(f.get("id", "")); back = redirect(url_for("admin.builder"))
        if common_action(a, ["layout"]): return back
        if a == "add":
            t = f.get("type")
            if t not in core.SECTION_TYPES or t == "hero": flash("Choose a valid section type.", "error"); return back
            items.append(dict(id=t + secrets.token_hex(2), type=t, visible=True, title=f.get("title", "")[:200] or LABEL[t], body="", image="", bg="", align="left", pad=None)); flash("Section added to the draft.")
        elif a == "reorder":
            order = [x for x in f.get("order", "").split(",") if idx(x) is not None]; rest = [s["id"] for s in items if s["id"] not in order]
            items = [items[idx(x)] for x in order + rest]; flash("Order saved to the draft.")
        elif i is None: flash("Section not found.", "error"); return back
        elif a == "move":
            j = i + (-1 if f.get("dir") == "up" else 1)
            if 0 <= j < len(items): items[i], items[j] = items[j], items[i]
        elif a == "toggle": items[i]["visible"] = not items[i]["visible"]
        elif a == "delete": items.pop(i); flash("Section deleted from the draft.")
        elif a == "dup":
            s = dict(items[i])
            if s["type"] == "hero": flash("The hero can only exist once.", "error"); return back
            S = core.S(live=False)
            if not s["body"] and s["type"] in SEC_SRC: s["body"] = S.get(s["type"] if s["type"] != "steps" else "steps", "")
            if not s["title"] and SEC_SRC.get(s["type"]): s["title"] = S.get(SEC_SRC[s["type"]], "")
            s["id"] = s["type"] + secrets.token_hex(2); items.insert(i + 1, s); flash("Section duplicated.")
        elif a == "update":
            s = items[i]; bg = f.get("bg", "").strip(); pad = f.get("pad", "").strip(); bad = []
            if bg not in ("", "surface") and not re.fullmatch(r"#[0-9a-fA-F]{6}", bg): bad.append("background colour")
            if pad and not (pad.isdigit() and int(pad) <= 240): bad.append("padding (0-240)")
            if f.get("align") not in ("left", "center"): bad.append("alignment")
            name, err = core.save_image(request.files.get("image"), core.BRAND_DIR)
            if err: bad.append(err)
            if bad: flash("Nothing was saved. Fix: " + ", ".join(bad) + ".", "error"); return back
            s.update(title=f.get("title", "")[:200], body=f.get("body", "")[:4000], bg=bg, align=f["align"], pad=int(pad) if pad else None, visible=bool(f.get("visible")))
            if f.get("rm_image"): s["image"] = ""
            if name: s["image"] = name
            flash("Section saved to the draft.")
        else: abort(400)
        save_layout(items); log("builder." + a, f.get("id", "")); return back
    return render_template("adm/builder.html", items=items, labels=LABEL, hints=HINT, versions=versions(), types=[t for t in core.SECTION_TYPES if t != "hero"])

# ---------- Visual effects ----------
FX_TYPES = ["floating", "falling", "snow", "dots", "stars", "shapes", "glow", "bubbles"]; SHAPES = ["circle", "square", "triangle", "star"]; DIRS = ["down", "up", "left", "right", "any"]

def clean_fx(f, eid):
    def num(k, lo, hi):
        try: v = float(f.get(k, ""))
        except ValueError: raise ValueError(k)
        if not lo <= v <= hi: raise ValueError(f"{k} ({lo}-{hi})")
        return v
    ids = {s["id"] for s in draft_layout()}; tg = [x for x in f.getlist("target") if x == "site" or x in ids]
    if f.get("type") not in FX_TYPES or f.get("shape") not in SHAPES or f.get("direction") not in DIRS: raise ValueError("type/shape/direction")
    if not re.fullmatch(r"#[0-9a-fA-F]{6}", f.get("color", "")): raise ValueError("color")
    return dict(id=eid, name=f.get("name", "Effect")[:40] or "Effect", type=f["type"], enabled=1 if f.get("enabled") else 0, target=",".join(tg) or "site", size=num("size", 1, 40), color=f["color"], opacity=num("opacity", .05, 1),
                speed=num("speed", .1, 5), count=int(num("count", 1, 300)), direction=f["direction"], shape=f["shape"], duration=num("duration", .5, 60), delay=num("delay", 0, 30), pro_only=1 if f.get("pro_only") else 0)

@bp.route("/effects", methods=["GET", "POST"])
@need
def effects():
    cfg = core.get_fx(core.S(live=False)); back = redirect(url_for("admin.effects"))
    if request.method == "POST":
        f = request.form; a = f["action"]
        if common_action(a, ["fx"]): return back
        try:
            if a == "global":
                cfg.update(entrance=f.get("entrance") if f.get("entrance") in ("fade-up", "fade", "zoom", "none") else "fade-up", smooth=1 if f.get("smooth") else 0, parallax=1 if f.get("parallax") else 0, btn_anim=1 if f.get("btn_anim") else 0, hover_anim=1 if f.get("hover_anim") else 0)
                feat_keys = ("free_effects", "pro_effects", "pro_themes", "pro_avatars", "pro_folders", "pro_upload_queue",
                             "pro_dashboard", "pro_analytics", "pro_activity", "pro_notifications", "pro_badge", "pro_glow",
                             "pro_widgets", "pro_retry", "pro_priority_dl", "ad_free", "priority_support", "early_access", "promotional_preview")
                cfg["features"] = {k: bool(f.get(k)) for k in feat_keys}
                def _lim(name, default, lo, hi):
                    try: v = int(f.get(name, default))
                    except (TypeError, ValueError): v = default
                    return max(lo, min(hi, v))
                cfg["limits"] = {
                    "free_upload_workers": _lim("free_upload_workers", 3, 1, 4),
                    "pro_upload_workers": _lim("pro_upload_workers", 4, 1, 8),
                    "free_download_workers": _lim("free_download_workers", 2, 1, 4),
                    "pro_download_workers": _lim("pro_download_workers", 4, 1, 8),
                    "retry_attempts": _lim("retry_attempts", 3, 0, 10),
                    "retry_base_ms": _lim("retry_base_ms", 1500, 200, 10000),
                }
                cfg["defaults"] = {"theme": f.get("default_theme") if f.get("default_theme") in ("midnight", "aurora", "obsidian", "neon") else "midnight", "accent": f.get("default_accent") if re.fullmatch(r"#[0-9a-fA-F]{6}", f.get("default_accent", "")) else "#2f6bff", "particles": bool(f.get("default_particles")), "folder_style": f.get("default_folder_style") if f.get("default_folder_style") in ("classic", "glass", "glow") else "classic"}
            elif a == "add":
                if len(cfg["effects"]) >= 12: raise ValueError("at most 12 effects")
                cfg["effects"].append(dict(id="fx" + secrets.token_hex(2), name="New effect", type="floating", enabled=0, target="site", size=3, color="#8fb4ff", opacity=.5, speed=1, count=40, direction="any", shape="circle", duration=4, delay=0, pro_only=0))
            elif a in ("save", "delete"):
                n = next((k for k, e in enumerate(cfg["effects"]) if e["id"] == f.get("id")), None)
                if n is None: raise ValueError("effect not found")
                if a == "delete": cfg["effects"].pop(n)
                else: cfg["effects"][n] = clean_fx(f, f["id"])
            else: abort(400)
        except ValueError as e:
            flash(f"Nothing was saved. Invalid value: {e}.", "error"); return back
        db().execute("UPDATE settings SET draft=? WHERE key='fx'", (json.dumps(cfg),)); flash("Effects saved to the draft. Publish to make them live."); log("fx." + a, f.get("id", "")); return back
    return render_template("adm/effects.html", cfg=cfg, types=FX_TYPES, shapes=SHAPES, dirs=DIRS, sections=draft_layout(), versions=versions())

# ---------- User Storage Control ----------
@bp.route("/storage-control")
@need
def storage_control():
    a = request.args; q = f"%{a.get('q', '')}%"; flt = a.get("flt", "")
    base = f"SELECT id,username,email,plan,custom_quota,{core.eq_sql()} eq,(SELECT COALESCE(SUM(size),0) FROM files WHERE user_id=users.id) used FROM users WHERE role='user' AND (username LIKE ? OR email LIKE ?)"
    cond = {"over": "used>eq", "custom": "custom_quota IS NOT NULL", "near": "used*100>=eq*80"}.get(flt, "1=1")
    total = one(f"SELECT COUNT(*) FROM ({base}) WHERE {cond}", (q, q)); pg, pages = page_of(total, 25)
    rows = db().execute(f"SELECT * FROM ({base}) WHERE {cond} ORDER BY used DESC LIMIT 25 OFFSET ?", (q, q, (pg - 1) * 25)).fetchall()
    return render_template("adm/storage_control.html", rows=rows, page=pg, pages=pages, total=total, flt=flt)

@bp.route("/storage-control/<int:uid>", methods=["GET", "POST"])
@need
def storage_user(uid):
    c = db(); u = c.execute("SELECT * FROM users WHERE id=? AND role='user'", (uid,)).fetchone() or abort(404)
    if request.method == "POST":
        f = request.form; ok, m = set_quota(uid, f.get("mode", "set"), f.get("gb", type=float), f.get("reason", "").strip(), f.get("confirm_unlimited")); flash(m, None if ok else "error")
        return redirect(url_for("admin.storage_user", uid=uid))
    used = core.used(uid); q = core.quota_of(u)
    return render_template("adm/storage_user.html", u=u, used=used, quota=q, unlimited=q >= core.UNLIMITED, over=used > q, plan_gb=(c.execute("SELECT storage_gb FROM plans WHERE code=?", (u["plan"],)).fetchone() or [20])[0],
        hist=c.execute("SELECT * FROM quota_history WHERE user_id=? ORDER BY id DESC LIMIT 30", (uid,)).fetchall(), series=[(h["day"], h["bytes"]) for h in c.execute("SELECT * FROM usage_history WHERE user_id=? ORDER BY day DESC LIMIT 30", (uid,)).fetchall()[::-1]],
        nf=one("SELECT COUNT(*) FROM files WHERE user_id=? AND deleted_at IS NULL", (uid,)), nd=one("SELECT COUNT(*) FROM folders WHERE user_id=?", (uid,)), reserved=uploads.reserved(uid),
        big=c.execute("SELECT * FROM files WHERE user_id=? ORDER BY size DESC LIMIT 10", (uid,)).fetchall())

# ---------- Upload manager ----------
@bp.route("/uploads", methods=["GET", "POST"])
@need
def uploads_mgr():
    if request.method == "POST":
        a = request.form["action"]
        if a == "cleanup": n = uploads.purge_expired(); log("uploads.cleanup", f"{n} expired"); flash(f"Cleaned up {n} expired upload(s).")
        elif a == "cancel":
            s = db().execute("SELECT * FROM upload_sessions WHERE id=? AND status='active'", (request.form.get("id", ""),)).fetchone()
            if s: uploads.drop_session(s, "cancelled"); log("uploads.cancel", s["name"], str(s["user_id"])); flash("Upload cancelled and its temporary data removed.")
            else: flash("Upload not found or no longer active.", "error")
        return redirect(url_for("admin.uploads_mgr"))
    rows = db().execute("SELECT s.*,u.username FROM upload_sessions s JOIN users u ON u.id=s.user_id ORDER BY (s.status='active') DESC, s.updated DESC LIMIT 100").fetchall()
    S = core.S(); tmp = 0
    for r in db().execute("SELECT s.id,u.uuid FROM upload_sessions s JOIN users u ON u.id=s.user_id WHERE s.status='active'"):
        p = os.path.join(core.STORAGE, "users", r["uuid"], "temporary", r["id"] + ".part"); tmp += os.path.getsize(p) if os.path.exists(p) else 0
    return render_template("adm/uploads.html", rows=rows, tmp=tmp, active=one("SELECT COUNT(*) FROM upload_sessions WHERE status='active'"), reserved=one("SELECT COALESCE(SUM(size),0) FROM upload_sessions WHERE status='active'"),
                           maxfile=float(S["max_file_gb"]), hrs=S["upload_retention_hours"], disk=core.disk())

# ---------- Email settings ----------
@bp.route("/email", methods=["GET", "POST"])
@need
def email():
    c = db()
    if request.method == "POST":
        f = request.form
        if f["action"] == "save":
            port = f.get("smtp_port", "").strip(); sec = f.get("smtp_security")
            if not port.isdigit() or not 0 < int(port) < 65536 or sec not in ("none", "starttls", "ssl"): flash("Nothing was saved. Invalid port or security mode.", "error")
            else:
                for k in ("smtp_host", "smtp_port", "smtp_security", "smtp_user", "email_from", "public_url"):
                    v = f.get(k, "").strip()[:200]; c.execute("UPDATE settings SET draft=?, live=? WHERE key=?", (v, v, k))
                if f.get("smtp_pass"): c.execute("UPDATE settings SET draft=?, live=? WHERE key='smtp_pass'", (f["smtp_pass"][:200],) * 2)
                log("email.save"); flash("Email settings saved.")
        elif f["action"] == "test":
            to = f.get("to", "").strip()
            if not re.fullmatch(r"[^@\s]+@[^@\s]+\.[^@\s]+", to): flash("Enter a valid recipient address.", "error")
            else:
                ok, e = core.send_mail(to, "NEXORA CENTER test email", "This is a test email from your NEXORA CENTER admin panel."); log("email.test", to, ok=1 if ok else 0)
                flash(f"Test email sent to {to}." if ok else f"Test email FAILED: {e}", None if ok else "error")
        return redirect(url_for("admin.email"))
    L = {r["key"]: r["live"] for r in c.execute("SELECT key,live FROM settings")}
    return render_template("adm/email.html", L=L, has_pass=bool(L.get("smtp_pass")))

# ---------- Admin accounts & roles ----------
@bp.route("/admins", methods=["GET", "POST"])
@need
def admins():
    c = db(); me = adm()
    if request.method == "POST":
        f = request.form; a = f["action"]
        if a == "create":
            if not re.fullmatch(r"[A-Za-z0-9_]{3,20}", f["username"]) or len(f["password"]) < 12 or f.get("role") not in ROLE_PERMS or "@" not in f["email"]: flash("Invalid details. Password needs 12+ characters.", "error")
            elif one("SELECT COUNT(*) FROM users WHERE username=? OR email=?", (f["username"], f["email"])): flash("Username or email already exists.", "error")
            else:
                c.execute("INSERT INTO users(uuid,username,email,full_name,pw,role,admin_role,quota,must_change,created) VALUES(?,?,?,?,?,'admin',?,0,1,?)", (core.uuid.uuid4().hex, f["username"], f["email"], f["username"], generate_password_hash(f["password"]), f["role"], now()))
                log("admin.create", f["username"], f["username"]); flash("Administrator created. They must change the password at first login.")
        else:
            t = c.execute("SELECT * FROM users WHERE id=? AND role='admin'", (f.get("id", type=int),)).fetchone()
            supers = one("SELECT COUNT(*) FROM users WHERE role='admin' AND admin_role='super' AND status='active'")
            if not t or t["id"] == me["id"]: flash("You cannot change your own account here.", "error")
            elif a == "role" and f.get("role") in ROLE_PERMS:
                if t["admin_role"] == "super" and f["role"] != "super" and supers < 2: flash("At least one active Super Admin must remain.", "error")
                else: c.execute("UPDATE users SET admin_role=? WHERE id=?", (f["role"], t["id"])); log("admin.role", t["username"], t["username"], reason=f["role"]); flash("Role updated.")
            elif a in ("disable", "enable"):
                if a == "disable" and t["admin_role"] == "super" and supers < 2: flash("At least one active Super Admin must remain.", "error")
                else:
                    c.execute("UPDATE users SET status=? WHERE id=?", ("suspended" if a == "disable" else "active", t["id"]))
                    if a == "disable": c.execute("UPDATE sessions SET revoked=1 WHERE user_id=?", (t["id"],))
                    log("admin." + a, t["username"], t["username"]); flash("Done.")
        return redirect(url_for("admin.admins"))
    return render_template("adm/admins.html", rows=c.execute("SELECT * FROM users WHERE role='admin' ORDER BY id").fetchall(), roles=list(ROLE_PERMS), me=me)


# ---------- Website Advertising & Promotion Manager ----------
AD_TYPES = ("banner", "image", "video", "text", "link", "download", "card", "announcement")
AD_PLACEMENTS = ("hero", "below_hero", "between_sections", "featured", "footer", "pricing", "features", "announcement_bar")
AD_STATUSES = ("draft", "published", "paused", "archived")
ADS_DIR = os.path.join(core.STORAGE, "ads")
os.makedirs(ADS_DIR, exist_ok=True)

def _safe_ad_url(url):
    url = (url or "").strip()[:500]
    if not url:
        return ""
    low = url.lower()
    if low.startswith(("javascript:", "data:", "vbscript:")):
        return ""
    if not (low.startswith("http://") or low.startswith("https://") or low.startswith("/")):
        return ""
    return url

def _save_ad_media(field, sub="img"):
    f = request.files.get(field)
    if not f or not f.filename:
        return None, None
    name = f.filename
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    allowed_img = {"jpg", "jpeg", "png", "webp", "gif"}
    allowed_vid = {"mp4", "webm"}
    allowed_file = {"pdf", "txt", "doc", "docx", "zip", "png", "jpg", "jpeg", "webp"}
    if sub == "img" and ext not in allowed_img:
        return None, "Image must be JPG, PNG, WebP or GIF."
    if sub == "vid" and ext not in allowed_vid:
        return None, "Video must be MP4 or WebM."
    if sub == "file" and ext not in allowed_file:
        return None, "File type not allowed for promotional downloads."
    stored = secrets.token_hex(12) + "." + ext
    path = os.path.join(ADS_DIR, stored)
    f.save(path)
    # basic size cap 50MB for ads media
    if os.path.getsize(path) > 50 * 1024 * 1024:
        os.remove(path)
        return None, "File too large (max 50 MB for ad media)."
    return stored, None

@bp.route("/ads", methods=["GET", "POST"])
@need
def ads_manager():
    c = db()
    if request.method == "POST":
        f = request.form
        action = f.get("action", "save")
        if action == "delete":
            aid = f.get("id", type=int)
            row = c.execute("SELECT * FROM ads WHERE id=?", (aid,)).fetchone()
            if row:
                for k in ("media_path", "poster_path", "file_path"):
                    if row[k]:
                        try: os.remove(os.path.join(ADS_DIR, row[k]))
                        except OSError: pass
                c.execute("DELETE FROM ad_events WHERE ad_id=?", (aid,))
                c.execute("DELETE FROM ads WHERE id=?", (aid,))
                log("ad.delete", f"id={aid}")
                flash("Advertisement deleted.")
            return redirect(url_for("admin.ads_manager"))
        if action == "status":
            aid = f.get("id", type=int)
            st = f.get("status")
            if st in AD_STATUSES and aid:
                c.execute("UPDATE ads SET status=?, updated=? WHERE id=?", (st, now(), aid))
                log("ad.status", f"id={aid} status={st}")
                flash(f"Status set to {st}.")
            return redirect(url_for("admin.ads_manager"))

        title = (f.get("title") or "").strip()[:200]
        if not title:
            flash("Title is required.", "error")
            return redirect(url_for("admin.ads_manager"))
        ad_type = f.get("ad_type") if f.get("ad_type") in AD_TYPES else "banner"
        placement = f.get("placement") if f.get("placement") in AD_PLACEMENTS else "below_hero"
        status = f.get("status") if f.get("status") in AD_STATUSES else "draft"
        body = (f.get("body") or "")[:2000]
        cta_text = (f.get("cta_text") or "")[:80]
        cta_url = _safe_ad_url(f.get("cta_url"))
        sort_order = f.get("sort_order", type=int) or 0
        start_at = (f.get("start_at") or "").strip()[:19] or None
        end_at = (f.get("end_at") or "").strip()[:19] or None
        desktop = 1 if f.get("desktop") else 0
        mobile = 1 if f.get("mobile") else 0
        aid = f.get("id", type=int)

        media_path = poster_path = file_path = file_name = None
        if ad_type in ("image", "banner", "card"):
            mp, err = _save_ad_media("media", "img")
            if err: flash(err, "error"); return redirect(url_for("admin.ads_manager"))
            media_path = mp
        if ad_type == "video":
            mp, err = _save_ad_media("media", "vid")
            if err: flash(err, "error"); return redirect(url_for("admin.ads_manager"))
            media_path = mp
            pp, err = _save_ad_media("poster", "img")
            if err: flash(err, "error"); return redirect(url_for("admin.ads_manager"))
            poster_path = pp
        if ad_type == "download":
            mp, err = _save_ad_media("file", "file")
            if err: flash(err, "error"); return redirect(url_for("admin.ads_manager"))
            file_path = mp
            file_name = (request.files.get("file").filename if request.files.get("file") else "")[:120]

        if aid:
            row = c.execute("SELECT * FROM ads WHERE id=?", (aid,)).fetchone()
            if not row:
                flash("Ad not found.", "error"); return redirect(url_for("admin.ads_manager"))
            sets = ["title=?", "ad_type=?", "placement=?", "status=?", "body=?", "cta_text=?", "cta_url=?",
                    "sort_order=?", "start_at=?", "end_at=?", "desktop=?", "mobile=?", "updated=?"]
            vals = [title, ad_type, placement, status, body, cta_text, cta_url, sort_order, start_at, end_at, desktop, mobile, now()]
            if media_path:
                sets.append("media_path=?"); vals.append(media_path)
            if poster_path:
                sets.append("poster_path=?"); vals.append(poster_path)
            if file_path:
                sets.append("file_path=?"); sets.append("file_name=?"); vals += [file_path, file_name]
            vals.append(aid)
            c.execute(f"UPDATE ads SET {', '.join(sets)} WHERE id=?", vals)
            log("ad.update", f"id={aid}")
            flash("Advertisement updated.")
        else:
            c.execute(
                "INSERT INTO ads(title,ad_type,placement,status,body,cta_text,cta_url,media_path,poster_path,file_path,file_name,sort_order,start_at,end_at,desktop,mobile,created,updated) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (title, ad_type, placement, status, body, cta_text, cta_url, media_path, poster_path, file_path, file_name,
                 sort_order, start_at, end_at, desktop, mobile, now(), now())
            )
            log("ad.create", title)
            flash("Advertisement created.")
        return redirect(url_for("admin.ads_manager"))

    rows = c.execute("SELECT * FROM ads ORDER BY sort_order, id DESC").fetchall()
    edit_id = request.args.get("edit", type=int)
    edit = c.execute("SELECT * FROM ads WHERE id=?", (edit_id,)).fetchone() if edit_id else None
    return render_template("adm/ads.html", ads=rows, edit=edit, types=AD_TYPES, placements=AD_PLACEMENTS, statuses=AD_STATUSES)

@bp.route("/ads/media/<path:name>")
@need
def ads_media_admin(name):
    name = os.path.basename(name)
    path = os.path.join(ADS_DIR, name)
    if not os.path.isfile(path):
        abort(404)
    from flask import send_file
    return send_file(path)

# ---------- Website Media Studio (homepage background videos) ----------
VIDEO_EXTS = {"mp4", "webm"}
VIDEO_MIMES = {"video/mp4", "video/webm"}
MAX_VIDEO_MB = 80

def _save_bg_video(field="video"):
    f = request.files.get(field)
    if not f or not f.filename:
        return None, None, "No video selected."
    name = secure_filename(f.filename)
    ext = name.rsplit(".", 1)[-1].lower() if "." in name else ""
    if ext not in VIDEO_EXTS:
        return None, None, "Only MP4 and WebM videos are allowed."
    data = f.read(MAX_VIDEO_MB * 1024 * 1024 + 1)
    if len(data) > MAX_VIDEO_MB * 1024 * 1024:
        return None, None, f"Video must be under {MAX_VIDEO_MB} MB."
    # Magic-byte check (ftyp for mp4, webm/EBML)
    if ext == "mp4" and b"ftyp" not in data[:64]:
        return None, None, "File does not look like a valid MP4."
    if ext == "webm" and data[:4] != b"\x1a\x45\xdf\xa3":
        return None, None, "File does not look like a valid WebM."
    stored = secrets.token_hex(12) + "." + ext
    path = os.path.join(core.MEDIA_DIR, "videos", stored)
    open(path, "wb").write(data)
    mime = "video/mp4" if ext == "mp4" else "video/webm"
    return stored, mime, None

def _save_poster(field="poster"):
    f = request.files.get(field)
    if not f or not f.filename:
        return None, None
    name, err = core.save_image(f, os.path.join(core.MEDIA_DIR, "posters"))
    return name, err

@bp.route("/media-studio", methods=["GET", "POST"])
@need
def media_studio():
    """Homepage Background Video Manager — upload, preview, activate, publish settings."""
    c = db()
    if request.method == "POST":
        act = request.form.get("action", "")
        if act == "upload":
            stored, mime, err = _save_bg_video()
            if err:
                flash(err, "error"); return redirect(url_for("admin.media_studio"))
            poster, perr = _save_poster()
            title = (request.form.get("title") or "Background video")[:80]
            desc = (request.form.get("description") or "")[:300]
            desktop = 1 if request.form.get("desktop") else 0
            mobile = 1 if request.form.get("mobile") else 0
            c.execute(
                "INSERT INTO site_media(kind,title,description,media_path,poster_path,mime,size,status,desktop,mobile,created,updated) "
                "VALUES('bg_video',?,?,?,?,?,?, 'draft',?,?,?,?)",
                (title, desc, stored, poster, mime, os.path.getsize(os.path.join(core.MEDIA_DIR, "videos", stored)),
                 desktop, mobile, now(), now())
            )
            log("media.upload", title)
            flash("Video uploaded as draft. Activate and save display settings, then publish site settings.")
        elif act == "activate":
            mid = request.form.get("id", type=int)
            row = c.execute("SELECT * FROM site_media WHERE id=? AND kind='bg_video'", (mid,)).fetchone()
            if not row:
                flash("Video not found.", "error"); return redirect(url_for("admin.media_studio"))
            c.execute("UPDATE site_media SET is_active=0 WHERE kind='bg_video'")
            c.execute("UPDATE site_media SET is_active=1, status='published', updated=? WHERE id=?", (now(), mid))
            log("media.activate", str(mid))
            flash("Background video activated.")
        elif act == "disable":
            c.execute("UPDATE site_media SET is_active=0 WHERE kind='bg_video'")
            db().execute("UPDATE settings SET draft=? WHERE key=?", ("0", "bg_video_enabled"))
            log("media.disable")
            flash("Background video disabled (draft). Publish site settings to apply publicly.")
        elif act == "delete":
            mid = request.form.get("id", type=int)
            row = c.execute("SELECT * FROM site_media WHERE id=?", (mid,)).fetchone()
            if row:
                for sub, col in (("videos", "media_path"), ("posters", "poster_path")):
                    if row[col]:
                        try: os.remove(os.path.join(core.MEDIA_DIR, sub, row[col]))
                        except FileNotFoundError: pass
                c.execute("DELETE FROM site_media WHERE id=?", (mid,))
                log("media.delete", str(mid))
                flash("Video removed.")
        elif act == "settings":
            # Display settings stored in settings draft
            pairs = {
                "bg_video_enabled": "1" if request.form.get("bg_video_enabled") else "0",
                "bg_video_opacity": request.form.get("bg_video_opacity", "0.35")[:6],
                "bg_video_overlay": request.form.get("bg_video_overlay", "#050a1c")[:20],
                "bg_video_overlay_opacity": request.form.get("bg_video_overlay_opacity", "0.55")[:6],
                "bg_video_blur": request.form.get("bg_video_blur", "0")[:4],
                "bg_video_mobile": "1" if request.form.get("bg_video_mobile") else "0",
                "bg_video_loop": "1" if request.form.get("bg_video_loop") else "0",
                "bg_video_muted": "1",  # always muted for autoplay policy
            }
            for k, v in pairs.items():
                db().execute("INSERT OR IGNORE INTO settings(key,draft,live) VALUES(?,?,?)", (k, v, v))
                db().execute("UPDATE settings SET draft=? WHERE key=?", (v, k))
            log("media.settings")
            flash("Display settings saved to draft. Publish from Website Builder / Settings to go live.")
        return redirect(url_for("admin.media_studio"))

    rows = c.execute("SELECT * FROM site_media WHERE kind='bg_video' ORDER BY is_active DESC, id DESC").fetchall()
    D = core.S(live=False)
    return render_template("adm/media_studio.html", videos=rows, D=D)

@bp.route("/media/video/<path:name>")
@need
def media_video_admin(name):
    name = os.path.basename(name)
    path = os.path.join(core.MEDIA_DIR, "videos", name)
    if not os.path.isfile(path):
        abort(404)
    from flask import send_file
    return send_file(path)

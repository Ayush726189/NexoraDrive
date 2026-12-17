"""Super Admin Control Center: separate login, session keys (aid), layout and routes under /admin."""
import os, io, csv, json, shutil, secrets, sqlite3, tarfile, hashlib, re, uuid
from datetime import datetime, timedelta
from functools import wraps
from flask import Blueprint, request, session, redirect, url_for, render_template, flash, abort, g, send_file, Response
from werkzeug.security import generate_password_hash, check_password_hash
import app as core

bp = Blueprint("admin", __name__, url_prefix="/admin")
db, now, fmt, GB, FMT = core.db, core.now, core.fmt, core.GB, core.FMT
BACKUPS = os.environ.get("NEXORA_BACKUPS", os.path.join(core.BASE, "backups"))
FONTS = ("system", "serif", "mono")
IMG_KEYS = ["logo", "logo_mobile", "logo_footer", "favicon", "hero_image", "hero_bg", "pwa_icon"]
GROUPS = {"branding": ["site_name", "primary", "secondary", "bg", "logo_size"] + IMG_KEYS[:4],
          "homepage": ["hero_title", "hero_sub", "hero_intro", "cta_free", "cta_free_url", "cta_pro", "cta_pro_url", "cta_color", "hero_image", "hero_bg", "title_features", "title_how", "steps", "title_pricing", "title_security", "security", "title_faq", "faq", "about", "contact"],
          "navbar": ["nav_home", "nav_features", "nav_pricing", "nav_about", "nav_contact", "header_bg", "logo_size"],
          "features": ["features"], "footer": ["footer_desc", "social", "footer_links", "footer"],
          "design": ["theme", "font", "font_size", "radius", "btn_radius", "spacing", "anim"], "seo": ["seo_title", "seo_desc", "seo_keywords"],
          "pwa": ["pwa_enabled", "pwa_name", "pwa_short", "pwa_theme", "pwa_bg", "pwa_display", "pwa_icon", "install_title", "install_text", "mobile_nav"]}
GROUPS["website-editor"] = list(dict.fromkeys(k for v in list(GROUPS.values()) for k in v))
ENDPOINT = {"homepage": "homepage-editor"}
PUBLISH_KEYS = set(GROUPS["website-editor"]) | {"layout", "fx"}

def adm():
    if "a" not in g:
        g.a = None
        if session.get("aid"):
            g.a = db().execute("SELECT * FROM users WHERE id=? AND role='admin' AND status='active'", (session["aid"],)).fetchone()
    return g.a

ROLE_PERMS = {"super": None, "editor": {"site"}, "support": {"users"}}     # None = everything
def perm_of(ep):
    n = (ep or "").split(".")[-1]
    if n in ("dashboard", "password", "logout", "login"): return None
    if n.startswith("ed_") or n in ("builder", "effects"): return "site"
    if n in ("search", "users", "user_detail", "user_act", "user_create", "files", "file_delete", "file_download", "folders", "notifications", "storage_control", "storage_user", "uploads_mgr"): return "users"
    return "system"

def need(f):
    @wraps(f)
    def w(*a, **k):
        u = adm()
        if not u: return redirect(url_for("admin.login"))
        allowed = ROLE_PERMS.get(u["admin_role"] or "super", set()); p = perm_of(request.endpoint)
        if p and allowed is not None and p not in allowed: abort(403)
        if u["must_change"] and request.endpoint != "admin.password":
            flash("Change the default password first."); return redirect(url_for("admin.password"))
        return f(*a, **k)
    return w

def log(action, detail="", target="", ok=1, reason=""):
    core.audit(action, detail, target, ok, reason, actor=adm()["username"] if adm() else "-")

def reason_or_400():
    r = request.form.get("reason", "").strip()
    if len(r) < 3: flash("A reason is required for this action.", "error"); return None
    return r

def one(q, a=()): return db().execute(q, a).fetchone()[0]
def page_of(total, per): 
    p = max(1, request.args.get("page", 1, type=int)); return p, max(1, -(-total // per))

def series(q, days, cumulative_base=None):
    start = (datetime.utcnow() - timedelta(days=days - 1)).strftime("%Y-%m-%d")
    rows = dict(db().execute(q, (start,)).fetchall()); out = []; acc = cumulative_base or 0
    for i in range(days):
        d = (datetime.utcnow() - timedelta(days=days - 1 - i)).strftime("%Y-%m-%d")
        v = rows.get(d) or 0; acc += v if cumulative_base is not None else 0
        out.append((d, acc if cumulative_base is not None else v))
    return out

def admin_can(endpoint):
    who = adm()
    if not who: return False
    allowed = ROLE_PERMS.get(who["admin_role"] or "super", set())
    perm = perm_of(endpoint)
    return allowed is None or not perm or perm in allowed

@bp.app_context_processor
def _c(): return dict(admin_can=admin_can, GBX=core.UNLIMITED, pending_pay=(one("SELECT COUNT(*) FROM payments WHERE status='pending'") if request.blueprint == "admin" and admin_can("payments") else 0), adm=adm() if request.blueprint == "admin" else None, pg_url=lambda n: url_for(request.endpoint, **{**request.args.to_dict(), "page": n}))

# ---------- auth ----------
@bp.route("/login", methods=["GET", "POST"])
def login():
    if request.method == "POST":
        ident = request.form["ident"].strip(); cut = (datetime.utcnow() - timedelta(minutes=5)).strftime(FMT)
        if one("SELECT COUNT(*) FROM security_events WHERE kind='admin_login_failed' AND ip=? AND ts>?", (request.remote_addr, cut)) >= 5:
            core.sec("admin_rate_limited", ident); flash("Too many failed attempts. Wait 5 minutes.", "error"); return render_template("adm/login.html")
        u = db().execute("SELECT * FROM users WHERE (username=? OR email=?) AND role='admin'", (ident, ident)).fetchone()
        if u and u["status"] == "active" and check_password_hash(u["pw"], request.form["password"]):
            session.clear(); session.update(aid=u["id"], csrf=secrets.token_hex(16)); core.new_session(u["id"], 1)
            db().execute("UPDATE users SET last_login=? WHERE id=?", (now(), u["id"])); core.sec("admin_login", u["username"])
            return redirect(url_for("admin.dashboard"))
        core.sec("admin_login_failed", ident); flash("Invalid credentials.", "error")
    return render_template("adm/login.html")

@bp.route("/logout", methods=["POST"])
def logout():
    if session.get("sid"): db().execute("UPDATE sessions SET revoked=1 WHERE sid=?", (session["sid"],))
    session.clear(); return redirect(url_for("admin.login"))

@bp.route("/password", methods=["GET", "POST"])
@need
def password():
    u = adm()
    if request.method == "POST":
        n = request.form["new"]
        if not check_password_hash(u["pw"], request.form["old"]): flash("Current password is wrong.", "error")
        elif len(n) < 10 or not re.search(r"\d", n) or not re.search(r"[A-Za-z]", n) or n == request.form["old"]: flash("New password: 10+ chars, letters and digits, different from the old one.")
        else:
            db().execute("UPDATE users SET pw=?, must_change=0 WHERE id=?", (generate_password_hash(n), u["id"]))
            db().execute("UPDATE sessions SET revoked=1 WHERE user_id=? AND sid!=?", (u["id"], session["sid"])); log("admin.password_change"); flash("Password changed."); return redirect(url_for("admin.dashboard"))
    return render_template("adm/password.html")

# ---------- dashboard / search ----------
@bp.route("/")
@bp.route("/dashboard")
@need
def dashboard():
    if not admin_can("system"):
        return render_template("adm/dashboard.html")
    days = request.args.get("days", 30, type=int); days = days if days in (7, 30, 90) else 30
    t, us, fr = core.disk(); day = (datetime.utcnow() - timedelta(days=1)).strftime(FMT)
    st = dict(users=one("SELECT COUNT(*) FROM users WHERE role='user'"), active=one("SELECT COUNT(*) FROM users WHERE role='user' AND status='active'"),
        susp=one("SELECT COUNT(*) FROM users WHERE role='user' AND status!='active'"), new=one("SELECT COUNT(*) FROM users WHERE role='user' AND created>=?", (day,)),
        free=one("SELECT COUNT(*) FROM users WHERE role='user' AND plan='FREE'"), pro=one("SELECT COUNT(*) FROM users WHERE plan='PRO'"),
        files=one("SELECT COUNT(*) FROM files"), bytes=one("SELECT COALESCE(SUM(size),0) FROM files"), disk=(t, us, fr),
        paid=one("SELECT COUNT(*) FROM payments WHERE status IN ('success','approved')"), pend=one("SELECT COUNT(*) FROM payments WHERE status='pending'"),
        rev=one("SELECT COALESCE(SUM(CAST(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(amount,'₹',''),'$',''),'€',''),'£',''),',',''),' ','') AS REAL)),0) FROM payments WHERE status IN ('success','approved')"),
        fails=one("SELECT COUNT(*) FROM security_events WHERE kind IN ('login_failed','admin_login_failed') AND ts>=?", (day,)))
    c = db(); start = (datetime.utcnow() - timedelta(days=days-1)).strftime("%Y-%m-%d")
    st["transfers"] = one("SELECT COUNT(*) FROM upload_sessions WHERE status='active'")
    st["backup"] = c.execute("SELECT created,kind FROM backups WHERE status='verified' ORDER BY id DESC LIMIT 1").fetchone()
    charts = {"User growth": series("SELECT substr(created,1,10),COUNT(*) FROM users WHERE role='user' AND created>=? GROUP BY 1", days),
      "Storage growth (bytes)": series("SELECT substr(created,1,10),SUM(size) FROM files WHERE created>=? GROUP BY 1", days, one("SELECT COALESCE(SUM(size),0) FROM files WHERE created<?", (start,))),
      "Uploads": series("SELECT substr(ts,1,10),COUNT(*) FROM events WHERE kind='upload' AND ts>=? GROUP BY 1", days),
      "Downloads": series("SELECT substr(ts,1,10),COUNT(*) FROM events WHERE kind='download' AND ts>=? GROUP BY 1", days),
      "Revenue": series("SELECT substr(created,1,10),SUM(CAST(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(REPLACE(amount,'₹',''),'$',''),'€',''),'£',''),',',''),' ','') AS REAL)) FROM payments WHERE status IN ('success','approved') AND created>=? GROUP BY 1", days)}
    return render_template("adm/dashboard.html", st=st, days=days, charts=charts,
        uploads=c.execute("SELECT f.name,f.size,f.created,u.username FROM files f JOIN users u ON u.id=f.user_id ORDER BY f.id DESC LIMIT 6").fetchall(),
        regs=c.execute("SELECT username,plan,created FROM users WHERE role='user' ORDER BY id DESC LIMIT 6").fetchall(),
        alerts=c.execute("SELECT * FROM security_events WHERE kind NOT IN ('login','admin_login') ORDER BY id DESC LIMIT 6").fetchall())

@bp.route("/search")
@need
def search():
    q = f"%{request.args.get('q','')}%"
    return render_template("adm/search.html", q=request.args.get("q", ""), users=db().execute("SELECT * FROM users WHERE username LIKE ? OR email LIKE ? LIMIT 20", (q, q)).fetchall(),
        files=db().execute("SELECT f.*,u.username FROM files f JOIN users u ON u.id=f.user_id WHERE f.name LIKE ? LIMIT 20", (q,)).fetchall())

# ---------- users ----------
@bp.route("/users")
@need
def users():
    """People / Customer Management — searchable, filterable, paginated list of every registered person."""
    a = request.args; w, p = ["role='user'"], []
    q = (a.get("q") or "").strip()
    if q:
        w.append("(username LIKE ? OR email LIKE ? OR full_name LIKE ? OR customer_id LIKE ?)")
        p += [f"%{q}%"] * 4
    if a.get("plan") in ("FREE", "PRO"):
        w.append("plan=?"); p.append(a["plan"])
    if a.get("status") in ("active", "suspended", "locked"):
        w.append("status=?"); p.append(a["status"])
    if a.get("min_gb", type=float):
        w.append("(SELECT COALESCE(SUM(size),0) FROM files WHERE user_id=users.id)>=?")
        p.append(int(a.get("min_gb", type=float) * GB))
    order = {
        "newest": "id DESC",
        "name": "COALESCE(full_name, username)",
        "usage": "used DESC",
        "login": "COALESCE(last_active, last_login) DESC",
        "customer": "customer_id"
    }.get(a.get("sort"), "id DESC")
    cond = " AND ".join(w)
    total = one(f"SELECT COUNT(*) FROM users WHERE {cond}", p)
    pg, pages = page_of(total, 25)
    rows = db().execute(
        f"""SELECT *,{core.eq_sql()} eq,
            (SELECT COALESCE(SUM(size),0) FROM files WHERE user_id=users.id AND deleted_at IS NULL) used,
            (SELECT COUNT(*) FROM files WHERE user_id=users.id AND deleted_at IS NULL) file_count,
            (SELECT COUNT(*) FROM folders WHERE user_id=users.id) folder_count
         FROM users WHERE {cond} ORDER BY {order} LIMIT 25 OFFSET ?""",
        p + [(pg - 1) * 25]
    ).fetchall()
    return render_template("adm/users.html", rows=rows, page=pg, pages=pages, total=total)

@bp.route("/users/create", methods=["POST"])
@need
def user_create():
    f = request.form; pl = db().execute("SELECT * FROM plans WHERE code=?", (f.get("plan", "FREE"),)).fetchone() or abort(400)
    if not re.fullmatch(r"[A-Za-z0-9_]{3,20}", f["username"]) or len(f["password"]) < 8 or "@" not in f["email"]: flash("Invalid username, email or password (8+ chars).", "error"); return redirect(url_for("admin.users"))
    if one("SELECT COUNT(*) FROM users WHERE username=? OR email=?", (f["username"], f["email"])): flash("Username or email already exists.", "error"); return redirect(url_for("admin.users"))
    uid = str(uuid.uuid4())
    cid = "NEX-" + secrets.token_hex(4).upper()
    while one("SELECT COUNT(*) FROM users WHERE customer_id=?", (cid,)):
        cid = "NEX-" + secrets.token_hex(4).upper()
    db().execute(
        "INSERT INTO users(uuid,username,email,full_name,pw,quota,plan,must_change,created,customer_id,phone,last_active) VALUES(?,?,?,?,?,?,?,1,?,?,?,?)",
        (uid, f["username"], f["email"], f.get("full_name", "")[:80], generate_password_hash(f["password"]),
         pl["storage_gb"] * GB, pl["code"], now(), cid, (f.get("phone") or "").strip()[:24] or None, now())
    )
    os.makedirs(os.path.join(core.STORAGE, "users", uid, "files"), exist_ok=True)
    log("user.create", f["username"], f["username"])
    if pl["code"] == "PRO":
        db().execute("INSERT INTO grants(user_id,plan,reason,admin,ts) VALUES((SELECT id FROM users WHERE uuid=?),'PRO','Created by admin',?,?)",
                     (uid, adm()["username"], now()))
    flash(f"User created (Customer ID: {cid}). Must change password on first login.")
    return redirect(url_for("admin.users"))

@bp.route("/users/<int:uid>")
@need
def user_detail(uid):
    """Individual customer profile — all data for one person, never mixed with others."""
    c = db()
    u = c.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone() or abort(404)
    return render_template(
        "adm/user.html",
        u=u,
        quota=core.quota_of(u),
        used=core.used(uid),
        nf=one("SELECT COUNT(*) FROM files WHERE user_id=? AND deleted_at IS NULL", (uid,)),
        nd=one("SELECT COUNT(*) FROM folders WHERE user_id=?", (uid,)),
        pays=c.execute("SELECT * FROM payments WHERE user_id=? ORDER BY id DESC", (uid,)).fetchall(),
        grants=c.execute("SELECT * FROM grants WHERE user_id=? ORDER BY id DESC", (uid,)).fetchall(),
        acts=c.execute("SELECT * FROM audit WHERE target=? ORDER BY id DESC LIMIT 40", (u["username"],)).fetchall(),
        sess=c.execute("SELECT * FROM sessions WHERE user_id=? AND revoked=0 ORDER BY last_seen DESC", (uid,)).fetchall(),
        files=c.execute("SELECT * FROM files WHERE user_id=? AND deleted_at IS NULL ORDER BY id DESC LIMIT 30", (uid,)).fetchall(),
        folders=c.execute("SELECT * FROM folders WHERE user_id=? ORDER BY id DESC LIMIT 30", (uid,)).fetchall(),
        plans=c.execute("SELECT * FROM plans WHERE COALESCE(status,'published')!='archived' ORDER BY COALESCE(sort_order,0), name").fetchall(),
    )

def set_quota(uid, mode, gb, note, confirm_unlimited=None):
    """Individual quota override. Priority everywhere: custom -> plan -> default FREE. Never deletes files."""
    c = db(); t = c.execute("SELECT * FROM users WHERE id=? AND role='user'", (uid,)).fetchone()
    if not t: return False, "User not found."
    old = core.quota_of(t); src = "plan default" if t["custom_quota"] is None else "custom"
    if mode == "default": new_cq = None
    elif mode == "unlimited":
        if not confirm_unlimited or len(note) < 3: return False, "Unlimited storage needs the confirmation box ticked and a reason."
        new_cq = -1
    elif mode == "set":
        if gb is None or gb <= 0 or gb > 10_000_000: return False, "Enter a storage size in GB greater than 0."
        new_cq = int(gb * GB)
        if new_cq < old and len(note) < 3: return False, "A reason is required when reducing storage."
    else: return False, "Invalid quota mode."
    c.execute("BEGIN IMMEDIATE")
    try:
        c.execute("UPDATE users SET custom_quota=?, quota_note=? WHERE id=?", (new_cq, note[:300] or None, uid))
        shown = lambda v: "unlimited" if v is not None and v < 0 else fmt(v)
        c.execute("INSERT INTO quota_history(user_id,admin,old,new,note,ts) VALUES(?,?,?,?,?,?)", (uid, adm()["username"], f"{shown(old)} ({src})", "plan default" if new_cq is None else shown(new_cq), note[:300], now()))
        c.execute("COMMIT")
    except Exception as e:
        c.execute("ROLLBACK"); return False, f"Quota change failed: {e}"
    core.snap_usage(uid); log("user.quota", f"{shown(old)} -> {'plan default' if new_cq is None else shown(new_cq)}", t["username"], reason=note)
    eff = core.quota_of(c.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone())
    return True, "Quota updated." + (" The user is now over quota: files are kept, new uploads are blocked until usage drops or the quota is raised." if core.used(uid) > eff else "")

@bp.route("/users/<int:uid>/<act>", methods=["POST"])
@need
def user_act(uid, act):
    c = db(); t = c.execute("SELECT * FROM users WHERE id=?", (uid,)).fetchone() or abort(404); back = redirect(request.referrer or url_for("admin.users"))
    if t["role"] == "admin": flash("Administrator accounts cannot be changed here.", "error"); return back
    n = t["username"]
    if act in ("suspend", "activate", "lock", "unlock"):
        c.execute("UPDATE users SET status=? WHERE id=?", ({"suspend": "suspended", "lock": "locked"}.get(act, "active"), uid))
        if act in ("suspend", "lock"): c.execute("UPDATE sessions SET revoked=1 WHERE user_id=?", (uid,))
        log("user." + act, target=n)
    elif act == "quota":
        ok_, m = set_quota(uid, request.form.get("mode", "set"), request.form.get("gb", type=float), request.form.get("reason", "").strip(), request.form.get("confirm_unlimited"))
        flash(m, None if ok_ else "error"); return back
    elif act == "plan":
        p = request.form["plan"]; pl = c.execute("SELECT * FROM plans WHERE code=?", (p,)).fetchone() or abort(400); r = reason_or_400()
        if not r: return back
        c.execute("UPDATE users SET plan=?, quota=? WHERE id=?", (p, pl["storage_gb"] * GB, uid)); log("user.plan", p, n, reason=r)
        if p == "PRO": c.execute("INSERT INTO grants(user_id,plan,reason,admin,ts) VALUES(?,?,?,?,?)", (uid, "PRO", r, adm()["username"], now()))
        if t["custom_quota"] is not None: flash("Plan changed, but this user has a custom quota override which takes priority. Use Storage control → Restore plan default to apply the plan quota."); return back
    elif act == "reset":
        tmp = secrets.token_urlsafe(9) + "1a"; c.execute("UPDATE users SET pw=?, must_change=1 WHERE id=?", (generate_password_hash(tmp), uid)); c.execute("UPDATE sessions SET revoked=1 WHERE user_id=?", (uid,))
        core.sec("password_reset", n, "by admin " + adm()["username"]); log("user.reset_password", target=n); flash(f"Temporary password for {n}: {tmp}")
    elif act == "revoke":
        c.execute("UPDATE sessions SET revoked=1 WHERE user_id=?", (uid,))
        log("user.revoke_sessions", target=n)
    elif act == "profile":
        # Edit permitted profile fields only (never password or role here)
        full_name = (request.form.get("full_name") or "").strip()[:80]
        email = (request.form.get("email") or "").strip().lower()
        phone = (request.form.get("phone") or "").strip()[:24] or None
        if not email or "@" not in email:
            flash("Valid email is required.", "error"); return back
        if one("SELECT COUNT(*) FROM users WHERE email=? AND id!=?", (email, uid)):
            flash("That email is already used by another account.", "error"); return back
        c.execute("UPDATE users SET full_name=?, email=?, phone=? WHERE id=?", (full_name, email, phone, uid))
        log("user.profile_edit", target=n, reason=f"name={full_name} email={email}")
        flash("Profile details updated.")
        return back
    elif act == "notes":
        notes = (request.form.get("admin_notes") or "").strip()[:4000]
        c.execute("UPDATE users SET admin_notes=? WHERE id=?", (notes, uid))
        log("user.notes", target=n, reason="admin notes updated")
        flash("Admin notes saved.")
        return back
    elif act == "delete":
        r = reason_or_400()
        if not r: return back
        shutil.rmtree(os.path.join(core.STORAGE, "users", t["uuid"]), ignore_errors=True)
        for q in ("DELETE FROM sessions WHERE user_id=?", "DELETE FROM notifications WHERE user_id=?", "DELETE FROM users WHERE id=?"):
            c.execute(q, (uid,))   # payments/grants/audit kept as history
        log("user.delete", target=n, reason=r)
        return redirect(url_for("admin.users"))
    else:
        abort(404)
    flash("Done."); return back

# ---------- files ----------
@bp.route("/files")
@need
def files():
    a = request.args; w, p = ["1=1"], []
    if a.get("q"): w.append("(f.name LIKE ? OR u.username LIKE ?)"); p += [f"%{a['q']}%"] * 2
    if a.get("ext"): w.append("f.ext=?"); p.append(a["ext"].lower())
    if a.get("min_mb", type=float): w.append("f.size>=?"); p.append(int(a.get("min_mb", type=float) * 1048576))
    if a.get("max_mb", type=float): w.append("f.size<=?"); p.append(int(a.get("max_mb", type=float) * 1048576))
    if a.get("status") == "trash": w.append("f.deleted_at IS NOT NULL")
    elif a.get("status") == "active": w.append("f.deleted_at IS NULL")
    cond = " AND ".join(w); total = one(f"SELECT COUNT(*) FROM files f JOIN users u ON u.id=f.user_id WHERE {cond}", p); pg, pages = page_of(total, 50)
    rows = db().execute(f"SELECT f.*,u.username,u.uuid uu FROM files f JOIN users u ON u.id=f.user_id WHERE {cond} ORDER BY {'f.size DESC' if a.get('sort')=='size' else 'f.id DESC'} LIMIT 50 OFFSET ?", p + [(pg - 1) * 50]).fetchall()
    return render_template("adm/files.html", rows=rows, page=pg, pages=pages, total=total)

def _file(fid): return db().execute("SELECT f.*,u.username,u.uuid uu FROM files f JOIN users u ON u.id=f.user_id WHERE f.id=?", (fid,)).fetchone() or abort(404)

@bp.route("/files/<int:fid>/delete", methods=["POST"])
@need
def file_delete(fid):
    r = _file(fid); why = reason_or_400()
    if why: core.kill_file(r, r["uu"]); log("file.delete", r["name"], r["username"], reason=why); flash("File deleted.")
    return redirect(request.referrer or url_for("admin.files"))

@bp.route("/files/<int:fid>/download")
@need
def file_download(fid):
    r = _file(fid); p = core.fpath(r["uu"], r["stored"])
    if not os.path.isfile(p): abort(404)
    log("file.download", r["name"], r["username"]); return send_file(p, as_attachment=True, download_name=r["name"])

@bp.route("/folders")
@need
def folders():
    return render_template("adm/folders.html", rows=db().execute("SELECT d.*,u.username,(SELECT COUNT(*) FROM files WHERE folder_id=d.id) n FROM folders d JOIN users u ON u.id=d.user_id ORDER BY d.id DESC LIMIT 200").fetchall())

# ---------- storage ----------
def scan():
    """Read-only reconciliation: never deletes or modifies anything."""
    orphans, missing, mism = [], [], []; db_files = {(r["uu"], r["stored"]): r for r in db().execute("SELECT f.stored,f.size,u.uuid uu FROM files f JOIN users u ON u.id=f.user_id")}; seen = set(); tmp = 0
    root = os.path.join(core.STORAGE, "users")
    for uu in os.listdir(root):
        for sub in ("files", "temporary"):
            d = os.path.join(root, uu, sub)
            for fn in (os.listdir(d) if os.path.isdir(d) else []):
                sz = os.path.getsize(os.path.join(d, fn))
                if sub == "temporary": tmp += sz; continue
                r = db_files.get((uu, fn)); seen.add((uu, fn))
                if not r: orphans.append((uu, fn, sz))
                elif r["size"] != sz: mism.append((uu, fn, r["size"], sz))
    missing = [k for k in db_files if k not in seen]
    return orphans, missing, mism, tmp

@bp.route("/storage", methods=["GET", "POST"])
@need
def storage():
    if request.method == "POST": 
        o, m, x, _ = scan(); log("storage.reconcile", f"orphans={len(o)} missing={len(m)} size_mismatch={len(x)}"); flash("Reconciliation finished (report only; nothing was deleted).")
    t, us, fr = core.disk(); alloc = one(f"SELECT COALESCE(SUM(e),0) FROM (SELECT {core.eq_sql()} e FROM users WHERE role='user') WHERE e<{core.UNLIMITED}"); o, m, x, tmp = scan()
    bdir = sum(os.path.getsize(os.path.join(BACKUPS, f)) for f in os.listdir(BACKUPS)) if os.path.isdir(BACKUPS) else 0
    return render_template("adm/storage.html", t=t, us=us, fr=fr, alloc=alloc, cons=one("SELECT COALESCE(SUM(size),0) FROM files"), trash=one("SELECT COALESCE(SUM(size),0) FROM files WHERE deleted_at IS NOT NULL"),
        tmp=tmp, bdir=bdir, over=alloc > t, orphans=o, missing=m, mism=x,
        fa=one(f"SELECT COALESCE(SUM(e),0) FROM (SELECT {core.eq_sql()} e FROM users WHERE plan='FREE' AND role='user') WHERE e<{core.UNLIMITED}"), pa=one(f"SELECT COALESCE(SUM(e),0) FROM (SELECT {core.eq_sql()} e FROM users WHERE plan='PRO') WHERE e<{core.UNLIMITED}"),
        big_users=db().execute("SELECT username,(SELECT SUM(size) FROM files WHERE user_id=users.id) s FROM users ORDER BY s DESC LIMIT 5").fetchall(),
        big_files=db().execute("SELECT f.name,f.size,u.username FROM files f JOIN users u ON u.id=f.user_id ORDER BY f.size DESC LIMIT 5").fetchall())

# ---------- plans (dynamic plan builder) ----------
def _plan_code(name, explicit=""):
    raw = (explicit or name or "").strip().upper()
    code = re.sub(r"[^A-Z0-9_]", "", raw.replace(" ", "_"))[:20]
    return code

@bp.route("/plans", methods=["GET", "POST"])
@need
def plans():
    c = db()
    if request.method == "POST":
        act = request.form.get("action", "save")
        f = request.form
        if act == "create":
            code = _plan_code(f.get("name", ""), f.get("code", ""))
            if not code or len(code) < 2:
                flash("Plan code must be at least 2 characters (A-Z, 0-9, _).", "error"); return redirect(url_for("admin.plans"))
            if c.execute("SELECT 1 FROM plans WHERE code=?", (code,)).fetchone():
                flash("A plan with that code already exists.", "error"); return redirect(url_for("admin.plans"))
            gb = f.get("storage_gb", type=int) or 0
            if gb < 1 or gb > 100000:
                flash("Storage must be between 1 and 100000 GB.", "error"); return redirect(url_for("admin.plans"))
            period = (f.get("billing_period") or "custom").lower()
            if period not in ("lifetime","monthly","quarterly","half_yearly","yearly","custom"): period = "custom"
            try: dur = int(f.get("duration_days") or 0)
            except (TypeError, ValueError): dur = 0
            if period == "lifetime": dur = 0
            elif period == "monthly" and dur <= 0: dur = 30
            elif period == "quarterly" and dur <= 0: dur = 90
            elif period == "half_yearly" and dur <= 0: dur = 182
            elif period == "yearly" and dur <= 0: dur = 365
            cur_code = (f.get("currency_code") or "INR").upper()[:8]
            billing_label = f.get("billing") or {"lifetime":"Lifetime","monthly":"Monthly","quarterly":"Quarterly","half_yearly":"Half-yearly","yearly":"Yearly"}.get(period, period.title())
            c.execute("""INSERT INTO plans(code,name,price,storage_gb,billing,description,features,button,available,slug,badge,color,icon,sort_order,featured,status,max_file_mb,upload_workers,download_workers,feature_flags,trial_days,original_price,updated,billing_period,duration_days,currency_code)
                         VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?,?)""",
                      (code, f.get("name","")[:60], f.get("price","0")[:20], gb, billing_label[:40], f.get("description","")[:300],
                       f.get("features","")[:2000], f.get("button","Get started")[:40], 1 if f.get("available") else 0,
                       (f.get("slug") or code.lower())[:40], f.get("badge","")[:30], f.get("color","#2f6bff")[:20], f.get("icon","layers")[:20],
                       f.get("sort_order", type=int) or 0, 1 if f.get("featured") else 0, f.get("status","published") if f.get("status") in ("draft","published","archived") else "published",
                       f.get("max_file_mb", type=int), f.get("upload_workers", type=int), f.get("download_workers", type=int),
                       f.get("feature_flags","")[:2000], f.get("trial_days", type=int) or 0, f.get("original_price","")[:20], now(),
                       period, dur, cur_code))
            log("plan.create", code); flash(f"Plan {code} created."); return redirect(url_for("admin.plans"))
        if act == "duplicate":
            src = c.execute("SELECT * FROM plans WHERE code=?", (f.get("code"),)).fetchone()
            if not src: abort(404)
            base = _plan_code(src["name"] + "_COPY"); n = 1; code = base
            while c.execute("SELECT 1 FROM plans WHERE code=?", (code,)).fetchone():
                code = f"{base}{n}"; n += 1
            cols = [k for k in src.keys() if k != "code"]
            c.execute(f"INSERT INTO plans(code,{','.join(cols)}) VALUES(?,{','.join('?'*len(cols))})",
                      [code] + [src[k] for k in cols])
            c.execute("UPDATE plans SET name=?, status='draft', featured=0, updated=? WHERE code=?", (src["name"] + " (copy)", now(), code))
            log("plan.duplicate", f"{src['code']} -> {code}"); flash(f"Duplicated as {code} (draft)."); return redirect(url_for("admin.plans"))
        if act == "archive":
            code = f.get("code")
            if code in ("FREE", "PRO"):
                flash("Core FREE and PRO plans cannot be archived. Unpublish or edit them instead.", "error"); return redirect(url_for("admin.plans"))
            active = one("SELECT COUNT(*) FROM users WHERE plan=?", (code,))
            if active:
                c.execute("UPDATE plans SET status='archived', available=0, updated=? WHERE code=?", (now(), code))
                flash(f"Plan {code} archived ({active} user(s) still reference it; plan definition kept).")
            else:
                c.execute("UPDATE plans SET status='archived', available=0, updated=? WHERE code=?", (now(), code))
                flash(f"Plan {code} archived.")
            log("plan.archive", code); return redirect(url_for("admin.plans"))
        # save / edit existing
        code = f.get("code")
        pl = c.execute("SELECT * FROM plans WHERE code=?", (code,)).fetchone()
        if not pl: abort(400)
        gb = f.get("storage_gb", type=int)
        if not gb or gb < 1 or gb > 100000: flash("Invalid storage size.", "error"); return redirect(url_for("admin.plans"))
        status = f.get("status") if f.get("status") in ("draft", "published", "archived") else (pl["status"] if "status" in pl.keys() else "published")
        available = 1 if f.get("available") and status == "published" else 0
        period = f.get("billing_period") or (pl["billing_period"] if "billing_period" in pl.keys() else None) or "custom"
        period = str(period).lower()
        if period not in ("lifetime","monthly","quarterly","half_yearly","yearly","custom"): period = "custom"
        try: dur = int(f.get("duration_days") if f.get("duration_days") not in (None,"") else (pl["duration_days"] if "duration_days" in pl.keys() else 0) or 0)
        except (TypeError, ValueError): dur = 0
        if period == "lifetime": dur = 0
        cur_code = (f.get("currency_code") or (pl["currency_code"] if "currency_code" in pl.keys() else "INR") or "INR").upper()[:8]
        c.execute("""UPDATE plans SET name=?,price=?,storage_gb=?,billing=?,description=?,features=?,button=?,available=?,
                     badge=?,color=?,icon=?,sort_order=?,featured=?,status=?,max_file_mb=?,upload_workers=?,download_workers=?,
                     feature_flags=?,trial_days=?,original_price=?,slug=?,updated=?,billing_period=?,duration_days=?,currency_code=? WHERE code=?""",
                  (f.get("name", pl["name"])[:60], f.get("price", pl["price"])[:20], gb, f.get("billing", "")[:40],
                   f.get("description", "")[:300], f.get("features", "")[:2000], f.get("button", "")[:40], available,
                   f.get("badge", "")[:30], f.get("color", "#2f6bff")[:20], f.get("icon", "layers")[:20],
                   f.get("sort_order", type=int) or 0, 1 if f.get("featured") else 0, status,
                   f.get("max_file_mb", type=int), f.get("upload_workers", type=int), f.get("download_workers", type=int),
                   f.get("feature_flags", "")[:2000], f.get("trial_days", type=int) or 0, f.get("original_price", "")[:20],
                   (f.get("slug") or code.lower())[:40], now(), period, dur, cur_code, code))
        n = one("SELECT COUNT(*) FROM users u WHERE plan=? AND (SELECT COALESCE(SUM(size),0) FROM files WHERE user_id=u.id)>?", (code, gb * GB))
        flash("Plan saved. Existing subscriptions keep their current quota unless changed individually." + (f" Warning: {n} user(s) already use more than {gb} GB; files are kept." if n else ""))
        log("plan.edit", code); return redirect(url_for("admin.plans"))
    rows = c.execute("SELECT * FROM plans ORDER BY COALESCE(sort_order,0), code").fetchall()
    stats = {
        "total": len(rows),
        "published": sum(1 for r in rows if (r["status"] if "status" in r.keys() else "published") == "published" and r["available"]),
        "draft": sum(1 for r in rows if (r["status"] if "status" in r.keys() else "") == "draft"),
        "subs": one("SELECT COUNT(*) FROM subscriptions WHERE status='active'"),
    }
    return render_template("adm/plans.html", plans=rows, stats=stats)

# ---------- website editors (draft / publish / versions) ----------
def valid(k, v):
    v = v.strip()
    if k in ("primary", "secondary", "bg"): return v if re.fullmatch(r"#[0-9a-fA-F]{6}", v) else None
    if k in ("header_bg", "cta_color"): return v if v == "" or re.fullmatch(r"#[0-9a-fA-F]{6}", v) else None
    if k in ("cta_free_url", "cta_pro_url"): return v if v == core.safe_url(v) and v != "#" or v == "#" else None
    if k in ("social", "footer_links"):
        for line in v.splitlines():
            p = line.split("|")
            if line.strip() and (len(p) < 2 or core.safe_url(p[1]) == "#"): return None
        return v[:2000]
    if k == "features":
        for line in v.splitlines():
            p = [x.strip() for x in line.split("|")]
            if len(p) > 2 and p[2] and p[2] not in core.ICONS: return None
        return v[:4000]
    if k == "site_name": return v[:60] if v else None
    if k in ("pwa_enabled", "mobile_nav"): return v if v in ("0", "1") else None
    if k in ("pwa_theme", "pwa_bg"): return v if re.fullmatch(r"#[0-9a-fA-F]{6}", v) else None
    if k == "pwa_display": return v if v in ("standalone", "minimal-ui", "fullscreen", "browser") else None
    if k in ("pwa_name", "pwa_short", "install_title"): return v[:80]
    if k == "theme": return v if v in ("dark", "light") else None
    if k == "anim": return v if v in ("on", "off") else None
    if k == "font": return v if v in FONTS else None
    if k in ("radius", "btn_radius", "font_size", "spacing", "logo_size"):
        lim = {"radius": (0, 40), "btn_radius": (0, 40), "font_size": (12, 22), "spacing": (0, 120), "logo_size": (20, 80)}[k]
        return v if v.isdigit() and lim[0] <= int(v) <= lim[1] else None
    return v[:4000]

def versions(): return db().execute("SELECT * FROM versions ORDER BY id DESC LIMIT 15").fetchall()

def _bump(c): c.execute("UPDATE settings SET live=CAST(live AS INTEGER)+1, draft=CAST(live AS INTEGER)+1 WHERE key='settings_version'")

def publish_all(note="before publish"):
    """Atomic: either every draft value goes live, or nothing changes and the previous live site is preserved."""
    c = db()
    for k in ("layout", "fx"):
        try: json.loads(c.execute("SELECT draft FROM settings WHERE key=?", (k,)).fetchone()[0])
        except Exception: return False, f"The {k} draft is invalid; publish cancelled and the live site is unchanged."
    c.execute("BEGIN IMMEDIATE")
    try:
        snap = json.dumps({r["key"]: r["live"] for r in c.execute("SELECT key,live FROM settings") if r["key"] in PUBLISH_KEYS})
        c.execute("INSERT INTO versions(ts,actor,note,data) VALUES(?,?,?,?)", (now(), adm()["username"], note, snap))
        for k in PUBLISH_KEYS: c.execute("UPDATE settings SET live=draft WHERE key=?", (k,))
        _bump(c); c.execute("COMMIT"); return True, ""
    except Exception as e:
        c.execute("ROLLBACK"); return False, f"Publish failed and was rolled back; the live site is unchanged ({e})."

def restore_version(vid):
    c = db(); v = c.execute("SELECT * FROM versions WHERE id=?", (vid,)).fetchone()
    if not v: return False, "Version not found."
    c.execute("BEGIN IMMEDIATE")
    try:
        for k, val in json.loads(v["data"]).items():
            if k in PUBLISH_KEYS: c.execute("UPDATE settings SET draft=?, live=? WHERE key=?", (val, val, k))
        _bump(c); c.execute("COMMIT"); return True, ""
    except Exception as e:
        c.execute("ROLLBACK"); return False, f"Restore failed and was rolled back ({e})."

def common_action(a, default_keys):
    """publish / restore / defaults, shared by every editor page. Returns True if handled."""
    if a == "publish":
        ok, m = publish_all(); flash("Published. The public website now shows these changes." if ok else m, None if ok else "error"); log("site.publish", ok=1 if ok else 0)
    elif a == "restore":
        ok, m = restore_version(request.form.get("vid", type=int)); flash("Previous version restored and published." if ok else m, None if ok else "error"); log("site.restore", request.form.get("vid", ""), ok=1 if ok else 0)
    elif a == "defaults":
        for k in default_keys: db().execute("UPDATE settings SET draft=? WHERE key=?", (core.DEFAULTS[k], k))
        flash("Draft reset to defaults. Publish to apply."); log("site.defaults")
    else: return False
    return True

def make_editor(group):
    def view():
        c = db(); keys = GROUPS[group]
        if request.method == "POST":
            a = request.form["action"]
            if a == "save":
                new, bad = {}, []
                for k in keys:
                    if k not in IMG_KEYS and k in request.form:
                        v = valid(k, request.form[k])
                        if v is None: bad.append(k)
                        else: new[k] = v
                if not bad:
                    for k in keys:
                        if k in IMG_KEYS:
                            if request.form.get("rm_" + k): new[k] = ""
                            name, err = core.save_image(request.files.get(k), core.BRAND_DIR)
                            if err: bad.append(f"{k} ({err})")
                            elif name: new[k] = name
                if bad: flash("Nothing was saved. Fix: " + ", ".join(bad) + ".", "error")
                else:
                    c.execute("BEGIN IMMEDIATE")
                    try:
                        for k, v in new.items(): c.execute("UPDATE settings SET draft=? WHERE key=?", (v, k))
                        c.execute("COMMIT"); flash(f"Draft saved ({len(new)} setting(s)). It is not public until you publish."); log("site.save_draft", group)
                    except Exception as e: c.execute("ROLLBACK"); flash(f"Save failed: {e}", "error")
            elif not common_action(a, keys): abort(400)
            return redirect(request.path)
        D = {r["key"]: r["draft"] for r in c.execute("SELECT key,draft FROM settings")}
        return render_template("adm/editor.html", D=D, keys=keys, group=group, FONTS=FONTS, IMG_KEYS=IMG_KEYS, tabs=[g for g in GROUPS if g != "website-editor"] + ["website-editor"], ICONS=core.ICONS, versions=versions())
    view.__name__ = "ed_" + group.replace("-", "_")
    bp.route("/" + ENDPOINT.get(group, group), methods=["GET", "POST"])(need(view))
for _g in GROUPS: make_editor(_g)

# ---------- notifications ----------
@bp.route("/notifications", methods=["GET", "POST"])
@need
def notifications():
    if request.method == "POST":
        t, b, who = request.form["title"][:120], request.form["body"][:1000], request.form["to"].strip()
        us = db().execute("SELECT id FROM users WHERE role='user' AND status='active'" + ("" if who in ("", "all") else " AND username=?"), () if who in ("", "all") else (who,)).fetchall(); batch = uuid.uuid4().hex
        if not t or not us: flash("Title and at least one recipient are required.", "error")
        else:
            for u in us: db().execute("INSERT INTO notifications(batch,user_id,title,body,created) VALUES(?,?,?,?,?)", (batch, u["id"], t, b, now()))
            log("notify.send", f"{t} -> {len(us)} user(s)"); flash(f"Delivered to {len(us)} user dashboard(s).")
        return redirect(url_for("admin.notifications"))
    return render_template("adm/notifications.html", rows=db().execute("SELECT title,MIN(created) c,COUNT(*) n,COUNT(read_at) r FROM notifications GROUP BY batch ORDER BY c DESC LIMIT 50").fetchall())

# ---------- security ----------
@bp.route("/security", methods=["GET", "POST"])
@need
def security():
    if request.method == "POST":
        if request.form["action"] == "revoke": db().execute("UPDATE sessions SET revoked=1 WHERE sid=?", (request.form["sid"],)); log("session.revoke", request.form["sid"][:8])
        flash("Session revoked."); return redirect(url_for("admin.security"))
    k = request.args.get("kind", ""); c = db()
    return render_template("adm/security.html", ev=c.execute("SELECT * FROM security_events WHERE (?='' OR kind=?) ORDER BY id DESC LIMIT 100", (k, k)).fetchall(), kind=k,
        sess=c.execute("SELECT s.*,u.username FROM sessions s JOIN users u ON u.id=s.user_id WHERE revoked=0 ORDER BY is_admin DESC, last_seen DESC LIMIT 100").fetchall(),
        locked=c.execute("SELECT * FROM users WHERE status!='active'").fetchall(), me=session.get("sid"),
        kinds=[r[0] for r in c.execute("SELECT DISTINCT kind FROM security_events")])

# ---------- audit logs ----------
@bp.route("/activity-logs")
@need
def logs():
    a = request.args; w, p = ["1=1"], []
    if a.get("q"): w.append("(actor LIKE ? OR action LIKE ? OR target LIKE ? OR detail LIKE ?)"); p += [f"%{a['q']}%"] * 4
    if a.get("from"): w.append("ts>=?"); p.append(a["from"])
    if a.get("to"): w.append("ts<=?"); p.append(a["to"] + " 23:59:59")
    cond = " AND ".join(w)
    if a.get("export") == "csv":
        rows = db().execute(f"SELECT id,ts,actor,action,target,detail,ok,reason,ip FROM audit WHERE {cond} ORDER BY id DESC", p).fetchall(); out = io.StringIO(); wr = csv.writer(out); wr.writerow(rows[0].keys() if rows else ["id"])
        for r in rows: wr.writerow([("'" + str(x) if str(x)[:1] in "=+-@" else x) for x in tuple(r)])   # neutralise CSV formula injection
        log("audit.export", f"{len(rows)} rows"); return Response(out.getvalue(), mimetype="text/csv", headers={"Content-Disposition": "attachment; filename=audit.csv"})
    total = one(f"SELECT COUNT(*) FROM audit WHERE {cond}", p); pg, pages = page_of(total, 50)
    return render_template("adm/logs.html", rows=db().execute(f"SELECT * FROM audit WHERE {cond} ORDER BY id DESC LIMIT 50 OFFSET ?", p + [(pg - 1) * 50]).fetchall(), page=pg, pages=pages, total=total)

# ---------- backups ----------
def _sha(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""): h.update(b)
    return h.hexdigest()

def verify(r):
    p = r["path"]
    try:
        if not os.path.isfile(p) or _sha(p) != r["sha256"]: return False
        if r["kind"] == "db":
            cn = sqlite3.connect(p); ok = cn.execute("PRAGMA integrity_check").fetchone()[0] == "ok"; cn.close(); return ok
        with tarfile.open(p) as t: t.getmembers()
        return True
    except Exception: return False

def make_backup(kind):
    if os.path.realpath(BACKUPS).startswith(os.path.realpath(core.STORAGE)): flash("Backup folder must be outside the storage directory.", "error"); return
    os.makedirs(BACKUPS, exist_ok=True); ts = datetime.utcnow().strftime("%Y%m%d-%H%M%S-") + secrets.token_hex(2)
    p = os.path.join(BACKUPS, f"{kind}-{ts}" + (".sqlite" if kind == "db" else ".tar.gz"))
    if kind == "db":
        src = sqlite3.connect(core.DB_PATH); dst = sqlite3.connect(p); src.backup(dst); dst.close(); src.close()
    else:
        with tarfile.open(p, "w:gz") as t: t.add(os.path.join(core.STORAGE, "users"), arcname="users")
    c = db(); c.execute("INSERT INTO backups(kind,path,size,sha256,status,created) VALUES(?,?,?,?,?,?)", (kind, p, os.path.getsize(p), _sha(p), "unverified", now()))
    r = c.execute("SELECT * FROM backups WHERE id=last_insert_rowid()").fetchone(); good = verify(r)
    c.execute("UPDATE backups SET status=?, verified=? WHERE id=?", ("verified" if good else "FAILED", now(), r["id"])); return good

@bp.route("/backup", methods=["GET", "POST"])
@need
def backup():
    c = db()
    if request.method == "POST":
        a = request.form["action"]
        if a in ("db", "files"): ok = make_backup(a); log("backup." + a, ok=1 if ok else 0); flash("Backup created and verified." if ok else "Backup FAILED verification - do not rely on it.")
        elif a == "verify":
            r = c.execute("SELECT * FROM backups WHERE id=?", (request.form.get("id", type=int),)).fetchone() or abort(404); good = verify(r)
            c.execute("UPDATE backups SET status=?, verified=? WHERE id=?", ("verified" if good else "FAILED", now(), r["id"])); flash("Verified." if good else "Verification FAILED.")
        elif a == "restore":
            r = c.execute("SELECT * FROM backups WHERE id=? AND kind='db'", (request.form.get("id", type=int),)).fetchone() or abort(404)
            if request.form.get("confirm") != "RESTORE" or not reason_or_400(): flash("Type RESTORE and give a reason.", "error")
            elif not verify(r): flash("Backup failed verification; restore refused.", "error")
            else:
                make_backup("db")                                                        # pre-restore safety backup
                pre = c.execute("SELECT kind,path,size,sha256,status,created,verified FROM backups ORDER BY id DESC LIMIT 1").fetchone()
                log("backup.restore", f"from backup {r['id']}", reason=request.form["reason"])
                src = sqlite3.connect(r["path"]); dst = sqlite3.connect(core.DB_PATH, isolation_level=None); src.backup(dst); src.close()
                for row in (r, pre):   # a snapshot never contains its own record, so re-add both records to the history
                    if not dst.execute("SELECT 1 FROM backups WHERE path=?", (row["path"],)).fetchone():
                        dst.execute("INSERT INTO backups(kind,path,size,sha256,status,created,verified) VALUES(?,?,?,?,?,?,?)", (row["kind"], row["path"], row["size"], row["sha256"], row["status"], row["created"], row["verified"]))
                dst.execute("INSERT INTO audit(actor,action,detail,ts,ip,ok,reason,target) VALUES(?,?,?,?,?,1,?,'')", (adm()["username"], "backup.restore_done", f"restored backup {r['id']}", now(), request.remote_addr, request.form["reason"])); dst.close()
                session.clear(); return redirect(url_for("admin.login"))
        elif a == "retention":
            keep = max(1, int(request.form.get("keep", 5))); 
            for k in ("db", "files"):
                for r in c.execute("SELECT * FROM backups WHERE kind=? AND status='verified' ORDER BY id DESC LIMIT -1 OFFSET ?", (k, keep)).fetchall():
                    try: os.remove(r["path"])
                    except OSError: pass
                    c.execute("DELETE FROM backups WHERE id=?", (r["id"],))
            log("backup.retention", f"keep {keep}"); flash(f"Retention applied: kept newest {keep} verified per type.")
        return redirect(url_for("admin.backup"))
    return render_template("adm/backup.html", rows=c.execute("SELECT * FROM backups ORDER BY id DESC LIMIT 50").fetchall(), bdir=BACKUPS)

# ---------- system settings (apply immediately) ----------
SYS = ["max_file_gb", "upload_retention_hours", "disk_reserve_gb", "max_upload_mb", "allowed_types", "trash_days", "session_hours", "pw_min", "backup_keep", "contact_email", "privacy", "terms"]
@bp.route("/system-settings", methods=["GET", "POST"])
@need
def system_settings():
    c = db()
    if request.method == "POST":
        f = request.form; upd = {"maintenance": "1" if f.get("maintenance") else "0", "registration_open": "1" if f.get("registration_open") else "0"}
        for k in SYS:
            v = f.get(k, "").strip()
            if k in ("max_upload_mb", "trash_days", "pw_min", "backup_keep"): v = v if v.isdigit() and int(v) >= 1 else None
            elif k in ("max_file_gb", "upload_retention_hours", "disk_reserve_gb"): v = v if re.fullmatch(r"\d+(\.\d+)?", v) and float(v) > 0 else None
            elif k == "session_hours": v = v if re.fullmatch(r"\d+(\.\d+)?", v) and float(v) > 0 else None
            elif k == "allowed_types": v = ",".join(x for x in re.split(r"[,\s]+", v.lower()) if x in core.ALLOWED) or None   # can never allow types outside the safe list
            if v: upd[k] = v[:4000]
        for k, v in upd.items(): c.execute("UPDATE settings SET draft=?, live=? WHERE key=?", (v, v, k))
        log("system.settings", ", ".join(upd)); flash("Settings saved."); return redirect(url_for("admin.system_settings"))
    return render_template("adm/settings.html", L={r["key"]: r["live"] for r in c.execute("SELECT key,live FROM settings")}, keys=SYS)


# ---------- Currency Symbol Manager (display only; does not convert money) ----------
CURRENCY_KEYS = ["currency_symbol", "currency_code", "currency_position", "currency_thousands", "currency_decimal", "currency_decimals"]

def _validate_currency_form(f):
    """Validate and sanitize currency display settings. Returns (ok, dict|error)."""
    sym = (f.get("currency_symbol") or "").strip()
    # Reject control characters and markup; allow Unicode currency symbols + letters/digits
    if not sym or len(sym) > 16:
        return False, "Symbol is required and must be at most 16 characters."
    if re.search(r"[\x00-\x1f\x7f<>\"'`\\]", sym):
        return False, "Symbol contains unsafe characters."
    code = (f.get("currency_code") or "").strip().upper()[:8]
    if code and not re.fullmatch(r"[A-Z0-9]{1,8}", code):
        return False, "Currency code must be 1–8 letters/digits (e.g. INR, USD, AED)."
    pos = (f.get("currency_position") or "before").strip().lower()
    if pos not in ("before", "after"):
        pos = "before"
    thou = f.get("currency_thousands", ",")
    if thou not in (",", ".", " ", "'", ""):
        thou = ","
    dec = f.get("currency_decimal") or "."
    if dec not in (".", ","):
        dec = "."
    if thou and thou == dec:
        return False, "Thousands separator and decimal separator must differ."
    try:
        places = int(f.get("currency_decimals") or 0)
    except (TypeError, ValueError):
        places = 0
    places = max(0, min(4, places))
    return True, {
        "currency_symbol": sym,
        "currency_code": code or core.CURRENCY_DEFAULTS["currency_code"],
        "currency_position": pos,
        "currency_thousands": thou,
        "currency_decimal": dec,
        "currency_decimals": str(places),
    }

@bp.route("/currency", methods=["GET", "POST"])
@need
def currency_settings():
    """Admin → General Settings → Currency Symbol Manager.
    Display preference only — never changes stored amounts or payment currency."""
    c = db()
    # Ensure keys exist (INSERT OR IGNORE from DEFAULTS already runs at startup)
    for k, v in core.CURRENCY_DEFAULTS.items():
        c.execute("INSERT OR IGNORE INTO settings(key,draft,live) VALUES(?,?,?)", (k, v, v))
    if request.method == "POST":
        action = request.form.get("action") or "save"
        if action == "reset":
            for k, v in core.CURRENCY_DEFAULTS.items():
                c.execute("UPDATE settings SET draft=?, live=? WHERE key=?", (v, v, k))
            log("currency.reset", "defaults restored")
            flash("Currency display reset to defaults (₹ / INR).")
            return redirect(url_for("admin.currency_settings"))
        ok, data = _validate_currency_form(request.form)
        if not ok:
            flash(data, "error")
            return redirect(url_for("admin.currency_settings"))
        for k, v in data.items():
            c.execute("UPDATE settings SET draft=?, live=? WHERE key=?", (v, v, k))
        log("currency.settings", f"symbol={data['currency_symbol']} code={data['currency_code']} pos={data['currency_position']}")
        flash("Currency display settings saved. Applied site-wide.")
        return redirect(url_for("admin.currency_settings"))
    L = {r["key"]: r["live"] for r in c.execute("SELECT key,live FROM settings WHERE key IN (%s)" % ",".join("?" * len(CURRENCY_KEYS)), CURRENCY_KEYS)}
    for k, v in core.CURRENCY_DEFAULTS.items():
        L.setdefault(k, v)
    # Live previews for common amounts
    previews = [(n, core.format_amount(n, L)) for n in (0, 99, 1000, 1250.5, 1000000)]
    return render_template("adm/currency.html", L=L, previews=previews)


# ---------- Pro Experience Manager ----------
PRO_FEATURE_KEYS = [
    ("pro_dashboard", "Pro Dashboard"),
    ("pro_upload_queue", "Upload queue / concurrency"),
    ("pro_upload_center", "Quick Upload Center"),
    ("pro_retry", "Upload auto-retry"),
    ("pro_priority_dl", "Priority download workers"),
    ("pro_appearance_studio", "Appearance Studio"),
    ("pro_themes", "Premium themes"),
    ("pro_bg_media", "Custom background media"),
    ("pro_effects", "Particle effects"),
    ("pro_avatars", "Avatar effects"),
    ("pro_folders", "Folder styles / colours"),
    ("pro_widgets", "Dashboard widgets"),
    ("pro_analytics", "Storage analytics"),
    ("pro_activity", "Activity history"),
    ("pro_notifications", "Premium notifications"),
    ("pro_badge", "Pro badge"),
    ("pro_glow", "Glow UI effects"),
    ("pro_vault", "Secure Vault"),
    ("pro_versions", "File version history"),
    ("pro_shares_advanced", "Advanced sharing"),
    ("pro_duplicate_finder", "Duplicate finder"),
    ("pro_tags", "File tags"),
    ("pro_smart_folders", "Smart folders"),
    ("pro_profile_cover", "Profile cover"),
    ("pro_browser_notify", "Browser notifications"),
    ("pro_speed_monitor", "Live speed monitor"),
    ("pro_speed_test", "Connection speed test"),
    ("pro_server_metrics", "Server metrics visibility"),
    ("ad_free", "Ad-free experience"),
    ("priority_support", "Priority support flag"),
    ("early_access", "Early access flag"),
    ("promotional_preview", "Allow Free promotional preview"),
]
PRO_LIMIT_KEYS = [
    ("free_upload_workers", "Free upload workers", 1, 4),
    ("pro_upload_workers", "Pro upload workers", 1, 8),
    ("free_download_workers", "Free download workers", 1, 4),
    ("pro_download_workers", "Pro download workers", 1, 8),
    ("retry_attempts", "Upload retry attempts", 0, 10),
    ("retry_base_ms", "Retry base delay (ms)", 200, 10000),
    ("max_bg_image_mb", "Max BG image MB", 1, 20),
    ("max_bg_video_mb", "Max BG video MB", 5, 80),
    ("max_versions_per_file", "Max versions per file", 1, 20),
    ("vault_idle_minutes", "Vault auto-lock minutes", 1, 120),
    ("speed_poll_ms", "Speed poll interval ms", 500, 5000),
    ("speed_history_sec", "Speed graph history seconds", 15, 120),
]

@bp.route("/pro-experience", methods=["GET", "POST"])
@need
def pro_experience():
    """Admin control of Pro feature gates and transfer limits (backend-enforced)."""
    c = db()
    fx = core.get_fx(core.S())
    features = dict(fx.get("features") or {})
    limits = dict(fx.get("limits") or {})
    if request.method == "POST":
        for key, _label in PRO_FEATURE_KEYS:
            features[key] = bool(request.form.get("feat_" + key))
        for key, _label, lo, hi in PRO_LIMIT_KEYS:
            try:
                v = int(request.form.get("lim_" + key) or limits.get(key) or lo)
            except (TypeError, ValueError):
                v = int(limits.get(key) or lo)
            limits[key] = max(lo, min(hi, v))
        fx["features"] = features
        fx["limits"] = limits
        c.execute("UPDATE settings SET draft=?, live=? WHERE key='fx'", (json.dumps(fx), json.dumps(fx)))
        log("pro.experience", "features/limits updated")
        flash("Pro Experience settings saved. Backend gates updated immediately.")
        return redirect(url_for("admin.pro_experience"))
    return render_template(
        "adm/pro_experience.html",
        features=features, limits=limits,
        feature_keys=PRO_FEATURE_KEYS, limit_keys=PRO_LIMIT_KEYS,
    )


# ---------------------------------------------------------------------------
# NEXORA Drive for Desktop — Admin controls (additive)
# ---------------------------------------------------------------------------
@bp.route("/desktop", methods=["GET", "POST"])
@need
def desktop_settings():
    """Desktop app availability, version, device limits, download link."""
    import desktop_api
    desktop_api.ensure_desktop_schema()
    c = db()
    keys = (
        "desktop_enabled", "desktop_min_version", "desktop_latest_version",
        "desktop_download_url", "desktop_max_devices_free", "desktop_max_devices_pro",
        "desktop_changelog",
    )
    if request.method == "POST":
        for k in keys:
            val = (request.form.get(k) or "").strip()
            if k == "desktop_enabled":
                val = "1" if request.form.get("desktop_enabled") else "0"
            if k in ("desktop_max_devices_free", "desktop_max_devices_pro"):
                try:
                    val = str(max(1, min(50, int(val or "1"))))
                except ValueError:
                    val = "1"
            row = c.execute("SELECT 1 FROM settings WHERE key=?", (k,)).fetchone()
            if row:
                c.execute("UPDATE settings SET draft=?, live=? WHERE key=?", (val, val, k))
            else:
                c.execute("INSERT INTO settings(key, draft, live) VALUES(?,?,?)", (k, val, val))
        log("desktop.settings", "desktop app settings updated")
        flash("Desktop application settings saved.")
        return redirect(url_for("admin.desktop_settings"))

    S = core.S()
    devices = c.execute(
        """SELECT d.*, u.username, u.email FROM desktop_devices d
           JOIN users u ON u.id = d.user_id
           ORDER BY d.last_seen DESC LIMIT 200"""
    ).fetchall()
    return render_template(
        "adm/desktop.html",
        S=S, devices=devices, keys=keys,
    )


@bp.route("/desktop/device/<device_id>/revoke", methods=["POST"])
@need
def desktop_revoke_device(device_id):
    import desktop_api
    desktop_api.ensure_desktop_schema()
    row = db().execute("SELECT * FROM desktop_devices WHERE device_id=?", (device_id,)).fetchone()
    if not row:
        flash("Device not found.", "error")
        return redirect(url_for("admin.desktop_settings"))
    db().execute("UPDATE desktop_devices SET revoked_at=? WHERE device_id=?", (now(), device_id))
    db().execute("UPDATE desktop_access_tokens SET revoked=1 WHERE device_id=?", (device_id,))
    log("desktop.revoke", f"device={device_id} user_id={row['user_id']}")
    flash("Device revoked. The client will be signed out on next request.")
    return redirect(url_for("admin.desktop_settings"))

@bp.get("/insights")
@need
def insights():
    """Aggregate storage and recovery activity. Restricted to system administrators."""
    days=request.args.get("days",30,type=int)
    if days not in (7,30,90):days=30
    c=db()
    cutoff=(datetime.utcnow()-timedelta(days=days-1)).strftime("%Y-%m-%d")
    events={r[0]:r[1] for r in c.execute("SELECT kind,count(*) FROM events WHERE ts>=? AND kind IN ('backup_created','backup_restored','upload','download') GROUP BY kind",(cutoff,))}
    items=[]
    for kind,label in [('db','Database'),('files','File storage')]:
        last=c.execute("SELECT * FROM backups WHERE kind=? ORDER BY id DESC LIMIT 1",(kind,)).fetchone()
        state='No backup'
        if last:
            state='Unavailable' if not os.path.isfile(last['path']) else last['status'].capitalize()
        items.append((label,state,last['created'] if last else '—'))
    sizes={key:[title,0,0] for key,(title,icon) in core.CAT_META.items()}
    sizes.update(other=['Other files',0,0],bin=['Recycle bin',0,0])
    for ext,deleted,n,size in c.execute("SELECT ext,deleted_at IS NOT NULL,count(*),sum(size) FROM files GROUP BY 1,2"):
        key='bin' if deleted else next((k for k,group in core.CATS.items() if ext in group),'other')
        sizes[key][1]+=n
        sizes[key][2]+=size
    if request.args.get("export")=="csv":
        buf=io.StringIO()
        writer=csv.writer(buf)
        writer.writerow(['Category','Current file count','Current bytes'])
        writer.writerows(sizes.values())
        writer.writerow([])
        writer.writerow(['Activity','Count since '+cutoff+' UTC'])
        for k in ('backup_created','backup_restored','upload','download'):writer.writerow([k,events.get(k,0)])
        return Response(buf.getvalue(),mimetype="text/csv",headers={"Content-Disposition":"attachment; filename=nexora-insights.csv"})
    return render_template('adm/insights.html',items=items,days=days,events=events,
        sizes=sizes.values(),total=sum(v[2] for v in sizes.values()),
        sets=one("SELECT count(*) FROM collections"),notes=one("SELECT count(*) FROM file_notes"),
        active=one("SELECT count(*) FROM share_links WHERE allow_download=1 AND revoked_at IS NULL AND (expires_at IS NULL OR expires_at>?) AND (max_downloads IS NULL OR download_count<max_downloads)",(now(),)))

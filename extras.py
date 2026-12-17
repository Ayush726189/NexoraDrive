"""PWA (manifest, service worker, icons, offline page), outbound email, and password reset."""
import io, ssl, smtplib, secrets, hashlib, re, functools
from email.message import EmailMessage
from datetime import datetime, timedelta
from flask import request, redirect, url_for, render_template, flash, abort, Response, jsonify, send_file
from werkzeug.security import generate_password_hash
import app as core
app, db, now, FMT = core.app, core.db, core.now, core.FMT

# ---------- PWA ----------
def _hex(h): h = h.lstrip("#"); return tuple(int(h[i:i + 2], 16) for i in (0, 2, 4))

@functools.lru_cache(maxsize=32)
def _icon(size, maskable, c1, c2, custom):
    from PIL import Image, ImageDraw
    if custom:
        im = Image.open(os.path.join(core.BRAND_DIR, custom)).convert("RGBA"); s = min(im.size); im = im.crop(((im.width - s) // 2, (im.height - s) // 2, (im.width + s) // 2, (im.height + s) // 2)).resize((size, size))
    else:
        base = Image.new("RGB", (size, size), _hex(c1)); top = Image.new("RGB", (size, size), _hex(c2))
        im = Image.composite(top, base, Image.linear_gradient("L").resize((size, size)).rotate(45, expand=False)).convert("RGBA")
        d = ImageDraw.Draw(im); k = 0.62 if maskable else 0.8; o = size * (1 - k) / 2; w = size * k; sw = max(2, int(size * .085))
        pts = [(o + w * .22, o + w * .8), (o + w * .22, o + w * .2), (o + w * .78, o + w * .8), (o + w * .78, o + w * .2)]
        d.line(pts, fill="white", width=sw, joint="curve")
        for p in (pts[0], pts[1], pts[2], pts[3]): d.ellipse((p[0] - sw / 2, p[1] - sw / 2, p[0] + sw / 2, p[1] + sw / 2), fill="white")
    if not maskable and not custom:
        m = Image.new("L", (size, size), 0); ImageDraw.Draw(m).rounded_rectangle((0, 0, size - 1, size - 1), radius=size // 5, fill=255); im.putalpha(m)
    out = io.BytesIO(); im.save(out, "PNG"); return out.getvalue()
import os

@app.route("/pwa-icon/<name>")
def pwa_icon(name):
    spec = {"192": (192, False), "512": (512, False), "maskable": (512, True)}.get(name.replace(".png", ""))
    if not spec: abort(404)
    S = core.S(); custom = S.get("pwa_icon") if S.get("pwa_icon") and os.path.isfile(os.path.join(core.BRAND_DIR, S.get("pwa_icon", "x"))) else ""
    return Response(_icon(spec[0], spec[1], S["primary"], S["secondary"], custom), mimetype="image/png", headers={"Cache-Control": "public, max-age=300"})

@app.route("/manifest.webmanifest")
def manifest():
    S = core.S(); nm = S.get("pwa_name") or S["site_name"]
    m = {"name": nm, "short_name": (S.get("pwa_short") or nm)[:12], "description": S.get("seo_desc", ""), "start_url": "/?source=pwa", "scope": "/", "id": "/",
         "display": S.get("pwa_display") if S.get("pwa_display") in ("standalone", "minimal-ui", "fullscreen", "browser") else "standalone", "orientation": "any",
         "background_color": S.get("pwa_bg") or "#050a1c", "theme_color": S.get("pwa_theme") or "#2f6bff",
         "icons": [{"src": "/pwa-icon/192.png", "sizes": "192x192", "type": "image/png", "purpose": "any"}, {"src": "/pwa-icon/512.png", "sizes": "512x512", "type": "image/png", "purpose": "any"},
                   {"src": "/pwa-icon/maskable.png", "sizes": "512x512", "type": "image/png", "purpose": "maskable"}],
         "shortcuts": [{"name": "My Drive", "url": "/files"}, {"name": "Dashboard", "url": "/dashboard"}]}
    return Response(__import__("json").dumps(m), mimetype="application/manifest+json", headers={"Cache-Control": "no-cache"})

SW = """const V='nexora-%s';const PRE=['/offline','/static/nexora.css','/static/app.js','/static/fx.js'];
self.addEventListener('install',e=>{e.waitUntil(caches.open(V).then(c=>c.addAll(PRE)).then(()=>self.skipWaiting()))});
self.addEventListener('activate',e=>{e.waitUntil(caches.keys().then(k=>Promise.all(k.filter(x=>x!==V).map(x=>caches.delete(x)))).then(()=>self.clients.claim()))});
self.addEventListener('fetch',e=>{const r=e.request,u=new URL(r.url);if(r.method!=='GET'||u.origin!==location.origin)return;
 if(r.mode==='navigate'){e.respondWith(fetch(r).catch(()=>caches.match('/offline')));return}
 if(u.pathname.startsWith('/static/')){e.respondWith(caches.open(V).then(c=>c.match(r).then(h=>{const n=fetch(r).then(x=>{if(x.ok)c.put(r,x.clone());return x}).catch(()=>h);return h||n})))}});
/* Private data (/file/, /files, /upload, /admin) is never cached. */"""

@app.route("/sw.js")
def service_worker():
    return Response(SW % core.S().get("settings_version", "1"), mimetype="application/javascript", headers={"Cache-Control": "no-cache", "Service-Worker-Allowed": "/"})

@app.route("/offline")
def offline(): return render_template("offline.html")

# ---------- email ----------
def send_mail(to, subject, body):
    S = core.S()
    if not S.get("smtp_host"): return False, "SMTP is not configured."
    try:
        port = int(S.get("smtp_port") or 587); ctx = ssl.create_default_context()
        srv = smtplib.SMTP_SSL(S["smtp_host"], port, timeout=15, context=ctx) if S.get("smtp_security") == "ssl" else smtplib.SMTP(S["smtp_host"], port, timeout=15)
        with srv:
            if S.get("smtp_security") == "starttls": srv.starttls(context=ctx)
            if S.get("smtp_user"): srv.login(S["smtp_user"], core.secret("smtp_pass"))
            m = EmailMessage(); m["From"] = S.get("email_from") or S.get("smtp_user") or "noreply@localhost"; m["To"] = to; m["Subject"] = subject; m.set_content(body); srv.send_message(m)
        return True, ""
    except Exception as e: return False, f"{type(e).__name__}: {str(e)[:180]}"
core.send_mail = send_mail

def mail_ready(): return bool(core.S().get("smtp_host"))
_h = lambda t: hashlib.sha256(t.encode()).hexdigest()

@app.route("/forgot", methods=["GET", "POST"])
def forgot():
    if request.method == "POST":
        ident = request.form.get("ident", "").strip(); u = db().execute("SELECT * FROM users WHERE (username=? OR email=?) AND role='user' AND status='active'", (ident, ident)).fetchone()
        if mail_ready() and u and db().execute("SELECT COUNT(*) FROM password_resets WHERE user_id=? AND created>?", (u["id"], (datetime.utcnow() - timedelta(hours=1)).strftime(FMT))).fetchone()[0] < 3:
            tok = secrets.token_urlsafe(32); db().execute("INSERT INTO password_resets(user_id,token_hash,expires,created) VALUES(?,?,?,?)", (u["id"], _h(tok), (datetime.utcnow() + timedelta(hours=1)).strftime(FMT), now()))
            base = (core.S().get("public_url") or request.host_url).rstrip("/")
            ok, e = send_mail(u["email"], "Reset your password", f"Open this link within one hour to choose a new password:\n\n{base}/reset/{tok}\n\nIf you did not ask for this, ignore this email.")
            core.sec("password_reset_requested", u["username"], "sent" if ok else "email failed: " + e)
        flash("If that account exists and email is configured, a reset link has been sent.")
        return redirect(url_for("forgot"))
    return render_template("forgot.html", ready=mail_ready())

@app.route("/reset/<token>", methods=["GET", "POST"])
def reset(token):
    r = db().execute("SELECT * FROM password_resets WHERE token_hash=? AND used=0 AND expires>?", (_h(token), now())).fetchone()
    if not r: flash("This reset link is invalid or has expired."); return redirect(url_for("forgot"))
    if request.method == "POST":
        n = request.form["new"]
        if len(n) < int(core.S()["pw_min"]) or not re.search(r"\d", n) or not re.search(r"[A-Za-z]", n) or n != request.form["confirm"]: flash("Invalid password: letters and digits, long enough, and both fields must match.")
        else:
            db().execute("UPDATE users SET pw=?, must_change=0 WHERE id=?", (generate_password_hash(n), r["user_id"])); db().execute("UPDATE password_resets SET used=1 WHERE id=?", (r["id"],))
            db().execute("UPDATE sessions SET revoked=1 WHERE user_id=?", (r["user_id"],)); core.sec("password_reset_done", str(r["user_id"])); flash("Password updated. Please log in."); return redirect(url_for("login"))
    return render_template("reset.html")

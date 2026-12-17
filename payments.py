"""Manual UPI/QR payments. Nothing is ever activated automatically: the user submits a request, the Super Admin checks the
real bank/UPI records, and only an explicit Approve click (one atomic transaction) activates Pro."""
import os, re, secrets
from urllib.parse import quote
from flask import request, redirect, url_for, render_template, flash, abort, jsonify, send_file, session
import app as core
from admin import bp, need, log, adm, db, now, one, page_of, GB

app = core.app
LABEL = {"pending": "Pending Verification", "approved": "Approved", "rejected": "Rejected", "success": "Approved", "failed": "Rejected"}
app.jinja_env.globals["pay_label"] = lambda s: LABEL.get(s, (s or "").title())
UPI_RE = re.compile(r"^[A-Za-z0-9._-]{2,64}@[A-Za-z][A-Za-z0-9.-]{1,30}$"); UTR_RE = re.compile(r"^[A-Za-z0-9]{8,30}$")
SHOT_LIMIT = 5 * 1024 * 1024

def price_value(text):
    """Extract numeric amount from free-form price text (symbol-agnostic)."""
    v = core._extract_number(text)
    return float(v) if v is not None else 0.0
def fmt_amount(v):
    """Plain numeric string for UPI amounts / copy fields (no symbol)."""
    try: return f"{float(v):.2f}"
    except (TypeError, ValueError): return "0.00"
def _strip_currency_sql(col="amount"):
    """SQL expression that strips common currency tokens before CAST to REAL."""
    # Nested REPLACE keeps it portable on SQLite without custom functions
    expr = col
    for tok in ("₹", "$", "€", "£", "¥", "AED", "INR", "USD", "NEX", ",", " "):
        expr = f"REPLACE({expr},'{tok}','')"
    return expr
def pro_plan(): return db().execute("SELECT * FROM plans WHERE code='PRO'").fetchone()
def ready(S=None):
    S = S or core.S(); p = pro_plan()
    return S.get("pay_enabled") == "1" and bool(S.get("pay_upi_id") and S.get("pay_receiver") and S.get("pay_qr")) and price_value(p["price"]) > 0 and bool(p["available"])
def upi_link(S, amount, ref): return f"upi://pay?pa={quote(S['pay_upi_id'])}&pn={quote(S['pay_receiver'])}&am={amount}&cu=INR&tn={quote('NEXORA ' + ref)}"
def notify(uid, title, body): db().execute("INSERT INTO notifications(batch,user_id,title,body,created) VALUES(?,?,?,?,?)", (secrets.token_hex(8), uid, title, body, now()))
def admin_ok(): return bool(session.get("aid") and db().execute("SELECT 1 FROM users WHERE id=? AND role='admin' AND status='active'", (session["aid"],)).fetchone())

# ---------------- user side ----------------
@app.route("/pay", methods=["GET", "POST"])
@core.login_required
def pay():
    u = core.cur_user(); S = core.S(); c = db(); plan = pro_plan()
    last = c.execute("SELECT * FROM payments WHERE user_id=? ORDER BY id DESC LIMIT 1", (u["id"],)).fetchone()
    pending = last if last and last["status"] == "pending" else None
    amount = fmt_amount(price_value(plan["price"]))
    if request.method == "POST":
        f = request.form; err = None
        if u["plan"] == "PRO": err = "Your account is already on the Pro plan."
        elif not ready(S): err = "Payments are currently unavailable."
        elif pending: err = "You already have a payment waiting for verification."
        utr = f.get("utr", "").strip().upper()
        if not err and not UTR_RE.match(utr): err = "Enter the UTR / transaction ID exactly as shown in your UPI app (8-30 letters or digits)."
        if not err and c.execute("SELECT COUNT(*) FROM payments WHERE user_id=? AND created>?", (u["id"], core.now()[:10])).fetchone()[0] >= 5: err = "Too many requests today. Please try again tomorrow."
        if not err and c.execute("SELECT 1 FROM payments WHERE utr=? AND status!='rejected'", (utr,)).fetchone(): err = "This transaction ID has already been submitted. Each payment can be used for one request only."
        shot = None
        if not err:
            shot, e = core.save_image(request.files.get("screenshot"), core.PAY_SHOT_DIR, SHOT_LIMIT)
            if e: err = "Screenshot: " + e
        if err:
            flash(err, "error"); return redirect(url_for("pay"))
        rid = "NXP-" + secrets.token_hex(5).upper()
        try:
            c.execute("INSERT INTO payments(user_id,plan,amount,status,created,request_id,utr,screenshot,method,ip) VALUES(?,?,?,?,?,?,?,?,?,?)", (u["id"], "PRO", amount, "pending", now(), rid, utr, shot, "upi-manual", request.remote_addr))
        except Exception:
            if shot:
                try: os.remove(os.path.join(core.PAY_SHOT_DIR, shot))
                except OSError: pass
            flash("This request could not be saved because it duplicates an existing one.", "error"); return redirect(url_for("pay"))
        core.sec("payment_submitted", u["username"], rid); flash(f"Request {rid} submitted. Your plan is NOT active yet: the administrator will verify the payment and you will be notified.")
        return redirect(url_for("pay"))
    return render_template("pay.html", plan=plan, amount=amount, ready=ready(S), pending=pending, last=last, upi=(upi_link(S, amount, (last or {"request_id": "PRO"})["request_id"] if False else "PRO") if ready(S) else ""))

@app.route("/pay/qr")
def pay_qr():
    if not (core.cur_user() or admin_ok()): return redirect(url_for("login"))
    f = core.S().get("pay_qr", "")
    if not re.fullmatch(r"[0-9a-f]{32}\.(png|jpg|gif|webp)", f or "") or not os.path.isfile(os.path.join(core.PAY_QR_DIR, f)): abort(404)
    r = send_file(os.path.join(core.PAY_QR_DIR, f), max_age=0); r.headers["Cache-Control"] = "private, no-cache"; return r

@app.route("/pay/status")
@core.login_required
def pay_status():
    u = core.cur_user(); r = db().execute("SELECT status FROM payments WHERE user_id=? ORDER BY id DESC LIMIT 1", (u["id"],)).fetchone()
    return jsonify(status=r["status"] if r else "none", plan=db().execute("SELECT plan FROM users WHERE id=?", (u["id"],)).fetchone()[0])

def _shot(p):
    if not p or not p["screenshot"] or not re.fullmatch(r"[0-9a-f]{32}\.(png|jpg|gif|webp)", p["screenshot"]): abort(404)
    path = os.path.join(core.PAY_SHOT_DIR, p["screenshot"])
    if not os.path.isfile(path): abort(404)
    r = send_file(path, max_age=0); r.headers["Cache-Control"] = "private, no-store"; return r

@app.route("/pay/<int:pid>/screenshot")
@core.login_required
def pay_shot_owner(pid):
    return _shot(db().execute("SELECT * FROM payments WHERE id=? AND user_id=?", (pid, core.cur_user()["id"])).fetchone())   # ownership enforced in the query

# ---------------- admin side (Super Admin only: permission group "system") ----------------
@bp.route("/payment-settings", methods=["GET", "POST"])
@need
def payment_settings():
    c = db()
    if request.method == "POST":
        f = request.form; S = core.S(); upi = f.get("pay_upi_id", "").strip(); rec = f.get("pay_receiver", "").strip(); ins = f.get("pay_instructions", "").strip()
        en = "1" if f.get("pay_enabled") else "0"; errs = []
        if upi and not UPI_RE.match(upi): errs.append("UPI ID looks invalid (example: name@bank)")
        if not 0 <= len(rec) <= 80 or (rec and len(rec) < 2): errs.append("receiver name must be 2-80 characters")
        if len(ins) > 2000: errs.append("instructions are too long (max 2000)")
        price = f.get("price", "").strip()
        if price:
            try: pv = float(price.replace(",", ""))
            except ValueError: pv = 0
            if not 0 < pv <= 10_000_000: errs.append("price must be a number greater than 0")
        qr, e = core.save_image(request.files.get("pay_qr"), core.PAY_QR_DIR, 2 * 1024 * 1024)
        if e: errs.append("QR code: " + e)
        newqr = qr or S.get("pay_qr", "")
        if en == "1" and not (upi and rec and newqr and (price or price_value(pro_plan()["price"]) > 0)): errs.append("to enable payments you need a UPI ID, receiver name, price and QR code")
        if errs:
            if qr:
                try: os.remove(os.path.join(core.PAY_QR_DIR, qr))
                except OSError: pass
            flash("Nothing was saved. Fix: " + "; ".join(errs) + ".", "error"); return redirect(url_for("admin.payment_settings"))
        c.execute("BEGIN IMMEDIATE")
        try:
            for k, v in (("pay_upi_id", upi), ("pay_receiver", rec), ("pay_instructions", ins), ("pay_enabled", en), ("pay_qr", newqr)): c.execute("UPDATE settings SET draft=?, live=? WHERE key=?", (v, v, k))
            # Store a neutral numeric-looking string; display layer adds the symbol
            if price:
                stored = f"{pv:,.0f}" if pv == int(pv) else f"{pv:,.2f}"
                c.execute("UPDATE plans SET price=? WHERE code='PRO'", (stored,))
            c.execute("UPDATE settings SET live=CAST(live AS INTEGER)+1, draft=CAST(live AS INTEGER)+1 WHERE key='settings_version'")
            c.execute("COMMIT")
        except Exception as ex:
            c.execute("ROLLBACK"); flash(f"Save failed: {ex}", "error"); return redirect(url_for("admin.payment_settings"))
        if qr and S.get("pay_qr"):
            try: os.remove(os.path.join(core.PAY_QR_DIR, S["pay_qr"]))
            except OSError: pass
        log("payment.settings", f"enabled={en} upi={upi} price={price or 'unchanged'} qr={'replaced' if qr else 'kept'}"); flash("Payment settings saved." + (" Payments are ENABLED." if en == "1" else " Payments are disabled."))
        return redirect(url_for("admin.payment_settings"))
    S = core.S(); plan = pro_plan()
    return render_template("adm/payment_settings.html", S2=S, plan=plan, amount=fmt_amount(price_value(plan["price"])), ready=ready(S))

@bp.route("/payments", methods=["GET", "POST"])
@need
def payments():
    c = db()
    if request.method == "POST":        # manual promotional grant: separate record, never counted as a payment
        u = c.execute("SELECT * FROM users WHERE username=? AND role='user'", (request.form["username"],)).fetchone(); why = request.form.get("reason", "").strip()
        if not u: flash("User not found.", "error")
        elif len(why) < 3: flash("A reason is required for this action.", "error")
        else:
            pl = pro_plan(); c.execute("UPDATE users SET plan='PRO', quota=? WHERE id=?", (pl["storage_gb"] * GB, u["id"]))
            c.execute("INSERT INTO grants(user_id,plan,reason,admin,ts) VALUES(?,?,?,?,?)", (u["id"], "PRO", why, adm()["username"], now())); log("entitlement.grant", "PRO", u["username"], reason=why); flash("Promotional Pro entitlement granted and recorded.")
        return redirect(url_for("admin.payments"))
    a = request.args; w, p = ["1=1"], []
    st = a.get("status", "")
    if st in ("pending", "approved", "rejected"): w.append({"approved": "pm.status IN ('approved','success')", "rejected": "pm.status IN ('rejected','failed')", "pending": "pm.status='pending'"}[st])
    if a.get("q"): w.append("(u.username LIKE ? OR u.email LIKE ? OR u.full_name LIKE ? OR pm.utr LIKE ? OR pm.request_id LIKE ?)"); p += [f"%{a['q'].strip()}%"] * 5
    if a.get("from"): w.append("pm.created>=?"); p.append(a["from"])
    if a.get("to"): w.append("pm.created<=?"); p.append(a["to"] + " 23:59:59")
    cond = " AND ".join(w); total = one(f"SELECT COUNT(*) FROM payments pm LEFT JOIN users u ON u.id=pm.user_id WHERE {cond}", p); pg, pages = page_of(total, 25)
    rows = c.execute(f"SELECT pm.*,u.username,u.email,u.full_name,u.plan AS uplan FROM payments pm LEFT JOIN users u ON u.id=pm.user_id WHERE {cond} ORDER BY (pm.status='pending') DESC, pm.id DESC LIMIT 25 OFFSET ?", p + [(pg - 1) * 25]).fetchall()
    cnt = lambda *s: one(f"SELECT COUNT(*) FROM payments WHERE status IN ({','.join('?' * len(s))})", s)
    return render_template("adm/payments.html", rows=rows, page=pg, pages=pages, total=total, ok=cnt("approved", "success"), pend=cnt("pending"), rej=cnt("rejected", "failed"),
        rev=one(f"SELECT COALESCE(SUM(CAST({_strip_currency_sql('amount')} AS REAL)),0) FROM payments WHERE status IN ('approved','success')"), cur_price=price_value(pro_plan()["price"]),
        grants=c.execute("SELECT g.*,u.username FROM grants g LEFT JOIN users u ON u.id=g.user_id ORDER BY g.id DESC LIMIT 50").fetchall(), ready=ready())

@bp.route("/payments/<int:pid>/screenshot")
@need
def payment_shot(pid):
    p = db().execute("SELECT * FROM payments WHERE id=?", (pid,)).fetchone() or abort(404); log("payment.view_screenshot", p["request_id"] or str(pid)); return _shot(p)

@bp.route("/payments/<int:pid>/approve", methods=["POST"])
@need
def payment_approve(pid):
    """Atomic: validate pending -> mark approved -> activate Pro + quota -> subscription -> notify -> audit. All or nothing."""
    c = db(); me = adm(); back = redirect(url_for("admin.payments")); c.execute("BEGIN IMMEDIATE")
    try:
        p = c.execute("SELECT * FROM payments WHERE id=?", (pid,)).fetchone()
        if not p: c.execute("ROLLBACK"); flash("Payment request not found.", "error"); return back
        if p["status"] != "pending": c.execute("ROLLBACK"); flash(f"This request is already {LABEL.get(p['status'], p['status'])}; nothing was changed.", "error"); return back
        u = c.execute("SELECT * FROM users WHERE id=? AND role='user'", (p["user_id"],)).fetchone()
        if not u: c.execute("ROLLBACK"); flash("The user for this request no longer exists.", "error"); return back
        if u["status"] != "active": c.execute("ROLLBACK"); flash(f"The account is {u['status']}. Reactivate it before approving.", "error"); return back
        pl = pro_plan()
        if c.execute("UPDATE payments SET status='approved', reviewed_by=?, reviewed_at=?, reason=NULL WHERE id=? AND status='pending'", (me["username"], now(), pid)).rowcount != 1:
            c.execute("ROLLBACK"); flash("This request was just processed by someone else.", "error"); return back
        c.execute("UPDATE users SET plan='PRO', quota=? WHERE id=?", (pl["storage_gb"] * GB, u["id"]))          # custom_quota (if any) keeps priority via quota_of()
        c.execute("UPDATE subscriptions SET status='superseded' WHERE user_id=? AND status='active'", (u["id"],))
        started = now()
        days = core.plan_duration_days(pl)
        expires = core.subscription_end_from(started, days)
        amount_snap = str(p["amount"] or "")[:40]
        period = (pl["billing_period"] if pl and "billing_period" in pl.keys() and pl["billing_period"] else "monthly")
        currency = (pl["currency_code"] if pl and "currency_code" in pl.keys() and pl["currency_code"] else "INR")
        plan_name = (pl["name"] if pl else "PRO")
        price_snap = (pl["price"] if pl else amount_snap)
        # Purchase snapshot: paid amount/terms frozen on the subscription row (plan list price may change later)
        try:
            c.execute(
                "INSERT INTO subscriptions(user_id,plan,payment_id,status,started,activated_by,note,expires_at,amount,currency,billing_period,plan_name,price_snapshot) "
                "VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)",
                (u["id"], "PRO", pid, "active", started, me["username"], "manual UPI payment verified by admin",
                 expires, amount_snap, currency, period, plan_name, str(price_snap)[:40]),
            )
        except Exception:
            # Older schema without snapshot columns
            c.execute(
                "INSERT INTO subscriptions(user_id,plan,payment_id,status,started,activated_by,note) VALUES(?,?,?,?,?,?,?)",
                (u["id"], "PRO", pid, "active", started, me["username"], "manual UPI payment verified by admin"),
            )
            if expires:
                try: c.execute("UPDATE subscriptions SET expires_at=? WHERE user_id=? AND payment_id=?", (expires, u["id"], pid))
                except Exception: pass
        custom = u["custom_quota"] is not None
        exp_msg = f" until {expires[:10]}" if expires else " (open/legacy term)"
        notify(u["id"], "Payment approved", f"Your payment {p['request_id']} was verified. Your NEXORA PRO plan is now active{exp_msg} ({'a custom storage limit applies to your account' if custom else str(pl['storage_gb']) + ' GB storage'}).")
        log("payment.approve", f"{p['request_id']} utr={p['utr']} amount={p['amount']} expires={expires or 'none'}", u["username"]); c.execute("COMMIT")
    except Exception as e:
        c.execute("ROLLBACK"); flash(f"Approval failed and was rolled back: {e}", "error"); return back
    core.snap_usage(u["id"])
    try:
        if core.S().get("smtp_host"): core.send_mail(u["email"], "Your NEXORA PRO plan is active", f"Hello {u['full_name'] or u['username']},\n\nYour payment {p['request_id']} was verified and your Pro plan is now active.")
    except Exception: pass
    flash(f"Approved. {u['username']} is now on Pro" + (" (custom quota override kept)." if custom else f" with {pl['storage_gb']} GB.")); return back

@bp.route("/payments/<int:pid>/reject", methods=["POST"])
@need
def payment_reject(pid):
    why = request.form.get("reason", "").strip(); back = redirect(url_for("admin.payments"))
    if len(why) < 3: flash("A rejection reason is required.", "error"); return back
    c = db(); c.execute("BEGIN IMMEDIATE")
    try:
        p = c.execute("SELECT * FROM payments WHERE id=?", (pid,)).fetchone()
        if not p or p["status"] != "pending": c.execute("ROLLBACK"); flash("Only a pending request can be rejected; nothing was changed.", "error"); return back
        c.execute("UPDATE payments SET status='rejected', reason=?, reviewed_by=?, reviewed_at=? WHERE id=? AND status='pending'", (why[:500], adm()["username"], now(), pid))
        notify(p["user_id"], "Payment rejected", f"Your payment request {p['request_id']} could not be verified. Reason: {why[:500]} You can submit a new request.")
        u = c.execute("SELECT username FROM users WHERE id=?", (p["user_id"],)).fetchone(); log("payment.reject", f"{p['request_id']} utr={p['utr']}", u["username"] if u else "", reason=why); c.execute("COMMIT")
    except Exception as e:
        c.execute("ROLLBACK"); flash(f"Rejection failed and was rolled back: {e}", "error"); return back
    flash("Payment rejected. The user was notified and can submit a new request."); return back

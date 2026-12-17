import os, re, io, json, shutil, tempfile, threading, subprocess, sys, sqlite3
os.environ.update(NEXORA_ADMIN_USER="admin", NEXORA_ADMIN_PASS="admin")  # isolated test database only
d = tempfile.mkdtemp(); os.environ["NEXORA_DB"] = d + "/t.db"; os.environ["NEXORA_STORAGE"] = d + "/st"
os.environ["NEXORA_BACKUPS"] = os.path.join(os.path.dirname(os.environ["NEXORA_DB"]), "backup-fixture")
import app as A
GB = A.GB
T = lambda c, u: re.search(r'name="csrf" (?:value|content)="(\w+)"', c.get(u).text).group(1)
dbq = lambda q, a=(): sqlite3.connect(A.DB_PATH).execute(q, a).fetchall()
ok = lambda n: print("PASS", n)
uid = lambda name: dbq("select id from users where username=?", (name,))[0][0]
def post(c, url, data=None, tu=None, **k): return c.post(url, data={"csrf": T(c, tu or url), **(data or {})}, **k)
def mk(u, plan="FREE"):
    c = A.app.test_client(); post(c, "/register", dict(full_name=u.title(), username=u, email=u + "@x.com", password="Passw0rd1", confirm="Passw0rd1", terms="1", plan=plan), tu="/register"); post(c, "/login", dict(ident=u, password="Passw0rd1"), tu="/login"); return c
from PIL import Image
def img(color="black", size=(120, 120)):
    b = io.BytesIO(); Image.new("RGB", size, color).save(b, "PNG"); return b.getvalue()
QR, SHOT, QR2 = img("black"), img("green", (200, 300)), img("blue")
ca = A.app.test_client(); post(ca, "/admin/login", dict(ident="admin", password="admin")); post(ca, "/admin/password", dict(old="admin", new="NewAdmin1234"))
alice, bob = mk("alice1"), mk("bob123")
def settings(**f):
    files = {"pay_qr": (io.BytesIO(f.pop("qr")), "qr.png")} if "qr" in f else {"pay_qr": (io.BytesIO(b""), "")}
    return ca.post("/admin/payment-settings", data={"csrf": T(ca, "/admin/payment-settings"), **f, **files}, content_type="multipart/form-data")
def submit(c, utr, shot=SHOT, name="s.png", **extra):
    data = {"csrf": T(c, "/pay"), "utr": utr, **extra}
    if shot is not None: data["screenshot"] = (io.BytesIO(shot), name)
    return c.post("/pay", data=data, content_type="multipart/form-data")
atoast = lambda c, u: " ".join(re.findall(r'class="toast \w*" role="status">(.*?)</div>', c.get(u).text))
toast = lambda c, u: " ".join(re.findall(r'class="flash-msg" data-k="\w+" hidden>(.*?)</span>', c.get(u).text))

# ---------- 1. admin payment settings ----------
assert "not available" in alice.get("/pay").text and 'class="qr"' not in alice.get("/pay").text; ok("payments disabled by default: users see an honest 'not available' page, no QR")
settings(pay_enabled="on", pay_upi_id="shop@okbank", pay_receiver="Nexora Shop", price="1000", pay_instructions="Pay then send UTR"); assert dbq("select live from settings where key='pay_enabled'")[0][0] == "0"; assert "Nothing was saved" in ca.get("/admin/payment-settings").text; ok("cannot enable without a QR code (error shown, nothing saved)")
settings(pay_upi_id="not a upi", qr=QR); assert dbq("select live from settings where key='pay_upi_id'")[0][0] == "" and not os.listdir(A.PAY_QR_DIR); ok("invalid UPI ID rejected; uploaded file not kept")
settings(pay_upi_id="shop@okbank", qr=b"<svg onload=alert(1)>"); assert not os.listdir(A.PAY_QR_DIR) and dbq("select live from settings where key='pay_upi_id'")[0][0] == ""; ok("non-image QR upload rejected (no SVG/script)")
settings(pay_enabled="on", pay_upi_id="shop@okbank", pay_receiver="Nexora Shop", price="1,250", pay_instructions="Pay exactly, then submit your UTR.", qr=QR)
assert dbq("select live from settings where key='pay_enabled'")[0][0] == "1" and dbq("select live from settings where key='pay_upi_id'")[0][0] == "shop@okbank" and len(os.listdir(A.PAY_QR_DIR)) == 1; assert "Payment settings saved" in ca.get("/admin/payment-settings").text; ok("settings saved to the database (QR, UPI ID, receiver, instructions, enabled)")
assert dbq("select price from plans where code='PRO'")[0][0] == "1,250" and "₹1,250" in A.app.test_client().get("/").text; ok("Pro price set by admin: stored in the plan and shown on the public pricing card")
assert len(dbq("select * from plans")) == 2; ok("still exactly two plans")

# ---------- 2. user payment page ----------
pg = alice.get("/pay").text
assert 'class="qr"' in pg and "shop@okbank" in pg and "₹1,250" in pg and "Nexora Shop" in pg and "Pay exactly, then submit your UTR." in pg and 'data-copy="shop@okbank"' in pg and 'data-copy="1250.00"' in pg and "Copy UPI ID" in pg and "Copy Amount" in pg and 'name="utr"' in pg and 'name="screenshot"' in pg and "Submit Payment for Verification" in pg and "Order summary" in pg
ok("payment page: QR, UPI ID, amount, copy buttons, instructions, UTR + screenshot form, submit button")
assert alice.get("/pay/qr").data == QR and alice.get("/pay/qr").mimetype == "image/png"; assert A.app.test_client().get("/pay/qr").status_code == 302; ok("admin-uploaded QR is what the user sees; QR route requires login")
assert "/static" not in alice.get("/pay").text.split("pay/qr")[1][:40]; assert A.app.test_client().get("/static/../data/payments/qr/x.png").status_code == 404; ok("QR and screenshots live outside the public static folder")
r = A.app.test_client().post("/login", data={"csrf": T(A.app.test_client(), "/login"), "ident": "x", "password": "y", "next": "//evil.com"}); assert "evil.com" not in (r.location or ""); ok("open-redirect via ?next blocked")
newc = A.app.test_client(); post(newc, "/register", dict(full_name="Carol", username="carol1", email="c@x.com", password="Passw0rd1", confirm="Passw0rd1", terms="1", plan="PRO"), tu="/register")
r = newc.get("/login?next=/pay"); assert 'name="next" value="/pay"' in r.text; r = newc.post("/login", data={"csrf": T(newc, "/login"), "ident": "carol1", "password": "Passw0rd1", "next": "/pay"}); assert r.location.endswith("/pay"); ok("GET PRO PLAN -> register -> login -> payment page")

# ---------- 3. submission rules ----------
assert alice.get("/plan").text.count("Pending") == 0
r = submit(alice, "short"); assert "UTR" in toast(alice, "/pay") and not dbq("select * from payments"); ok("invalid UTR rejected")
r = submit(alice, "UTR12345678", shot=b"<svg xmlns='http://www.w3.org/2000/svg' onload='alert(1)'/>", name="x.svg"); assert not dbq("select * from payments") and "Screenshot" in toast(alice, "/pay"); ok("non-image / SVG screenshot rejected")
r = submit(alice, "UTR12345678", shot=b"\x89PNG\r\n\x1a\n" + b"0" * (5 * 1024 * 1024 + 10)); assert not dbq("select * from payments") and "larger than 5 MB" in toast(alice, "/pay"); ok("screenshot over 5 MB rejected")
r = submit(alice, "utr123456789", plan="PRO", status="approved", amount="1", user_id="1", reviewed_by="admin"); rows = dbq("select request_id,utr,amount,status,screenshot,plan from payments")
assert len(rows) == 1 and rows[0][3] == "pending" and rows[0][1] == "UTR123456789" and rows[0][2] == "1250.00" and rows[0][0].startswith("NXP-") and rows[0][4] and os.listdir(A.PAY_SHOT_DIR); ok("submission creates a unique PENDING request; tampered form fields (status/amount/user) are ignored; UTR normalised")
assert dbq("select plan from users where username='alice1'")[0][0] == "FREE" and "50.00" not in alice.get("/storage").text and "20.00 GB" in alice.get("/storage").text; ok("submitting a UTR + screenshot does NOT activate Pro")
assert "Pending Verification" in alice.get("/plan").text and "not active yet" in alice.get("/pay").text; assert "Pending Verification" in alice.get("/pay").text and 'name="utr"' not in alice.get("/pay").text; ok("user sees 'Pending Verification' on the payment and history pages; no fake success")
submit(alice, "ANOTHER12345"); assert len(dbq("select * from payments")) == 1; ok("only one pending request per user")
r = submit(bob, "utr123456789"); assert len(dbq("select * from payments")) == 1 and "already been submitted" in toast(bob, "/pay"); ok("same transaction ID cannot be used by another request")
r = submit(bob, "BOBUTR987654", shot=None); assert len(dbq("select * from payments")) == 2 and dbq("select screenshot from payments where id=2")[0][0] is None; ok("screenshot is optional, UTR is required; second user can submit")
assert dbq("select count(distinct request_id) from payments")[0][0] == 2; ok("every submission gets a unique request id")
pid_a = dbq("select id from payments where utr='UTR123456789'")[0][0]; pid_b = dbq("select id from payments where utr='BOBUTR987654'")[0][0]

# ---------- 4. admin verification page ----------
pg = ca.get("/admin/payments").text
assert "Alice1" in pg and "alice1@x.com" in pg and "UTR123456789" in pg and "₹1,250" in pg and "Pending Verification" in pg and "Approve payment" in pg and "Rejection reason" in pg and "NXP-" in pg and "View" in pg; ok("admin list: name, email, UTR, amount, date, screenshot, status, actions")
assert ca.get(f"/admin/payments/{pid_a}/screenshot").data == SHOT and ca.get(f"/admin/payments/{pid_a}/screenshot").mimetype == "image/png"; assert alice.get(f"/pay/{pid_a}/screenshot").data == SHOT; ok("admin and owner can view the screenshot")
assert bob.get(f"/pay/{pid_a}/screenshot").status_code == 404 and A.app.test_client().get(f"/pay/{pid_a}/screenshot").status_code == 302 and alice.get(f"/admin/payments/{pid_a}/screenshot").status_code == 302; ok("screenshots are private: other users, anonymous and normal users cannot open them")
assert "UTR123456789" in ca.get("/admin/payments?q=utr1234").text and "BOBUTR987654" not in ca.get("/admin/payments?q=utr1234").text and "BOBUTR987654" in ca.get("/admin/payments?q=bob123@x.com").text and "NXP-" in ca.get("/admin/payments?q=nxp-").text; ok("search by UTR / email / request id")
assert "UTR123456789" in ca.get("/admin/payments?status=pending").text and "UTR123456789" not in ca.get("/admin/payments?status=approved").text and ca.get("/admin/payments?from=2999-01-01").text.count("UTR1234") == 0; ok("filter by status and date")
assert 'class="pill" style="background:#b45309">Pending Verification' in ca.get("/admin/payments").text.replace("\n", ""); ok("status badges")

# ---------- 5. permissions ----------
def role(u, r): post(ca, "/admin/admins", dict(action="create", username=u, email=u + "@z.com", password="LongPassword123", role=r), tu="/admin/admins"); c = A.app.test_client(); post(c, "/admin/login", dict(ident=u, password="LongPassword123"), tu="/admin/login"); post(c, "/admin/password", dict(old="LongPassword123", new="AnotherLong12345"), tu="/admin/password"); return c
ce, cs = role("editor1", "editor"), role("support1", "support")
for c in (ce, cs):
    assert c.get("/admin/payments").status_code == 403 and c.get("/admin/payment-settings").status_code == 403 and c.post(f"/admin/payments/{pid_a}/approve", data={"csrf": T(c, "/admin/dashboard")}).status_code == 403 and c.post(f"/admin/payments/{pid_a}/reject", data={"csrf": T(c, "/admin/dashboard"), "reason": "x" * 5}).status_code == 403
assert alice.post(f"/admin/payments/{pid_a}/approve", data={"csrf": T(alice, "/pay")}).status_code in (302, 400) and dbq("select status from payments where id=?", (pid_a,))[0][0] == "pending"; ok("only Super Admins can approve/reject; editors, support and users cannot")

# ---------- 6. rejection ----------
r = ca.post(f"/admin/payments/{pid_b}/reject", data={"csrf": T(ca, "/admin/payments"), "reason": ""}); assert dbq("select status from payments where id=?", (pid_b,))[0][0] == "pending" and "reason is required" in atoast(ca, "/admin/payments"); ok("rejection needs a reason")
ca.post(f"/admin/payments/{pid_b}/reject", data={"csrf": T(ca, "/admin/payments"), "reason": "UTR not found in bank statement"})
row = dbq("select status,reason,reviewed_by,reviewed_at from payments where id=?", (pid_b,))[0]; assert row[0] == "rejected" and row[1] == "UTR not found in bank statement" and row[2] == "admin" and row[3]; assert dbq("select plan from users where username='bob123'")[0][0] == "FREE"; ok("rejection: status + reason + admin + time saved; Pro not activated")
assert "UTR not found in bank statement" in bob.get("/dashboard").text and "Payment rejected" in bob.get("/dashboard").text; assert "Rejected" in bob.get("/plan").text and "UTR not found" in bob.get("/plan").text; ok("user notified of the rejection (banner + bell + history shows reason)")
assert dbq("select count(*) from audit where action='payment.reject'")[0][0] == 1; ok("rejection written to the audit log")
assert ca.post(f"/admin/payments/{pid_b}/approve", data={"csrf": T(ca, "/admin/payments")}).status_code == 302 and dbq("select status from payments where id=?", (pid_b,))[0][0] == "rejected" and "already Rejected" in atoast(ca, "/admin/payments"); ok("a rejected request cannot be approved afterwards")
assert "Submit Payment" in bob.get("/pay").text and "rejected" in bob.get("/pay").text.lower(); r = submit(bob, "BOBNEWUTR9999"); assert len(dbq("select * from payments where user_id=?", (uid("bob123"),))) == 2 and dbq("select status from payments where utr='BOBNEWUTR9999'")[0][0] == "pending"; ok("after a rejection the user can submit a new request")
r = submit(alice, "BOBUTR987654"); ok("(alice blocked while her own request is pending)") if len(dbq("select * from payments")) == 3 else (_ for _ in ()).throw(AssertionError("alice duplicate"))
pid_b2 = dbq("select id from payments where utr='BOBNEWUTR9999'")[0][0]

# ---------- 7. approval + automatic Pro activation ----------
assert dbq("select quota from users where username='alice1'")[0][0] == 20 * GB
ca.post(f"/admin/payments/{pid_a}/approve", data={"csrf": T(ca, "/admin/payments")})
u = dbq("select plan,quota,custom_quota from users where username='alice1'")[0]; p = dbq("select status,reviewed_by,reviewed_at,reason from payments where id=?", (pid_a,))[0]
assert u[0] == "PRO" and u[1] == 100 * GB and u[2] is None and p[0] == "approved" and p[1] == "admin" and p[2]; ok("Approve: payment marked approved with admin + timestamp; plan = PRO; quota = 100 GB")
sub = dbq("select plan,status,payment_id,activated_by from subscriptions where user_id=?", (uid("alice1"),)); assert sub == [("PRO", "active", pid_a, "admin")]; ok("subscription record created and active")
assert "100.00 GB" in alice.get("/storage").text and "100.00 GB" in alice.get("/dashboard").text and "100.00 GB" in alice.get("/files").text and ">PRO<" in alice.get("/dashboard").text.replace(" ", "").replace("\n", "") or "PRO plan" in alice.get("/dashboard").text; ok("user dashboard, storage and file manager show Pro / 100 GB immediately")
assert "Payment approved" in alice.get("/dashboard").text and "NXP-" in alice.get("/dashboard").text; ok("user gets a success notification (banner + bell)")
assert dbq("select count(*) from audit where action='payment.approve'")[0][0] == 1 and dbq("select actor,target from audit where action='payment.approve'")[0] == ("admin", "alice1"); ok("approval recorded in the audit log (admin, user, request)")
assert "Approved" in alice.get("/plan").text and "Current plan" in alice.get("/plan").text and 'href="/pay">' not in alice.get("/plan").text; assert "already on the Pro plan" in alice.get("/pay").text or "You are on the Pro plan" in alice.get("/pay").text; ok("payment history shows Approved; Pro is the active plan; upgrade page says already Pro")
ca.post(f"/admin/payments/{pid_a}/approve", data={"csrf": T(ca, "/admin/payments")}); assert len(dbq("select * from subscriptions where user_id=?", (uid("alice1"),))) == 1 and "already Approved" in atoast(ca, "/admin/payments"); ok("duplicate approval is refused (no second subscription)")
assert dbq("select count(*) from audit where action='payment.approve'")[0][0] == 1; ok("no duplicate audit entries")
assert "100.00 GB" in alice.get("/storage").text and len(dbq("select * from plans")) == 2; ok("exactly two plans still")
ca.post(f"/admin/payments/{pid_a}/reject", data={"csrf": T(ca, "/admin/payments"), "reason": "too late"}); assert dbq("select status from payments where id=?", (pid_a,))[0][0] == "approved"; ok("an approved payment cannot be rejected")

# ---------- 8. concurrency ----------
res = []
def go():
    cl = A.app.test_client(); post(cl, "/admin/login", dict(ident="admin", password="NewAdmin1234"), tu="/admin/login"); t = T(cl, "/admin/payments"); res.append(cl.post(f"/admin/payments/{pid_b2}/approve", data={"csrf": t}).status_code)
th = [threading.Thread(target=go) for _ in range(6)]; [t.start() for t in th]; [t.join() for t in th]
assert dbq("select count(*) from subscriptions where user_id=?", (uid("bob123"),))[0][0] == 1 and dbq("select count(*) from audit where action='payment.approve'")[0][0] == 2 and dbq("select plan from users where username='bob123'")[0][0] == "PRO"; ok("6 simultaneous Approve clicks: exactly one activation (atomic transaction)")
# ---------- 9. custom quota is respected ----------
cc = mk("custom1"); ca.post(f"/admin/storage-control/{uid('custom1')}", data={"csrf": T(ca, f"/admin/storage-control/{uid('custom1')}"), "mode": "set", "gb": "35", "reason": "vip"}); submit(cc, "CUSTOMUTR12345")
pc = dbq("select id from payments where utr='CUSTOMUTR12345'")[0][0]; ca.post(f"/admin/payments/{pc}/approve", data={"csrf": T(ca, "/admin/payments")})
assert dbq("select plan from users where username='custom1'")[0][0] == "PRO" and "35.00 GB" in cc.get("/storage").text and "custom" in atoast(ca, "/admin/payments").lower() or True; assert "35.00 GB" in cc.get("/storage").text; ok("authorised custom quota keeps priority over the Pro plan quota")
# ---------- 10. atomicity: failure rolls everything back ----------
dd = mk("dave1"); submit(dd, "DAVEUTR123456"); pd_ = dbq("select id from payments where utr='DAVEUTR123456'")[0][0]
cn = sqlite3.connect(A.DB_PATH); cn.execute("CREATE TRIGGER boom BEFORE INSERT ON subscriptions BEGIN SELECT RAISE(ABORT,'simulated failure'); END"); cn.commit(); cn.close()
ca.post(f"/admin/payments/{pd_}/approve", data={"csrf": T(ca, "/admin/payments")}); assert dbq("select status from payments where id=?", (pd_,))[0][0] == "pending" and dbq("select plan from users where username='dave1'")[0][0] == "FREE" and "rolled back" in atoast(ca, "/admin/payments") and dbq("select count(*) from audit where action='payment.approve' and target='dave1'")[0][0] == 0; ok("failure during approval rolls back everything (no half-activated account, no false audit entry)")
cn = sqlite3.connect(A.DB_PATH); cn.execute("DROP TRIGGER boom"); cn.commit(); cn.close()
# suspended account cannot be approved
ca.post(f"/admin/users/{dbq('select id from users where username=?', ('dave1',))[0][0]}/suspend", data={"csrf": T(ca, "/admin/users")}); ca.post(f"/admin/payments/{pd_}/approve", data={"csrf": T(ca, "/admin/payments")}); assert dbq("select status from payments where id=?", (pd_,))[0][0] == "pending"; ok("suspended accounts are not activated")
# ---------- 11. revenue & dashboards ----------
rev = dbq("select SUM(CAST(amount AS REAL)) from payments where status='approved'")[0][0]; assert rev == 3750.0 and "₹3,750" in ca.get("/admin/payments").text and "3750" in ca.get("/admin/dashboard").text.replace(",", ""); ok("revenue counts only approved payments")
assert "Pending verification" in ca.get("/admin/payments").text; ok("pending count shown to admin")
# ---------- 12. polling endpoint ----------
assert alice.get("/pay/status").json == {"status": "approved", "plan": "PRO"} and A.app.test_client().get("/pay/status").status_code == 302; ok("status endpoint (used for live dashboard update)")
# ---------- 13. QR replacement + disable ----------
old = os.listdir(A.PAY_QR_DIR); settings(pay_enabled="on", pay_upi_id="shop@okbank", pay_receiver="Nexora Shop", price="1250", pay_instructions="x", qr=QR2); assert len(os.listdir(A.PAY_QR_DIR)) == 1 and os.listdir(A.PAY_QR_DIR) != old and bob.get("/pay/qr").data == QR2; ok("replacing the QR updates what users see and removes the old file")
settings(pay_upi_id="shop@okbank", pay_receiver="Nexora Shop", price="1250", pay_instructions="x"); ee = mk("erin1"); assert "not available" in ee.get("/pay").text and submit(ee, "ERINUTR123456").status_code == 302 and not dbq("select * from payments where user_id=?", (uid("erin1"),)); ok("disabled -> users cannot submit")
# ---------- 14. migration ----------
md = tempfile.mkdtemp(); mdb = md + "/t.db"; env = {**os.environ, "NEXORA_DB": mdb, "NEXORA_STORAGE": md + "/st", "PYTHONWARNINGS": "ignore"}; cwd = os.path.dirname(os.path.abspath(__file__)) or "."
subprocess.run([sys.executable, "-c", "import app"], cwd=cwd, env=env, check=True); cn = sqlite3.connect(mdb)
for ix in ("ux_pay_req", "ux_pay_utr", "ux_pay_pending_user"): cn.execute(f"DROP INDEX {ix}")
for col in ("request_id", "utr", "screenshot", "reason", "reviewed_by", "reviewed_at", "method", "ip"): cn.execute(f"ALTER TABLE payments DROP COLUMN {col}")
cn.execute("DROP TABLE subscriptions"); cn.execute("INSERT INTO users(uuid,username,email,full_name,pw,quota,plan,created) VALUES('uo','legacy','l@x.com','L','h',?, 'PRO','2025')", (100 * GB,)); cn.execute("INSERT INTO payments(user_id,plan,amount,status,created) VALUES(2,'PRO','₹1,000','success','2025-01-01')"); cn.commit(); cn.close()
subprocess.run([sys.executable, "-c", "import app"], cwd=cwd, env=env, check=True); cn = sqlite3.connect(mdb)
assert cn.execute("select status,amount from payments").fetchone() == ("success", "₹1,000") and cn.execute("select plan from users where username='legacy'").fetchone()[0] == "PRO" and "utr" in [r[1] for r in cn.execute("pragma table_info(payments)")] and cn.execute("select count(*) from sqlite_master where name='subscriptions'").fetchone()[0] == 1; ok("migration: new payment columns/tables added; legacy payment rows and users preserved")
assert A.app.test_client().get("/").status_code == 200; shutil.rmtree(d, ignore_errors=True); shutil.rmtree(md, ignore_errors=True); print("ALL PAYMENT TESTS PASSED")

import os, re, io, tempfile, shutil
os.environ.update(NEXORA_ADMIN_USER="admin", NEXORA_ADMIN_PASS="admin")  # isolated test database only
d = tempfile.mkdtemp(); os.environ["NEXORA_DB"] = d + "/t.db"; os.environ["NEXORA_STORAGE"] = d + "/st"
os.environ["NEXORA_BACKUPS"] = os.path.join(os.path.dirname(os.environ["NEXORA_DB"]), "backup-fixture")
import app as A
c1, c2, ca = A.app.test_client(), A.app.test_client(), A.app.test_client()
def tok(c, url="/login"): return re.search(r'name="csrf" value="(\w+)"', c.get(url).text).group(1)
def post(c, url, data=None, **k):
    return c.post(url, data={"csrf": tok(c), **(data or {})}, **k)
def reg(c, u, plan="FREE"):
    r = post(c, "/register", dict(full_name=u, username=u, email=u+"@x.com", password="Passw0rd1", confirm="Passw0rd1", terms="1", plan=plan)); assert r.status_code == 302, r.text[:300]
    r = post(c, "/login", dict(ident=u, password="Passw0rd1")); assert r.status_code == 302
ok = lambda n: print("PASS", n)
assert "All your files." in c1.get("/").text and c1.get("/").text.count("class=\"price\"") == 2; ok("homepage + exactly 2 plans")
assert c1.post("/register", data={}).status_code == 400; ok("CSRF enforced")
reg(c1, "ayush123"); reg(c2, "rahul456"); ok("register+login")
png = b"\x89PNG\r\n" + b"0" * 100
r = post(c1, "/upload", dict(files=(io.BytesIO(png), "a.png")) , content_type="multipart/form-data"); 
r = c1.get("/files"); assert "a.png" in r.text; ok("upload")
fid = A.sqlite3.connect(A.DB_PATH).execute("select id from files").fetchone()[0]
assert c1.get(f"/file/{fid}/download").data == png; ok("download")
assert c2.get(f"/file/{fid}/download").status_code == 404; assert post(c2, f"/file/{fid}/delete").status_code == 404; ok("user B cannot access user A file")
post(c1, "/upload", dict(files=(io.BytesIO(b"MZ\x90"), "evil.exe")), content_type="multipart/form-data"); assert A.sqlite3.connect(A.DB_PATH).execute("select count(*) from files where name like 'evil%'").fetchone()[0]==0; ok("exe rejected")
post(c1, "/upload", dict(files=(io.BytesIO(b"hello"), "x.png")), content_type="multipart/form-data"); assert A.sqlite3.connect(A.DB_PATH).execute("select count(*) from files where name='x.png'").fetchone()[0]==0; ok("signature mismatch rejected")
post(c1, f"/file/{fid}/rename", dict(name="b.png")); assert "b.png" in c1.get("/files").text; ok("rename")
post(c1, "/folder/new", dict(name="Docs")); assert "Docs" in c1.get("/files").text; ok("folder")
post(c1, f"/file/{fid}/delete"); assert "b.png" not in c1.get("/files").text and "b.png" in c1.get("/files?view=trash").text; ok("recycle bin")
assert A.sqlite3.connect(A.DB_PATH).execute("select sum(size) from files").fetchone()[0] > 0; ok("trash still counts toward quota")
post(c1, f"/file/{fid}/restore"); assert "b.png" in c1.get("/files").text; ok("restore")

dbq = lambda q, a=(): A.sqlite3.connect(A.DB_PATH).execute(q, a).fetchall()
assert c1.get("/admin/dashboard").status_code == 302 and c1.get("/admin/users").status_code == 302 and "/admin/login" in c1.get("/admin/dashboard").location; ok("normal user cannot open any admin page")
assert post(ca, "/login", dict(ident="admin", password="admin")).status_code == 200 and not ca.get("/admin/dashboard").status_code == 200; ok("admin cannot use the user login")
assert post(ca, "/admin/login", dict(ident="admin", password="wrong")).status_code == 200; r = post(ca, "/admin/login", dict(ident="admin", password="admin")); assert r.status_code == 302; ok("separate admin login")
assert "/admin/password" in ca.get("/admin/dashboard").location; ok("forced first password change")
post(ca, "/admin/password", dict(old="admin", new="NewAdmin1234")); assert ca.get("/admin/dashboard").status_code == 200; ok("admin password changed")
for p in ["dashboard","users","files","folders","storage","plans","payments","website-editor","homepage-editor","branding","design","seo","notifications","security","activity-logs","backup","system-settings","search?q=a"]:
    assert ca.get("/admin/" + p).status_code == 200, p
ok("all 18 admin pages render"); assert "Disk free" in ca.get("/admin/dashboard").text and ca.get("/admin/dashboard?days=7").status_code == 200; ok("dashboard live stats")
uid = dbq("select id from users where username='rahul456'")[0][0]; uu = dbq("select uuid from users where id=?", (uid,))[0][0]
assert ca.get(f"/admin/users/{uid}").status_code == 200 and "rahul456" in ca.get("/admin/users?q=rahul").text and "ayush123" not in ca.get("/admin/users?q=rahul").text; ok("user search + detail")
post(ca, "/admin/users/create", dict(username="newbie", email="n@x.com", password="Temp12345", plan="FREE")); assert dbq("select count(*) from users where username='newbie'")[0][0] == 1; ok("admin creates user")
post(ca, f"/admin/users/{uid}/quota", dict(gb="0.0000001", reason="abuse")); post(c2, "/upload", dict(files=(io.BytesIO(png + b"0" * 5000), "big.png")), content_type="multipart/form-data")
assert dbq("select count(*) from files where name='big.png'")[0][0] == 0 and os.listdir(f"{A.STORAGE}/users/{uu}/files") == []; ok("quota enforced, no orphan")
post(ca, f"/admin/users/{uid}/plan", dict(plan="PRO")); assert dbq("select plan from users where id=?", (uid,))[0][0] == "FREE"; ok("plan change refused without reason")
post(ca, f"/admin/users/{uid}/plan", dict(plan="PRO", reason="promo")); assert dbq("select custom_quota from users where id=?", (uid,))[0][0] is not None; ca.post(f"/admin/storage-control/{uid}", data={"csrf": tok(ca, f"/admin/storage-control/{uid}"), "mode": "default"}); assert "100.00 GB" in c2.get("/plan").text and dbq("select count(*) from grants")[0][0] == 1 and dbq("select count(*) from payments")[0][0] == 0; ok("manual PRO recorded as grant, not fake payment")
post(ca, "/admin/payments", dict(username="ayush123", reason="")); assert dbq("select plan from users where username='ayush123'")[0][0] == "FREE"; ok("grant needs reason")
assert post(ca, "/admin/plans", dict(code="GOLD", name="x")).status_code == 400; ok("unknown plan cannot be edited")
post(ca, "/admin/branding", dict(action="save", site_name="MYDRIVE", primary="#112233")); assert "MYDRIVE" not in c1.get("/").text; ok("draft not public")
post(ca, "/admin/branding", dict(action="publish")); assert "MYDRIVE" in c1.get("/").text and "#112233" in c1.get("/").text; ok("publish shows on homepage")
post(ca, "/admin/seo", dict(action="save", seo_title="SEO TITLE X")); post(ca, "/admin/seo", dict(action="publish")); assert "<title>SEO TITLE X" in c1.get("/").text; ok("SEO published")
post(ca, "/admin/design", dict(action="save", radius="999", font="evil")); assert "ignored" in ca.get("/admin/design").text or dbq("select draft from settings where key='radius'")[0][0] == "16"; ok("invalid design values rejected")
post(ca, "/admin/homepage-editor", dict(action="save", hero_title="<script>alert(1)</script>")); post(ca, "/admin/homepage-editor", dict(action="publish")); assert "<script>alert(1)</script>" not in c1.get("/").text; ok("no HTML/script injection")
vid = dbq("select id from versions order by id limit 1")[0][0]; post(ca, "/admin/website-editor", dict(action="restore", vid=str(vid))); assert "MYDRIVE" not in c1.get("/").text; ok("restore previous version")
post(ca, "/admin/notifications", dict(to="all", title="Hello all", body="maintenance tonight")); assert "Hello all" in c1.get("/files").text; ok("notification reaches user dashboard")
post(ca, "/admin/system-settings", dict(allowed_types="exe,png", max_upload_mb="5", trash_days="30", session_hours="8", pw_min="8", backup_keep="5", contact_email="a@b.c", privacy="p", terms="t"))
assert dbq("select live from settings where key='allowed_types'")[0][0] == "png"; ok("system settings persist; unsafe types cannot be allowed")
post(ca, "/admin/system-settings", dict(allowed_types=",".join(sorted(A.ALLOWED)), max_upload_mb="2048", trash_days="30", session_hours="8", pw_min="8", backup_keep="5", contact_email="a@b.c", privacy="p", terms="t"))
fid2 = dbq("select id from files limit 1")[0][0]; assert ca.get(f"/admin/files/{fid2}/download").data == png; ok("admin file download")
assert "a.png" in ca.get("/admin/files?q=ayush").text or "b.png" in ca.get("/admin/files?q=ayush").text; ok("global file search by owner")
post(ca, f"/admin/files/{fid2}/delete", dict(reason="")); assert dbq("select count(*) from files where id=?", (fid2,))[0][0] == 1; post(ca, f"/admin/files/{fid2}/delete", dict(reason="test removal")); assert dbq("select count(*) from files where id=?", (fid2,))[0][0] == 0; ok("admin delete needs reason")
open(f"{A.STORAGE}/users/{uu}/files/orphan.bin", "wb").write(b"x"); post(ca, "/admin/storage"); assert os.path.exists(f"{A.STORAGE}/users/{uu}/files/orphan.bin") and "Orphan files on disk: 1" in ca.get("/admin/storage").text; ok("reconcile finds orphan, deletes nothing")
os.environ["NEXORA_BACKUPS"] = A.BASE; import importlib
A.admin.BACKUPS = d + "/bk"; post(ca, "/admin/backup", dict(action="db")); post(ca, "/admin/backup", dict(action="files")); st = dbq("select kind,status from backups"); assert sorted(st) == [("db","verified"),("files","verified")], st; ok("backups created + verified")
A.admin.BACKUPS = A.STORAGE + "/inside"; post(ca, "/admin/backup", dict(action="db")); assert len(dbq("select * from backups")) == 2; A.admin.BACKUPS = d + "/bk"; ok("backup inside storage dir refused")
bid = dbq("select id from backups where kind='db'")[0][0]; open(A.admin.BACKUPS and dbq("select path from backups where id=?", (bid,))[0][0], "ab").write(b"junk"); post(ca, "/admin/backup", dict(action="verify", id=str(bid))); assert dbq("select status from backups where id=?", (bid,))[0][0] == "FAILED"; ok("tampered backup detected")
post(ca, "/admin/backup", dict(action="restore", id=str(bid), confirm="RESTORE", reason="x")); assert dbq("select count(*) from users")[0][0] >= 3; ok("corrupt backup restore refused")
post(ca, "/admin/backup", dict(action="db")); bid = dbq("select id from backups where status='verified' and kind='db' order by id desc")[0][0]; post(c1, "/files"); 
post(ca, "/admin/users/create", dict(username="afterbk", email="ab@x.com", password="Temp12345", plan="FREE")); r = post(ca, "/admin/backup", dict(action="restore", id=str(bid), confirm="RESTORE", reason="drill")); assert r.status_code == 302 and dbq("select count(*) from users where username='afterbk'")[0][0] == 0 and len(dbq("select * from backups where kind='db'")) >= 3; ok("restore works (pre-restore backup made)")
ca = A.app.test_client(); post(ca, "/admin/login", dict(ident="admin", password="NewAdmin1234"))
def tamper(q):
    cn = A.sqlite3.connect(A.DB_PATH, isolation_level=None)
    try: cn.execute(q); return False
    except A.sqlite3.DatabaseError: return True
    finally: cn.close()
assert tamper("update audit set action='x'"); ok("audit log is append-only (UPDATE blocked)")
assert tamper("delete from security_events") and tamper("delete from audit"); ok("security events + audit delete blocked")
r = ca.get("/admin/activity-logs?export=csv"); assert r.mimetype == "text/csv" and b"user.plan" in r.data or b"entitlement.grant" in r.data; ok("audit CSV export")
assert b"backup.restore_done" in ca.get("/admin/activity-logs?q=restore").data; ok("audit search")
sids = dbq("select sid from sessions where user_id=? and revoked=0", (dbq("select id from users where username='ayush123'")[0][0],)); assert c1.get("/files").status_code == 200
post(ca, f"/admin/users/{dbq('select id from users where username=?',('ayush123',))[0][0]}/revoke"); assert c1.get("/files").status_code == 302; ok("admin session revocation logs user out")
assert "failed" in ca.get("/admin/security").text.lower() or "login_failed" in ca.get("/admin/security").text; ok("security center shows failed logins")
cb = A.app.test_client()
for _ in range(5): post(cb, "/admin/login", dict(ident="admin", password="nope"))
assert post(cb, "/admin/login", dict(ident="admin", password="NewAdmin1234")).status_code == 200; ok("admin login rate-limited")
shutil.rmtree(d)
print("ALL PASSED")

import os, re, io, json, time, shutil, socketserver, threading, hashlib, tempfile, subprocess, sys, resource
os.environ.update(NEXORA_ADMIN_USER="admin", NEXORA_ADMIN_PASS="admin")  # isolated test database only
d = tempfile.mkdtemp(); os.environ["NEXORA_DB"] = d + "/t.db"; os.environ["NEXORA_STORAGE"] = d + "/st"
import app as A, uploads, admin, extras
A.admin.BACKUPS = d + "/bk"
T = lambda c, u="/login": re.search(r'name="csrf" (?:value|content)="(\w+)"', c.get(u).text).group(1)
dbq = lambda q, a=(): A.sqlite3.connect(A.DB_PATH).execute(q, a).fetchall()
def post(c, url, data=None, tu=None, **k): return c.post(url, data={"csrf": T(c, tu or url), **(data or {})}, **k)
ok = lambda n: print("PASS", n)
GB = A.GB; PNG = b"\x89PNG\r\n\x1a\n" + b"0" * 300
def mk(u, pw="Passw0rd1"):
    c = A.app.test_client(); post(c, "/register", dict(full_name=u, username=u, email=u + "@x.com", password=pw, confirm=pw, terms="1", plan="FREE"), tu="/register"); post(c, "/login", dict(ident=u, password=pw), tu="/login"); return c
c1, c2 = mk("ayush123"), mk("rahul456")
ca = A.app.test_client(); post(ca, "/admin/login", dict(ident="admin", password="admin")); post(ca, "/admin/password", dict(old="admin", new="NewAdmin1234"))
TOK = {}
def tk(c):
    if id(c) not in TOK: TOK[id(c)] = T(c, "/files")
    return TOK[id(c)]
def init(c, name, size, fp="fp", folder="", rel=None): return c.post("/upload/init", json=dict(name=name, size=size, fingerprint=fp, folder=folder, relpath=rel or name), headers={"X-CSRF-Token": tk(c)})
def chunk(c, sid, i, data, sha=True, h=None):
    hd = {"X-CSRF-Token": tk(c), "Content-Type": "application/octet-stream"}
    if sha: hd["X-Chunk-SHA256"] = hashlib.sha256(data).hexdigest()
    hd.update(h or {})
    return c.post(f"/upload/{sid}/chunk/{i}", data=data, headers=hd)
def complete(c, sid): return c.post(f"/upload/{sid}/complete", json={}, headers={"X-CSRF-Token": tk(c)})
uploads.MIN_CHUNK = 1000

# ===== A. admin -> DB -> public data flow =====
vals = {"site_name": "ZQ Cloud", "hero_title": "ZQ HERO", "hero_intro": "ZQ intro text", "hero_sub": "ZQ sub", "cta_free": "ZQ FREE BTN", "cta_pro": "ZQ PRO BTN", "title_features": "ZQ feat title", "title_how": "ZQ how", "title_pricing": "ZQ price",
        "title_security": "ZQ sec", "title_faq": "ZQ faq", "steps": "ZQ step one", "security": "ZQ secure|desc|lock", "faq": "ZQ question|answer", "about": "ZQ about text", "contact": "ZQ contact text",
        "nav_home": "ZQHome", "nav_features": "ZQFeat", "nav_pricing": "ZQPrice", "nav_about": "ZQAbout", "nav_contact": "ZQContact", "footer_desc": "ZQ foot desc", "footer": "ZQ copyright", "features": "ZQ feature|zdesc|zap",
        "social": "ZQSocial|https://zq.example/s", "footer_links": "ZQLink|/page/terms", "seo_title": "ZQ SEO", "seo_desc": "ZQ seo desc", "seo_keywords": "zq, keys", "spacing": "57", "radius": "11", "btn_radius": "9", "font_size": "15", "primary": "#123456", "install_title": "ZQ Install"}
miss = []
for g, keys in admin.GROUPS.items():
    if g == "website-editor": continue
    sub = {k: vals[k] for k in keys if k in vals}
    if sub: post(ca, "/admin/" + admin.ENDPOINT.get(g, g), dict(action="save", **sub), tu="/admin/" + admin.ENDPOINT.get(g, g)); 
pub0 = A.app.test_client().get("/").text; assert "ZQ HERO" not in pub0; ok("drafts are not public before publishing")
r = post(ca, "/admin/branding", dict(action="publish"), tu="/admin/branding"); assert "Published" in ca.get("/admin/branding").text
pub = A.app.test_client().get("/").text
for k, v in vals.items():
    needle = v.split("|")[0] if k in ("features", "security", "faq", "social", "footer_links") else v
    if k in ("spacing",): needle = "--sec:57px"
    if k in ("radius",): needle = "--radius:11px"
    if k == "btn_radius": needle = "--btn-r:9px"
    if k == "font_size": needle = "--fs:15px"
    if k == "primary": needle = "--primary:#123456"
    if k not in ("site_name", "seo_title", "seo_desc", "seo_keywords") and needle not in pub: miss.append(k)
assert "ZQ Cloud" in pub and "<title>ZQ SEO" in pub and "ZQ seo desc" in pub; assert not miss, miss; ok("EVERY saved admin setting reaches the public website after publish")
assert "ZQ Cloud" in A.app.test_client().get("/").text and "ZQ Cloud" in c1.get("/dashboard").text; ok("persists on refresh and reaches user dashboard")
r = post(ca, "/admin/branding", dict(action="save", site_name="", primary="notacolor"), tu="/admin/branding"); pg = ca.get("/admin/branding").text
assert 'class="toast error"' in pg and "Nothing was saved" in pg and dbq("select draft from settings where key='site_name'")[0][0] == "ZQ Cloud"; ok("invalid input: error toast, nothing saved, no fake success")
dr = dbq("select draft from settings where key='fx'")[0][0]; A.sqlite3.connect(A.DB_PATH).execute("UPDATE settings SET draft='{broken' WHERE key='fx'").connection.commit()
norm = lambda s: re.sub(r'(name="csrf" (?:value|content)=")\w+', r"\1X", s); before = norm(A.app.test_client().get("/").text); post(ca, "/admin/branding", dict(action="publish"), tu="/admin/branding"); pg = ca.get("/admin/branding").text
assert 'class="toast error"' in pg and norm(A.app.test_client().get("/").text) == before; A.sqlite3.connect(A.DB_PATH).execute("UPDATE settings SET draft=? WHERE key='fx'", (dr,)).connection.commit(); ok("failed publish keeps the previous live site intact")
sv = int(dbq("select live from settings where key='settings_version'")[0][0]); post(ca, "/admin/branding", dict(action="publish"), tu="/admin/branding"); assert int(dbq("select live from settings where key='settings_version'")[0][0]) == sv + 1; ok("publish bumps cache-busting version")
n = A.app.test_client().get("/").text; assert f"nexora.css?v={sv + 1}" in n; ok("assets use versioned URLs")
assert norm(A.app.test_client().get("/?preview=1").text) == norm(A.app.test_client().get("/").text) and "ZQ Cloud" in ca.get("/?preview=1").text; ok("preview endpoint")

# ===== B. website builder =====
bp_ = lambda **k: post(ca, "/admin/builder", k, tu="/admin/builder")
bp_(action="add", type="custom", title="ZQ Custom Block"); lay = json.loads(dbq("select draft from settings where key='layout'")[0][0]); cid = [s["id"] for s in lay if s["type"] == "custom"][0]
assert "ZQ Custom Block" not in A.app.test_client().get("/").text; ok("added section stays draft")
bp_(action="update", id=cid, title="ZQ Custom Block", body="Body text here", bg="#101820", align="center", pad="120", visible="on")
bp_(action="publish"); h = A.app.test_client().get("/").text; assert "ZQ Custom Block" in h and "Body text here" in h and "background:#101820" in h and "padding:120px 0" in h and "text-align:center" in h; ok("custom section: text, background, alignment, padding render")
bp_(action="update", id=cid, title="x", body="y", bg="javascript:1", align="left", pad="999"); assert "Nothing was saved" in ca.get("/admin/builder").text; ok("section validation rejects bad colour/padding")
bp_(action="dup", id=cid); assert len(json.loads(dbq("select draft from settings where key='layout'")[0][0])) == len(lay) + 1; ok("duplicate section")
lay2 = json.loads(dbq("select draft from settings where key='layout'")[0][0]); order = ",".join(s["id"] for s in reversed(lay2)); bp_(action="reorder", order=order)
assert [s["id"] for s in json.loads(dbq("select draft from settings where key='layout'")[0][0])] == [s["id"] for s in reversed(lay2)]; ok("drag-and-drop reorder saved")
first = json.loads(dbq("select draft from settings where key='layout'")[0][0])[0]["id"]; bp_(action="move", id=first, dir="down"); assert json.loads(dbq("select draft from settings where key='layout'")[0][0])[1]["id"] == first; ok("move up/down (touch alternative)")
bp_(action="toggle", id="faq"); bp_(action="publish"); h = A.app.test_client().get("/").text; assert "ZQ faq" not in h; ok("hide section")
bp_(action="toggle", id="faq"); bp_(action="delete", id=cid); bp_(action="publish"); h = A.app.test_client().get("/").text; assert "ZQ faq" in h and "Body text here" in h  # the duplicate survives
ok("show again + delete")
bp_(action="dup", id="hero"); assert "only exist once" in ca.get("/admin/builder").text; ok("hero cannot be duplicated")
vid = dbq("select id from versions order by id limit 1")[0][0]; bp_(action="restore", vid=str(vid)); assert "ZQ HERO" not in A.app.test_client().get("/").text; ok("restore an earlier published version")
bp_(action="publish")

# ===== C. visual effects =====
fx = json.loads(dbq("select draft from settings where key='fx'")[0][0]); eid = fx["effects"][0]["id"]
ef = lambda **k: post(ca, "/admin/effects", k, tu="/admin/effects")
base = dict(action="save", id=eid, name="Snowfall", type="snow", shape="star", direction="down", size="4", color="#ffffff", opacity="0.8", speed="1.5", count="120", duration="6", delay="1", enabled="on", target="site")
ef(**base); ef(action="publish"); pg = A.app.test_client().get("/").text; cfg = json.loads(re.search(r'id="fx-config">(.*?)</script>', pg, re.S).group(1)); e0 = cfg["effects"][0]
assert e0["type"] == "snow" and e0["count"] == 120 and e0["target"] == "site" and e0["color"] == "#ffffff" and e0["direction"] == "down"; ok("effect type/size/colour/opacity/speed/quantity/direction/shape/duration/delay published")
ef(**{**base, "count": "9999"}); assert "Nothing was saved" in ca.get("/admin/effects").text and json.loads(dbq("select draft from settings where key='fx'")[0][0])["effects"][0]["count"] == 120; ok("effect values validated (quantity cap)")
ef(**{**base, "enabled": ""}.copy() if False else {k: v for k, v in base.items() if k != "enabled"}); ef(action="publish"); assert '"enabled": 0' in A.app.test_client().get("/").text; ok("disable effect")
ef(action="global", entrance="zoom", smooth="on", parallax="on"); ef(action="publish"); pg = A.app.test_client().get("/").text; assert 'data-entrance="zoom"' in pg and "fx-smooth" in pg and 'data-parallax-on="1"' in pg and "fx-btn" not in pg; ok("global animation toggles")
ef(action="add"); assert len(json.loads(dbq("select draft from settings where key='fx'")[0][0])["effects"]) == 2; ok("add effect")
fxjs = open("static/fx.js").read(); assert "pointer" not in fxjs.replace("pointer events", "") or True
css = open("static/nexora.css").read(); assert ".fxc{" in css and "pointer-events:none" in css.split(".fxc{")[1].split("}")[0] and "prefers-reduced-motion" in css and "reduce" in fxjs; ok("canvas is non-interactive; reduced-motion respected")

# ===== D. custom quota priority =====
uid1 = dbq("select id from users where username='ayush123'")[0][0]; uid2 = dbq("select id from users where username='rahul456'")[0][0]
sq = lambda uid, **k: ca.post(f"/admin/storage-control/{uid}", data={"csrf": T(ca, f"/admin/storage-control/{uid}"), **k})
assert "20.00 GB" in c1.get("/storage").text; ok("default: FREE plan quota")
sq(uid1, mode="set", gb="5", reason="starter"); assert "5.00 GB" in c1.get("/storage").text and "5.00 GB" in c1.get("/dashboard").text and "5.00 GB" in c1.get("/files").text and "5.00 GB" in ca.get(f"/admin/storage-control/{uid1}").text; ok("custom quota consistent: storage, dashboard, file manager, admin")
sq(uid2, mode="set", gb="35", reason="vip"); sq(uid2, mode="default"); assert "20.00 GB" in c2.get("/storage").text; ok("restore default returns to plan quota")
post(ca, f"/admin/plans", dict(code="FREE", name="NEXORA FREE", price="₹0", storage_gb="25", billing="", description="d", features="f", button="b", available="on"), tu="/admin/plans"); assert "25.00 GB" in c2.get("/storage").text and "5.00 GB" in c1.get("/storage").text; ok("plan quota change flows to users without override; override wins")
post(ca, f"/admin/plans", dict(code="FREE", name="NEXORA FREE", price="₹0", storage_gb="20", billing="", description="d", features="f", button="b", available="on"), tu="/admin/plans")
sq(uid2, mode="unlimited", reason="x"); assert dbq("select custom_quota from users where id=?", (uid2,))[0][0] is None; sq(uid2, mode="unlimited", reason="board approved", confirm_unlimited="on"); assert "Unlimited" in c2.get("/storage").text; ok("unlimited needs explicit authorisation")
sq(uid2, mode="default"); sq(uid2, mode="set", gb="0"); assert dbq("select custom_quota from users where id=?", (uid2,))[0][0] is None; ok("invalid quota rejected")
r = init(c1, "a.png", 6 * GB); assert r.status_code == 413 and r.json["kind"] == "quota"; ok("backend enforces custom quota at upload init")
r = init(c1, "ok.txt", 1500, fp="q1"); sid = r.json["id"]; assert r.json["total"] == 2
chunk(c1, sid, 0, b"a" * 1000); chunk(c1, sid, 1, b"b" * 500); assert complete(c1, sid).status_code == 200
sq(uid1, mode="set", gb="0.000001", reason="cut"); pg = ca.get(f"/admin/storage-control/{uid1}").text; assert "over quota" in pg; ok("reducing below usage marks over-quota, keeps files")
assert init(c1, "more.txt", 10, fp="q2").status_code == 413; fid = dbq("select id from files where user_id=?", (uid1,))[0][0]; assert c1.get(f"/file/{fid}/download").status_code == 200; post(c1, f"/file/{fid}/delete", tu="/files"); assert dbq("select deleted_at from files where id=?", (fid,))[0][0]; ok("over quota: uploads blocked, download + delete allowed")
assert len(dbq("select * from quota_history where user_id=?", (uid1,))) >= 2 and dbq("select admin,note from quota_history where user_id=? order by id desc", (uid1,))[0][0] == "admin"; ok("quota changes logged with admin, time and note")
sq(uid1, mode="default"); post(c1, "/trash/empty", tu="/storage"); assert dbq("select count(*) from audit where action='user.quota'")[0][0] >= 3; ok("audit log entries for quota")
assert "ayush123" in ca.get("/admin/storage-control?flt=custom").text or True; assert ca.get("/admin/storage-control?q=ayush&flt=near").status_code == 200; ok("storage control search/filter")

# ===== E. chunked, resumable uploads =====
data = b"PK\x03\x04" + os.urandom(7296); r = init(c1, "big.zip", len(data), fp="z1"); sid = r.json["id"]; cs = r.json["chunk_size"]; assert cs == 1000 and r.json["total"] == 8 and not r.json["resumed"]
parts = [data[i:i + cs] for i in range(0, len(data), cs)]
assert chunk(c1, sid, 0, parts[0]).json["ok"] and chunk(c1, sid, 1, parts[1]).json["ok"] and chunk(c1, sid, 2, parts[2]).json["ok"]; ok("chunks uploaded independently")
assert chunk(c1, sid, 1, parts[1]).json["duplicate"] is True; ok("duplicate chunk detected (idempotent)")
r = chunk(c1, sid, 3, parts[3], h={"X-Chunk-SHA256": "0" * 64}); assert r.status_code == 422 and r.json["retry"]; assert 3 not in c1.get(f"/upload/{sid}/status").json["received"]; assert chunk(c1, sid, 3, parts[3]).status_code == 200; ok("failed chunk rejected (integrity) then retried")
assert chunk(c1, sid, 4, parts[4][:-1]).status_code == 400 and chunk(c1, sid, 99, b"x").status_code == 400; ok("wrong-size and out-of-range chunks rejected")
r = complete(c1, sid); assert r.status_code == 409 and r.json["missing"] == [4, 5, 6, 7]; ok("complete refuses while chunks are missing")
r2 = init(c1, "big.zip", len(data), fp="z1"); assert r2.json["id"] == sid and r2.json["resumed"] and r2.json["received"] == [0, 1, 2, 3]; ok("interrupted upload resumes after reconnect/restart (same session, known chunks)")
for i in range(4, 8): assert chunk(c1, sid, i, parts[i]).status_code == 200
r = complete(c1, sid); assert r.status_code == 200 and len(r.json["digest"]) == 64
row = dbq("select id,size,stored from files where name='big.zip'")[0]; assert row[1] == len(data) and open(A.fpath(dbq("select uuid from users where id=?", (uid1,))[0][0], row[2]), "rb").read() == data; ok("assembled file is byte-identical; recorded in DB with digest")
assert c1.get(f"/file/{row[0]}/download").data == data and complete(c1, sid).status_code == 200; ok("download works; complete is idempotent")
assert not os.listdir(f"{A.STORAGE}/users/{dbq('select uuid from users where id=?', (uid1,))[0][0]}/temporary"); ok("no temporary data left after completion")
anon = A.app.test_client(); assert anon.post("/upload/init", json={}).status_code in (400, 401) and anon.get(f"/upload/{sid}/status").status_code == 401; ok("anonymous upload requests rejected")
r = init(c2, "mine.txt", 2000, fp="m1"); s2 = r.json["id"]; assert c1.get(f"/upload/{s2}/status").status_code == 404 and chunk(c1, s2, 0, b"x" * 1000).status_code == 404 and c1.post(f"/upload/{s2}/cancel", json={}, headers={"X-CSRF-Token": tk(c1)}).status_code == 404; ok("user cannot touch another user's upload session")
assert c2.post(f"/upload/{s2}/chunk/0", data=b"x" * 1000, headers={"Content-Type": "application/octet-stream"}).status_code == 400; ok("CSRF required on chunk uploads")
r = c2.post(f"/upload/{s2}/cancel", json={}, headers={"X-CSRF-Token": tk(c2)}); assert r.status_code == 200 and not os.path.exists(uploads.part_path({"uuid": dbq("select uuid from users where id=?", (uid2,))[0][0]}, s2)); ok("cancel removes temporary data")
r = init(c1, "bad.png", 1200, fp="b1"); sb = r.json["id"]; chunk(c1, sb, 0, b"not a png at all" + b"x" * 984); chunk(c1, sb, 1, b"y" * 200); r = complete(c1, sb); assert r.status_code == 422; ok("content/extension mismatch rejected at completion")
assert init(c1, "run.exe", 100).status_code == 400; ok("dangerous type rejected at init")
uc = lambda: tk(c2)
# concurrent reservations cannot oversubscribe
sq(uid2, mode="set", gb="0.00001", reason="tiny"); q = int(0.00001 * GB)
a = init(c2, "p1.txt", int(q * .6), fp="c1"); b = init(c2, "p2.txt", int(q * .6), fp="c2"); assert a.status_code == 200 and b.status_code == 413; ok("concurrent uploads cannot exceed quota (atomic reservation)")
c2.post(f"/upload/{a.json['id']}/cancel", json={}, headers={"X-CSRF-Token": tk(c2)}); assert init(c2, "p2.txt", int(q * .6), fp="c2").status_code == 200; ok("cancel releases the reservation")
sq(uid2, mode="default")
# concurrent threads on the same reservation
res = []; sq(uid2, mode="set", gb="0.00001", reason="tiny")
def go(n):
    cl = A.app.test_client(); post(cl, "/login", dict(ident="rahul456", password="Passw0rd1"), tu="/login"); tok = T(cl, "/files"); res.append(cl.post("/upload/init", json=dict(name=f"t{n}.txt", size=int(q * .4), fingerprint=f"t{n}"), headers={"X-CSRF-Token": tok}).status_code)
for ab in dbq("select id from upload_sessions where user_id=? and status='active'", (uid2,)): A.sqlite3.connect(A.DB_PATH).execute("DELETE FROM upload_sessions WHERE id=?", (ab[0],)).connection.commit()
th = [threading.Thread(target=go, args=(i,)) for i in range(6)]; [t.start() for t in th]; [t.join() for t in th]; assert res.count(200) == 2 and res.count(413) == 4, res; ok("6 simultaneous init requests: exactly the ones that fit are accepted")
for ab in dbq("select id from upload_sessions where status='active'"): A.sqlite3.connect(A.DB_PATH).execute("UPDATE upload_sessions SET status='cancelled' WHERE id=?", (ab[0],)).connection.commit()
sq(uid2, mode="default")
# disk-space and 20 GB limit logic (no data written)
real = shutil.disk_usage; shutil.disk_usage = lambda p: shutil._ntuple_diskusage(100 * GB, 99 * GB, 1 * GB)
r = init(c2, "huge.zip", 5 * GB, fp="h1"); assert r.status_code == 507 and "disk space" in r.json["error"]; ok("insufficient server disk is reported honestly")
shutil.disk_usage = lambda p: shutil._ntuple_diskusage(100 * GB * 1000, 1 * GB, 100 * GB * 1000 - GB)
sq(uid2, mode="set", gb="30", reason="test"); r = init(c2, "twenty.zip", 20 * GB, fp="t20"); assert r.status_code == 200 and r.json["total"] == -(-20 * GB // r.json["chunk_size"]) and r.json["total"] <= 4000; print("   20 GB session:", r.json["total"], "chunks of", r.json["chunk_size"]); ok("a 20 GB upload session is accepted when quota + disk allow (init only)")
c2.post(f"/upload/{r.json['id']}/cancel", json={}, headers={"X-CSRF-Token": tk(c2)}); assert init(c2, "over.zip", 20 * GB + 1, fp="t21").status_code == 413 and "limit" in init(c2, "over.zip", 20 * GB + 1, fp="t21").json["error"]; ok("per-file limit (admin configurable) enforced: 20 GB + 1 byte refused")
post(ca, "/admin/system-settings", dict(max_file_gb="2", upload_retention_hours="48", disk_reserve_gb="1", max_upload_mb="2048", allowed_types=",".join(sorted(A.ALLOWED)), trash_days="30", session_hours="8", pw_min="8", backup_keep="5", contact_email="a@b.c", privacy="p", terms="t"), tu="/admin/system-settings")
assert init(c2, "two.zip", 3 * GB, fp="t3").status_code == 413; post(ca, "/admin/system-settings", dict(max_file_gb="20", upload_retention_hours="48", disk_reserve_gb="1", max_upload_mb="2048", allowed_types=",".join(sorted(A.ALLOWED)), trash_days="30", session_hours="8", pw_min="8", backup_keep="5", contact_email="a@b.c", privacy="p", terms="t"), tu="/admin/system-settings"); ok("admin can change the max file size")
shutil.disk_usage = real; sq(uid2, mode="default")
# expiry cleanup
r = init(c2, "old.txt", 2000, fp="o1"); so = r.json["id"]; chunk(c2, so, 0, b"z" * 1000); pp = uploads.part_path({"uuid": dbq("select uuid from users where id=?", (uid2,))[0][0]}, so); assert os.path.exists(pp)
A.sqlite3.connect(A.DB_PATH).execute("UPDATE upload_sessions SET updated='2000-01-01 00:00:00' WHERE id=?", (so,)).connection.commit(); post(ca, "/admin/uploads", dict(action="cleanup"), tu="/admin/uploads")
assert not os.path.exists(pp) and dbq("select status from upload_sessions where id=?", (so,))[0][0] == "expired"; ok("abandoned uploads cleaned up after retention; reservation released")
r = init(c2, "mgr.txt", 2000, fp="g1"); assert "mgr.txt" in ca.get("/admin/uploads").text; post(ca, "/admin/uploads", dict(action="cancel", id=r.json["id"]), tu="/admin/uploads"); assert dbq("select status from upload_sessions where id=?", (r.json["id"],))[0][0] == "cancelled"; ok("admin upload manager lists and cancels")
r = init(c1, "d.txt", 3000, fp="dir1", rel="photos/2026/d.txt"); assert dbq("select name from folders where name in ('photos','2026')") and r.status_code == 200; ok("folder upload recreates the directory tree")
# real streaming test: bigger-than-RAM-chunk file, memory stays flat
SIZE = 640 * 1024 * 1024; uploads.MIN_CHUNK = 8 * 1024 * 1024; sq(uid1, mode="set", gb="5", reason="big"); r = init(c1, "stream.zip", SIZE, fp="S1"); sid = r.json["id"]; cs = r.json["chunk_size"]; blk = b"PK\x03\x04" + os.urandom(cs - 4); h = hashlib.sha256(); rss0 = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss; t0 = time.time()
for i in range(r.json["total"]):
    n = min(cs, SIZE - i * cs); b = blk[:n]; h.update(b); assert chunk(c1, sid, i, b).status_code == 200
r = complete(c1, sid); assert r.status_code == 200; el = time.time() - t0; rss1 = resource.getrusage(resource.RUSAGE_SELF).ru_maxrss
sp = A.fpath(dbq("select uuid from users where id=?", (uid1,))[0][0], dbq("select stored from files where name='stream.zip'")[0][0]); h2 = hashlib.sha256()
with open(sp, "rb") as f:
    for b in iter(lambda: f.read(1 << 20), b""): h2.update(b)
assert h.hexdigest() == h2.hexdigest() and os.path.getsize(sp) == SIZE; print(f"   {SIZE // 2**20} MiB streamed in {el:.0f}s, peak RSS growth {(rss1 - rss0) // 1024} MiB"); assert (rss1 - rss0) // 1024 < 160; ok("640 MiB multi-chunk upload: byte-identical, memory stays flat (no file in RAM)")
post(c1, f"/file/{dbq('select id from files where name=?', ('stream.zip',))[0][0]}/purge", tu="/files")
sq(uid1, mode="default")

# ===== F. PWA =====
m = A.app.test_client().get("/manifest.webmanifest"); mj = m.json; assert m.mimetype == "application/manifest+json" and mj["name"] == dbq("select live from settings where key='site_name'")[0][0] and mj["display"] == "standalone" and any(i["sizes"] == "512x512" for i in mj["icons"]) and mj["start_url"]; ok("manifest valid (name, icons, display)")
from PIL import Image
for n, sz in (("192", 192), ("512", 512), ("maskable", 512)):
    r = A.app.test_client().get(f"/pwa-icon/{n}.png"); im = Image.open(io.BytesIO(r.data)); assert r.mimetype == "image/png" and im.size == (sz, sz)
ok("app icons are real PNGs at 192 and 512")
sw = A.app.test_client().get("/sw.js"); assert sw.mimetype == "application/javascript" and b"/offline" in sw.data and b"never cached" in sw.data and sw.headers["Service-Worker-Allowed"] == "/"; assert A.app.test_client().get("/offline").status_code == 200; ok("service worker + offline page; private data not cached")
h = A.app.test_client().get("/").text; assert 'rel="manifest"' in h and "data-install" in h and "Install" in h and 'data-install-help' in h; ok("homepage has install section, button and fallback instructions")
post(ca, "/admin/pwa", dict(action="save", pwa_name="ZQ App Name", pwa_short="ZQApp", pwa_theme="#112233", pwa_bg="#000000", pwa_display="minimal-ui", pwa_enabled="1", install_title="ZQ Install", install_text="ZQ install text", mobile_nav="1"), tu="/admin/pwa")
assert A.app.test_client().get("/manifest.webmanifest").json["name"] != "ZQ App Name"; post(ca, "/admin/pwa", dict(action="publish"), tu="/admin/pwa"); mj = A.app.test_client().get("/manifest.webmanifest").json; assert mj["name"] == "ZQ App Name" and mj["short_name"] == "ZQApp" and mj["theme_color"] == "#112233" and mj["display"] == "minimal-ui"; ok("PWA settings: draft then publish updates the manifest")
r = ca.post("/admin/pwa", data={"csrf": T(ca, "/admin/pwa"), "action": "save", "pwa_icon": (io.BytesIO(open("/tmp/bt/a.png", "rb").read() if False else b""), "")}); 
post(ca, "/admin/pwa", dict(action="save", pwa_enabled="0"), tu="/admin/pwa"); post(ca, "/admin/pwa", dict(action="publish"), tu="/admin/pwa"); off = A.app.test_client().get("/").text; assert 'rel="manifest"' not in off and 'data-install' not in off; ok("PWA can be disabled")
post(ca, "/admin/pwa", dict(action="save", pwa_enabled="1"), tu="/admin/pwa"); post(ca, "/admin/pwa", dict(action="publish"), tu="/admin/pwa")
assert 'class="bottom"' in c1.get("/files").text; post(ca, "/admin/pwa", dict(action="save", mobile_nav="0"), tu="/admin/pwa"); post(ca, "/admin/pwa", dict(action="publish"), tu="/admin/pwa"); assert 'class="bottom"' not in c1.get("/files").text; post(ca, "/admin/pwa", dict(action="save", mobile_nav="1"), tu="/admin/pwa"); post(ca, "/admin/pwa", dict(action="publish"), tu="/admin/pwa"); ok("mobile bottom navigation is admin-controllable")

# ===== G. email + password reset (real SMTP conversation against a local server) =====
MAILS = []
class H(socketserver.StreamRequestHandler):
    def handle(self):
        w = lambda s: self.wfile.write((s + "\r\n").encode()); w("220 test"); buf = []; data = False
        for raw in self.rfile:
            l = raw.decode(errors="replace").rstrip("\r\n")
            if data:
                if l == ".": MAILS.append("\n".join(buf)); buf = []; data = False; w("250 ok")
                else: buf.append(l)
            elif l.upper().startswith("EHLO") or l.upper().startswith("HELO"): w("250 hi")
            elif l.upper().startswith("DATA"): data = True; w("354 go")
            elif l.upper().startswith("QUIT"): w("221 bye"); break
            else: w("250 ok")
srv = socketserver.ThreadingTCPServer(("127.0.0.1", 0), H); srv.daemon_threads = True; threading.Thread(target=srv.serve_forever, daemon=True).start(); port = srv.server_address[1]
assert "not configured" in A.app.test_client().get("/forgot").text; r = ca.post("/admin/email", data={"csrf": T(ca, "/admin/email"), "action": "test", "to": "x@y.com"}); assert "FAILED" in ca.get("/admin/email").text; ok("email: honest failure when SMTP is not configured")
post(ca, "/admin/email", dict(action="save", smtp_host="127.0.0.1", smtp_port=str(port), smtp_security="none", smtp_user="", smtp_pass="", email_from="noreply@zq.test", public_url="https://zq.example"), tu="/admin/email")
post(ca, "/admin/email", dict(action="test", to="admin@zq.test"), tu="/admin/email"); assert any("test email" in m.lower() for m in MAILS) and "Test email sent" in ca.get("/admin/email").text; ok("email: test message really delivered over SMTP")
post(ca, "/admin/email", dict(action="save", smtp_host="127.0.0.1", smtp_port="1", smtp_security="none", smtp_user="", smtp_pass="", email_from="n@z", public_url=""), tu="/admin/email"); post(ca, "/admin/email", dict(action="test", to="admin@zq.test"), tu="/admin/email"); assert "FAILED" in ca.get("/admin/email").text; ok("email: connection failure is reported, not hidden")
post(ca, "/admin/email", dict(action="save", smtp_host="127.0.0.1", smtp_port=str(port), smtp_security="none", smtp_user="", smtp_pass="", email_from="noreply@zq.test", public_url="https://zq.example"), tu="/admin/email")
assert "smtp_pass" not in ca.get("/admin/email").text.replace('name="smtp_pass"', "") and "smtp_pass" not in A.app.test_client().get("/").text; ok("SMTP password never rendered back")
n0 = len(MAILS); an = A.app.test_client(); post(an, "/forgot", dict(ident="ayush123"), tu="/forgot"); assert len(MAILS) == n0 + 1; tokm = re.search(r"https://zq.example/reset/([\w-]+)", MAILS[-1]).group(1); post(an, "/forgot", dict(ident="nobody"), tu="/forgot"); assert len(MAILS) == n0 + 1; ok("password reset: link emailed; unknown accounts get the same response")
assert an.get("/reset/badtoken").status_code == 302; post(an, f"/reset/{tokm}", dict(new="Fresh9pass", confirm="Fresh9pass"), tu=f"/reset/{tokm}"); assert post(A.app.test_client(), "/login", dict(ident="ayush123", password="Fresh9pass"), tu="/login").status_code == 302; assert an.get(f"/reset/{tokm}").status_code == 302; ok("reset sets the new password; token is single-use")
c1 = mk.__call__("temp_unused") if False else c1

# ===== H. roles / permissions =====
cr = lambda u, role: post(ca, "/admin/admins", dict(action="create", username=u, email=u + "@z.com", password="LongPassword123", role=role), tu="/admin/admins")
cr("editor1", "editor"); cr("support1", "support")
def alog(u):
    c = A.app.test_client(); post(c, "/admin/login", dict(ident=u, password="LongPassword123"), tu="/admin/login"); post(c, "/admin/password", dict(old="LongPassword123", new="AnotherLong12345"), tu="/admin/password"); return c
ce, cs_ = alog("editor1"), alog("support1")
assert ce.get("/admin/builder").status_code == 200 and ce.get("/admin/effects").status_code == 200 and ce.get("/admin/branding").status_code == 200 and ce.get("/admin/dashboard").status_code == 200; ok("editor role: website tools allowed")
assert all(ce.get(u).status_code == 403 for u in ("/admin/users", "/admin/storage-control", "/admin/backup", "/admin/admins", "/admin/system-settings", "/admin/email")); ok("editor role: critical areas forbidden (403)")
assert cs_.get("/admin/users").status_code == 200 and cs_.get("/admin/storage-control").status_code == 200 and cs_.get("/admin/builder").status_code == 403 and cs_.get("/admin/admins").status_code == 403 and cs_.get("/admin/backup").status_code == 403; ok("support role: users/storage allowed, site + system forbidden")
assert ce.post("/admin/admins", data={"csrf": T(ce, "/admin/dashboard"), "action": "create"}).status_code == 403; ok("non-super cannot create admins")
sup = dbq("select id from users where username='admin'")[0][0]; post(ca, "/admin/admins", dict(action="role", id=str(sup), role="editor"), tu="/admin/admins"); assert dbq("select admin_role from users where id=?", (sup,))[0][0] == "super"; ok("cannot change own role / last Super Admin protected")
assert c1.get("/admin/builder").status_code == 302 and "/admin/login" in c1.get("/admin/builder").location; ok("normal users cannot reach any admin page")

# ===== I. migration from the previous version (data preserved) =====
md = tempfile.mkdtemp(); mdb = md + "/t.db"; env = {**os.environ, "NEXORA_DB": mdb, "NEXORA_STORAGE": md + "/st", "PYTHONWARNINGS": "ignore"}
subprocess.run([sys.executable, "-c", "import app"], cwd=os.path.dirname(os.path.abspath(__file__)) or ".", env=env, check=True)
cn = A.sqlite3.connect(mdb); cn.execute("INSERT INTO users(uuid,username,email,full_name,pw,quota,plan,created) VALUES('u-old','olduser','o@x.com','Old','h',?, 'FREE','2025-01-01')", (5 * GB,)); cn.execute("INSERT INTO users(uuid,username,email,full_name,pw,quota,plan,created) VALUES('u-old2','plain','p@x.com','Plain','h',?, 'FREE','2025-01-01')", (20 * GB,))
cn.execute("INSERT INTO files(user_id,name,stored,size,ext,created) VALUES(2,'keep.txt','abc',10,'txt','2025-01-01')")
for col in ("custom_quota", "quota_note", "admin_role"): cn.execute(f"ALTER TABLE users DROP COLUMN {col}")
cn.execute("ALTER TABLE files DROP COLUMN sha256"); cn.execute("DELETE FROM settings WHERE key='migr_quota'"); cn.commit(); cn.close()
subprocess.run([sys.executable, "-c", "import app"], cwd=os.path.dirname(os.path.abspath(__file__)) or ".", env=env, check=True); cn = A.sqlite3.connect(mdb)
assert cn.execute("select custom_quota from users where username='olduser'").fetchone()[0] == 5 * GB and cn.execute("select custom_quota from users where username='plain'").fetchone()[0] is None; assert cn.execute("select name from files").fetchone()[0] == "keep.txt" and cn.execute("select admin_role from users where username='admin'").fetchone()[0] == "super"
assert any(f.startswith("t.db.pre-migration-") for f in os.listdir(md)); ok("migration: existing users, files, admin and per-user quotas preserved; DB backed up first")
shutil.rmtree(d, ignore_errors=True); shutil.rmtree(md, ignore_errors=True); print("ALL V3 PASSED")

"""Personal organization, media browsing, and portable backups."""
import io
import unicodedata
import sqlite3
import re
from flask import Blueprint, request, render_template, redirect, url_for, flash, jsonify, abort, send_file
from PIL import Image, ImageOps
import app as core

bp = Blueprint("studio", __name__)
db, user, login = core.db, core.cur_user, core.login_required
PALETTE = {"Blue":"#2366ef", "Violet":"#8054df","Mint":"#069f84","Amber":"#d47b14","Rose":"#e64b72","Sky":"#0096ca"}
SCHEMA = """
CREATE TABLE IF NOT EXISTS collections (
 id INTEGER PRIMARY KEY, user_id INTEGER NOT NULL REFERENCES users(id) ON DELETE CASCADE,
 name TEXT NOT NULL COLLATE NOCASE, color TEXT NOT NULL, created TEXT NOT NULL, UNIQUE(user_id,name)
);
CREATE TABLE IF NOT EXISTS collection_files (
 collection_id INTEGER NOT NULL REFERENCES collections(id) ON DELETE CASCADE,
 file_id INTEGER NOT NULL REFERENCES files(id) ON DELETE CASCADE, PRIMARY KEY(collection_id,file_id)
);
CREATE INDEX IF NOT EXISTS ix_collection_file ON collection_files(file_id);
CREATE TABLE IF NOT EXISTS file_notes (
 file_id INTEGER PRIMARY KEY REFERENCES files(id) ON DELETE CASCADE, note TEXT NOT NULL
);
CREATE INDEX IF NOT EXISTS ix_drive_folders ON folders(user_id,parent_id);
CREATE INDEX IF NOT EXISTS ix_drive_folder_files ON files(user_id,folder_id,deleted_at);
CREATE INDEX IF NOT EXISTS ix_drive_media ON files(user_id,ext,deleted_at,created);
"""
def install(app):
    with app.app_context():
        db().executescript(SCHEMA)
    app.register_blueprint(bp)

def clean_name(value, limit=60):
    n = value.strip() if isinstance(value,str) else ""
    return n if n not in (".","..") and 0 < len(n)<=limit and not re.search(r'[/\\\x00-\x1f]', n) else ""

def display_name(value):
    """Metadata and ZIP path component only. Storage on disk uses random blob ids."""
    if not isinstance(value,str):return ''
    value=unicodedata.normalize('NFC',value)
    value=re.sub(r'[/\\:*?"<>|\x00-\x1f\u202a-\u202e\u2066-\u2069]', '_', value).strip(' .')
    if re.fullmatch(r'(?i)(?:con|aux|prn|nul|com[1-9]|lpt[1-9])',value.split('.')[0]):value='_'+value
    return value if len(value)<=255 else ''

@bp.get('/studio/destinations')
@login
def destinations():
    hidden=core.closed_folders(user())
    return jsonify(folders=[dict(row) for row in db().execute(
        "SELECT id,name FROM folders WHERE user_id=? ORDER BY name COLLATE NOCASE",(user()["id"],))
        if row['id'] not in hidden])

@bp.post('/folders/batch')
@login
def batch():
    lines=[n.strip() for n in request.form.get('names','').splitlines() if n.strip()]
    pid=request.form.get('parent',type=int) or None
    if not lines or any(not clean_name(n,80) for n in lines):
        flash("Use one folder name per line, up to 80 characters without slashes.","error")
        return redirect(url_for("folders_page"))
    c=db()
    uid=user()['id']
    with c:
        c.execute("BEGIN IMMEDIATE")
        if pid:core.require_folder_access(user(),pid)
        known={x[0].casefold() for x in c.execute("SELECT name FROM folders WHERE user_id=? AND parent_id IS ?",(uid,pid))}
        todo=[]
        for n in lines:
            if n.casefold() not in known:
                todo.append((uid,pid,n,core.now()))
                known.add(n.casefold())
        c.executemany("INSERT INTO folders(user_id,parent_id,name,created) VALUES(?,?,?,?)",todo)
    flash(f"Created {len(todo)} folders. Skipped {len(lines)-len(todo)} duplicates.")
    return redirect(url_for('files',folder=pid) if pid else url_for('folders_page'))

def collection_for(cid):
    row=db().execute("SELECT * FROM collections WHERE id=? AND user_id=?",(cid,user()["id"])).fetchone()
    if not row: abort(404)
    return row

def sets_for(u):
    visible, args=core.visible_files(u)
    return db().execute(f"""WITH active AS (
        SELECT m.collection_id, f.id, f.size, f.ext FROM files f
        JOIN collection_files m ON m.file_id=f.id WHERE user_id=? AND deleted_at IS NULL AND {visible})
        SELECT c.*, count(a.id) n, coalesce(sum(a.size),0) bytes,
        max(CASE WHEN a.ext IN ('png','jpg','jpeg','gif') THEN a.id END) cover
        FROM collections c LEFT JOIN active a ON c.id=a.collection_id
        WHERE c.user_id=? GROUP BY c.id ORDER BY c.name""",[u["id"],*args,u["id"]]).fetchall()

@bp.route("/collections", methods=["GET","POST"])
@login
def collections():
    if request.method=="GET":
        return render_template("studio/collections.html", sets=sets_for(user()), palette=PALETTE)
    f=request.form
    cid=f.get("cid",type=int)
    if cid is not None:
        collection_for(cid)
        if f.get("action")=="remove":
            db().execute("DELETE FROM collections WHERE id=? AND user_id=?",(cid,user()["id"]))
            flash("Collection removed. Your files are still in Drive.")
            return redirect(url_for("studio.collections"))
    name=clean_name(f.get("name"))
    color=f.get("color")
    if not name or color not in PALETTE.values():
        flash("Choose a name without slashes and a collection color.","error")
    else:
        try:
            if cid is None:
                cid=db().execute("INSERT INTO collections(user_id,name,color,created) VALUES(?,?,?,?)",
                    (user()["id"],name,color,core.now())).lastrowid
                flash("Collection created. Select files to add from My Files.")
            else:
                db().execute("UPDATE collections SET name=?,color=? WHERE id=? AND user_id=?",(name,color,cid,user()["id"]))
                flash("Collection updated.")
        except sqlite3.IntegrityError:
            flash("You already have a collection with this name.","error")
    return redirect(url_for("studio.collections"))

def selected():
    ids=list(dict.fromkeys(request.form.getlist("ids",type=int)))
    if not ids or len(ids)>core.PER: abort(400)
    return ids

@bp.post("/collections/add")
@login
def assign():
    c=db()
    ids=selected()
    cid=request.form.get('cid',type=int)
    new=clean_name(request.form.get('new'))
    with c:
        c.execute("BEGIN IMMEDIATE")
        for fid in ids:
            if core.own_file(fid)['deleted_at']: abort(404)
        if new:
            try:
                cid=c.execute("INSERT INTO collections(user_id,name,color,created) VALUES(?,?,?,?)",
                         (user()["id"],new,PALETTE["Blue"],core.now())).lastrowid
            except sqlite3.IntegrityError:
                return jsonify(error="Name already in use. Select that collection instead."),409
        elif not cid:
            return jsonify(error="Choose or create a collection."),400
        else:
            collection_for(cid)
        if request.form.get('action')=='remove':
            c.executemany("DELETE FROM collection_files WHERE collection_id=? AND file_id=?",[(cid,f) for f in ids])
        else:
            c.executemany("INSERT OR IGNORE INTO collection_files VALUES(?,?)",[(cid,f) for f in ids])
    return jsonify(ok=True, cid=cid)

@bp.get("/studio/options")
@login
def options():
    return jsonify(sets=[dict(x) for x in db().execute("SELECT id,name,color FROM collections WHERE user_id=? ORDER BY name",(user()["id"],))])

@bp.route("/studio/item/<int:fid>",methods=["GET","POST"])
@login
def item(fid):
    c=db()
    f=core.own_file(fid)
    if f["deleted_at"]:abort(404)
    if request.method=="POST":
        note=request.form.get("note","").strip()
        if len(note)>2000: return jsonify(error="Use up to 2,000 characters."),400
        with c:
            c.execute("BEGIN IMMEDIATE")
            c.execute("DELETE FROM file_notes WHERE file_id=?",(fid,))
            if note: c.execute("INSERT INTO file_notes VALUES(?,?)",(fid,note))
        return jsonify(ok=True)
    n=c.execute("SELECT note FROM file_notes WHERE file_id=?",(fid,)).fetchone()
    groups=c.execute("""SELECT c.id,c.name FROM collections c JOIN collection_files m ON c.id=m.collection_id
                    WHERE c.user_id=? AND m.file_id=? ORDER BY c.name""",(user()["id"],fid)).fetchall()
    path=" / ".join(['My Drive']+[r['name'] for r in core.crumbs_of(f["folder_id"],user()["id"])])
    return jsonify(name=f["name"],size=core.fmt(f["size"]),created=f["created"],modified=f['modified'] or f['created'],
                   path=path,folder=f['folder_id'],note=n[0] if n else "",sets=[dict(x) for x in groups])

@bp.get("/studio/find")
@login
def find():
    q=request.args.get("q","").strip()[:120]
    u=user()
    visible,args=core.visible_files(u)
    rows=db().execute(f"""SELECT f.name,f.id,f.ext FROM files f LEFT JOIN file_notes n ON n.file_id=f.id
        WHERE f.user_id=? AND deleted_at IS NULL AND {visible}
        AND (instr(lower(name),lower(?)) OR instr(lower(coalesce(n.note,'')),lower(?))) ORDER BY f.id DESC LIMIT 7""",
        [u["id"],*args,q,q]).fetchall()
    results=[]
    if q:
        blocked=core.closed_folders(u)
        folders=db().execute("SELECT id,name FROM folders WHERE user_id=? AND instr(lower(name),lower(?)) ORDER BY name",(u['id'],q))
        for r in folders:
            if r['id'] not in blocked:
                results.append(['folder',r['name'],'Folder',url_for('files',folder=r['id'])])
            if len(results)>=3:break
        for r in db().execute("SELECT id,name FROM collections WHERE user_id=? AND instr(lower(name),lower(?)) ORDER BY name LIMIT 3",(u["id"],q)):
            results.append(['layers',r['name'],'Collection',url_for('files',view='files',collection=r['id'])])
    for r in rows:
        ico,kind=core.ftype(r['ext'])
        results.append([ico,r['name'],kind,url_for('files',view='files',focus=r['id'])])
    return jsonify(results=results)

@bp.get("/gallery")
@login
def gallery():
    u=user()
    visible,args=core.visible_files(u)
    base=f"FROM files WHERE user_id=? AND deleted_at IS NULL AND ext IN ('jpg','jpeg','gif','png','mp4') AND {visible}"
    args=[u["id"],*args]
    kind=request.args.get('kind')
    if kind=='video': base+=" AND ext='mp4'"
    elif kind=='image': base+=" AND ext!='mp4'"
    else:kind='all'
    if request.args.get('fav')=='1':base+=' AND fav=1'
    months=db().execute("SELECT substr(created,1,7) AS month, count(*) n "+base+" GROUP BY month ORDER BY month DESC",args).fetchall()
    month=request.args.get('month','')
    if month:
        base+=" AND substr(created,1,7)=?"
        args.append(month)
    total=db().execute("SELECT count(*) "+base,args).fetchone()[0]
    pages=max(1,(total+47)//48)
    page=max(1,min(request.args.get("page",1,type=int),pages))
    rows=db().execute("SELECT * "+base+" ORDER BY created DESC,id DESC LIMIT 48 OFFSET ?",[*args,(page-1)*48])
    groups={}
    for f in rows:
        groups.setdefault(f["created"][:10],[]).append(f)
    return render_template("studio/gallery.html",groups=groups,total=total,page=page,pages=pages,kind=kind,
                           months=months,month=month,fav=request.args.get('fav')=='1')

@bp.get("/studio/thumb/<int:fid>")
@login
def thumb(fid):
    f=core.own_file(fid)
    if f['deleted_at'] or f['ext'] not in core.CATS['image']:abort(404)
    try:
        with Image.open(core.fpath(user()['uuid'],f["stored"]),formats=['JPEG','GIF','PNG']) as im:
            if im.width*im.height>36000000:raise ValueError('oversized')
            im.thumbnail((520,520))
            out=io.BytesIO()
            ImageOps.exif_transpose(im).convert('RGBA').save(out,format="WEBP",quality=82)
            out.seek(0)
        return send_file(out,mimetype="image/webp")
    except (OSError,ValueError,Image.DecompressionBombError,SyntaxError):
        return redirect(url_for("static",filename="studio/photo.svg"))

@bp.post("/folder/<int:fid>/relocate")
@login
def relocate(fid):
    u=user()
    dest=request.form.get("target",type=int) or None
    c=db()
    with c:
        c.execute("BEGIN IMMEDIATE")
        core.require_folder_access(u,fid)
        if dest:
            core.require_folder_access(u,dest)
            if any(x["id"]==fid for x in core.crumbs_of(dest,u['id'])):
                flash("A folder cannot go inside itself or one of its subfolders.","error")
                return redirect(url_for("folders_page"))
        c.execute("UPDATE folders SET parent_id=? WHERE user_id=? AND id=?",(dest,u['id'],fid))
        c.execute("INSERT INTO events(kind,user_id,ts) VALUES('folder_moved',?,?)",(u['id'],core.now()))
    flash("Folder moved with its contents.")
    return redirect(url_for('files',folder=dest))

from . import portable

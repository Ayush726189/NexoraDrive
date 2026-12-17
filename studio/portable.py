"""Portable personal exports. Never extract a member to an archive-provided path."""
import hashlib
import json
import os
import shutil
import tempfile
import uuid
import zipfile
import re
from pathlib import Path
from flask import request, render_template, flash, send_file, redirect, url_for
from . import display_name
from . import bp, core, user, login, db, clean_name, PALETTE
from uploads import content_ok, reserved, pending_disk, chunk_size_for

INDEX="Nexora.json"
FORMAT="nexora-personal-1"
MAX_INDEX=16*1024*1024
MIB=1024**2

def unique(path,name,seen):
    base,ext=os.path.splitext(name)
    nm=path+name
    i=1
    while nm.casefold() in seen:
        nm=f"{path}{base} ({i}){ext}"
        i+=1
    seen.add(nm.casefold())
    return nm

def folder_tree(u,root):
    # Even a temporarily unlocked PIN folder must not end up in a plain-text ZIP.
    children={}
    for r in db().execute("SELECT * FROM folders WHERE user_id=? ORDER BY id",(u["id"],)):
        children.setdefault(r["parent_id"],[]).append(r)
    paths={None:"Drive/"}
    seen=set()
    dirs=[]
    stack=[None]
    while stack:
        parent=stack.pop()
        for r in children.get(parent,()):
            if r['id'] in paths or r['is_locked']:continue
            if root is not None and parent is None and r['id']!=root: continue
            nm=display_name(r['name'])[:100] or 'Folder'
            path=unique(paths[parent],nm,seen)+'/'
            paths[r['id']]=path
            stack.append(r['id'])
            dirs.append(dict(path=path,name=r['name'],color=r['color'] or '#488ef5',pinned=bool(r['pinned'])))
    return paths,dirs,seen

def overview(u):
    paths,dirs,_=folder_tree(u,None)
    files=size=skipped=0
    for r in db().execute("SELECT folder_id,size FROM files WHERE user_id=? AND deleted_at IS NULL",(u["id"],)):
        if r['folder_id'] not in paths:
            skipped+=1
        else:
            files+=1
            size+=r['size']
    return files,size,len(dirs),skipped

@bp.get("/backups")
@login
def backups():
    u=user()
    files,size,folders,skipped=overview(u)
    history=db().execute("SELECT kind,ts FROM events WHERE user_id=? AND kind IN ('backup_created','backup_restored') ORDER BY id DESC LIMIT 8",(u["id"],)).fetchall()
    return render_template("studio/backups.html",count=files,numfolders=folders,bytes=size,skipped=skipped,
                           history=history,maxbytes=core.MAX_UPLOAD,limit=core.fmt(core.MAX_UPLOAD))

def copy_bytes(src,dst,expected):
    # Older chunked uploads hash concatenated hex chunk digests. Portable ZIPs use raw SHA-256.
    chunk=chunk_size_for(expected)
    tree=hashlib.sha256()
    part=hashlib.sha256()
    digest=hashlib.sha256()
    n=0
    while True:
        b=src.read(min(MIB,chunk-(n%chunk)))
        if not b:break
        dst.write(b)
        digest.update(b)
        n+=len(b)
        part.update(b)
        if n%chunk==0:
            tree.update(part.hexdigest().encode())
            part=hashlib.sha256()
    if n%chunk:tree.update(part.hexdigest().encode())
    return digest.hexdigest(),tree.hexdigest(),n

def export_archive(out,u,root):
    paths,dirs,seen=folder_tree(u,root)
    if root is not None and root not in paths:raise ValueError
    c=db()
    tags={}
    for r in c.execute("""SELECT m.file_id,c.name FROM collection_files m JOIN collections c ON c.id=m.collection_id
                            WHERE c.user_id=?""",(u['id'],)):
        tags.setdefault(r[0],[]).append(r[1])
    manifest=dict(format=FORMAT,folders=dirs,files=[],created=core.now())
    with zipfile.ZipFile(out,'w',compression=zipfile.ZIP_STORED) as archive:
        for directory in dirs: archive.writestr(directory["path"],b"")
        for r in c.execute("""SELECT f.*,n.note FROM files f LEFT JOIN file_notes n ON n.file_id=f.id
                   WHERE f.user_id=? AND f.deleted_at IS NULL ORDER BY f.id""",(u["id"],)):
            folder=r["folder_id"]
            if folder not in paths or (root and folder is None): continue
            entry=unique(paths[folder],display_name(r['name']) or 'file.'+r['ext'],seen)
            with open(core.fpath(u["uuid"],r["stored"]),"rb") as src, archive.open(entry,"w",force_zip64=True) as dst:
                digest,chunk_digest,size=copy_bytes(src,dst,r["size"])
            if size!=r['size'] or (r["sha256"] and r["sha256"] not in (digest,chunk_digest)):raise ValueError
            manifest['files'].append(dict(path=entry,name=r['name'],favorite=bool(r['fav']),size=size,
                sha256=digest,note=r["note"] or "",collections=tags.get(r['id'],[])))
        index=json.dumps(manifest,ensure_ascii=False).encode()
        if len(index)>MAX_INDEX: raise ValueError
        archive.writestr(INDEX,index)

@bp.post("/backups/export")
@login
def export():
    u=user()
    root=request.form.get("folder",type=int)
    if request.form.get("folder") and not root:core.abort(400)
    out=tempfile.TemporaryFile()
    try:
        export_archive(out,u,root)
        out.seek(0)
        db().execute("INSERT INTO events(kind,user_id,ts) VALUES('backup_created',?,?)",(u["id"],core.now()))
        return send_file(out,as_attachment=True,download_name="Nexora-"+core.now()[:10]+".zip",mimetype="application/zip")
    except (ValueError,OSError,zipfile.LargeZipFile):
        out.close()
        flash("Backup could not be completed. Check file access, PIN protection and free disk space, or export a smaller root folder.","error")
        return redirect(url_for("studio.backups"))

def validate_index(z,site):
    info=z.getinfo(INDEX)
    if info.compress_type!=zipfile.ZIP_STORED or info.file_size>MAX_INDEX:raise ValueError
    data=json.loads(z.read(info))
    if data["format"]!=FORMAT:raise ValueError
    if not isinstance(data["files"],list) or not isinstance(data["folders"],list):raise ValueError
    paths={"Drive/"}
    total=0
    limit=int(float(site.get("max_file_gb") or 20)*core.GB)
    allowed=core.ALLOWED.intersection(site['allowed_types'].split(','))
    for d in data['folders']:
        p=d['path']
        if not p.endswith('/') or p in paths or p[:-1].rpartition('/')[0]+'/' not in paths:raise ValueError
        if not clean_name(d["name"],80):raise ValueError
        paths.add(p)
    files=set()
    for r in data["files"]:
        p=r['path']
        if p in files or p.rpartition('/')[0]+'/' not in paths or p.endswith('/'):raise ValueError
        files.add(p)
        entry=z.getinfo(p)
        if entry.compress_type!=zipfile.ZIP_STORED or entry.file_size!=r["size"] or entry.file_size>limit:raise ValueError
        total+=entry.file_size
        if total>core.MAX_UPLOAD:raise ValueError
        if not clean_name(r["name"],255) or display_name(r['name'])!=r['name'] or '.' not in r['name'] or r['name'].rsplit('.',1)[-1].lower() not in allowed:raise ValueError
        if not isinstance(r['note'],str) or len(r['note'])>2000:raise ValueError
        if not isinstance(r['collections'],list) or not all(clean_name(n) for n in r['collections']):raise ValueError
    return data,total

def check_room(u,n,stage):
    if core.used(u['id'])+reserved(u['id'])+n>u['quota']:raise OverflowError
    if stage:
        space=shutil.disk_usage(core.STORAGE).free-pending_disk()
        if space<n+int(float(core.S().get("disk_reserve_gb") or 1)*core.GB):raise OverflowError

def restore_archive(source,u):
    base=Path(core.STORAGE)/"users"/u["uuid"]
    (base/"files").mkdir(exist_ok=True,parents=True)
    c=db()
    with tempfile.TemporaryDirectory(dir=base) as scratch, zipfile.ZipFile(source) as archive:
        data,total=validate_index(archive,core.S())
        check_room(u,total,True)
        for r in data['files']:
            r['blob']=uuid.uuid4().hex
            r['ext']=r['name'].rsplit('.',1)[-1].lower()
            with archive.open(r['path']) as src, open(Path(scratch)/r['blob'],'x+b') as dst:
                digest,chunk_digest,size=copy_bytes(src,dst,r["size"])
                r["chunks"]=chunk_digest
                dst.seek(0)
                if digest!=r['sha256'] or size!=r['size'] or not content_ok(r["ext"],dst.read(16)):raise ValueError
        moved=[]
        try:
            with c:
                c.execute("BEGIN IMMEDIATE")
                check_room(u,total,False)
                stamp=core.now()
                uid=u["id"]
                root=c.execute("INSERT INTO folders(user_id,name,created) VALUES(?,?,?)",
                    (uid,"Restored "+stamp.replace(":","-")+" "+uuid.uuid4().hex[:5],stamp)).lastrowid
                paths={"Drive/":root}
                for d in data['folders']:
                    parent=paths[d['path'][:-1].rpartition('/')[0]+'/']
                    color=d.get('color')
                    if not isinstance(color,str) or not re.fullmatch('#[0-9a-fA-F]{6}',color):color='#488ef5'
                    paths[d['path']]=c.execute("INSERT INTO folders(user_id,parent_id,name,color,created) VALUES(?,?,?,?,?)",
                        (uid,parent,clean_name(d['name'],80),color,stamp)).lastrowid
                for r in data['files']:
                    dest=core.fpath(u['uuid'],r['blob'])
                    os.replace(Path(scratch)/r['blob'],dest)
                    moved.append(dest)
                    parent=paths[r['path'].rpartition('/')[0]+'/']
                    fid=c.execute("""INSERT INTO files(user_id,folder_id,name,stored,size,ext,created,fav,sha256)
                        VALUES(?,?,?,?,?,?,?,?,?)""",(uid,parent,r['name'],r['blob'],r['size'],r['ext'],stamp,int(bool(r.get('favorite'))),r['chunks'])).lastrowid
                    if r['note']:c.execute("INSERT INTO file_notes VALUES(?,?)",(fid,r['note']))
                    for name in set(r['collections']):
                        c.execute("INSERT OR IGNORE INTO collections(user_id,name,color,created) VALUES(?,?,?,?)",(uid,name,PALETTE['Blue'],stamp))
                        cid=c.execute("SELECT id FROM collections WHERE user_id=? AND name=?",(uid,name)).fetchone()[0]
                        c.execute("INSERT OR IGNORE INTO collection_files VALUES(?,?)",(cid,fid))
                c.execute("INSERT INTO events(kind,user_id,ts) VALUES('backup_restored',?,?)",(uid,stamp))
                core.snap_usage(uid)
            return root
        except Exception:
            for p in moved:Path(p).unlink(missing_ok=True)
            raise

@bp.post("/backups/restore")
@login
def restore():
    source=request.files.get("backup")
    if not source:core.abort(400)
    try:
        root=restore_archive(source.stream,user())
    except OverflowError:
        flash("Insufficient drive or server space. No files were restored.","error")
    except (ValueError,TypeError,KeyError,AttributeError,RuntimeError,RecursionError,zipfile.BadZipFile,EOFError,OSError):
        flash("Unable to restore this backup. Check the ZIP, its file types and your upload limits. Nothing was replaced.","error")
    else:
        flash("Backup restored to a new folder.")
        return redirect(url_for('files',folder=root))
    return redirect(url_for('studio.backups'))

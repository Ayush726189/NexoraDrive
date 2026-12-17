"""Tests for the Studio workspace, independent of any real install."""
import os, tempfile, io, json, zipfile
from pathlib import Path
from PIL import Image
tmp=tempfile.TemporaryDirectory()
root=Path(tmp.name)
os.environ.update(NEXORA_DB=str(root/'test.db'), NEXORA_BACKUPS=str(root/'backup'), NEXORA_STORAGE=str(root/'storage'),NEXORA_ADMIN_PASS='TestInstall123')
import app as A
A.app.testing=True

def check(name,value):
    assert value,name
    print("PASS",name)

def post(client,path,**data):
    with client.session_transaction() as sess:
        data["csrf"]=sess["csrf"]
    return client.post(path,data=data)

def signup(name):
    c=A.app.test_client()
    c.get('/register')
    post(c,'/register',username=name,email=name+'@example.com',password='TestInstall123',confirm='TestInstall123',
         full_name='Test User',terms='1',plan='FREE')
    c.get('/login')
    assert post(c,'/login',ident=name,password='TestInstall123').location.endswith('/dashboard')
    c.get('/dashboard')
    return c

def one(query,*args):
    with A.app.app_context(): return A.db().execute(query,args).fetchone()[0]

def upload(name,blob,folder=''):
    post(a,'/upload',folder=str(folder),files=(io.BytesIO(blob),name))
    return one('select id from files where name=?',name)

def restore(data):
    return post(b,'/backups/restore',backup=(io.BytesIO(data),'backup.zip'))

a=signup('first001')
b=signup('second001')
uid=one("select id from users where username='first001'")
uid2=one("select id from users where username='second001'")
post(a,'/folder/new',name='Design')
folder=one("select id from folders")
post(a,'/folder/new',name='Archive',parent=folder)
sub=one("select id from folders where name='Archive'")
post(a,'/folder/new',name='Confidential')
pin=one("select id from folders where name='Confidential'")
post(a,f'/folder/{folder}/relocate',target=sub)
check('Cycle prevented',one('select parent_id from folders where id=?',folder)==None)
check('Folder isolated',post(b,f'/folder/{folder}/relocate').status_code==404)
post(a,f'/folder/{sub}/relocate',target='')
check('Subfolder moved to root',one('select parent_id from folders where id=?',sub)==None)
post(a,f'/folder/{sub}/relocate',target=folder)
fid=upload("memo.txt",b"hello",sub)
trash=upload("trash.txt",b"old")
post(a,f'/file/{trash}/delete')
photo=io.BytesIO()
Image.new("RGB",(720,640),'blue').save(photo,'PNG')
pic=upload("image.png",photo.getvalue())
protected=upload('private.txt',b'protected',pin)
post(a,f'/file/{pic}/fav')
with A.app.app_context(): A.db().execute("UPDATE folders SET is_locked=1 WHERE id=?",(pin,))
post(a,'/collections',name='April',color='#2366ef')
cid=one('select id from collections')
check('Bulk add',post(a,'/collections/add',ids=[fid,pic],cid=cid).json['ok'])
check('Membership has no impact on quota',one('select count(*) from files')==4)
check('Unique memberships',post(a,'/collections/add',ids=[fid],cid=cid).json['ok'] and one('select count(*) from collection_files')==2)
check('Other account cannot view collection',b.get(f'/files?collection={cid}').status_code==404)
check('Other account cannot edit collection',post(b,'/collections',action='remove',cid=cid).status_code==404)
check('Display correct items','memo.txt' in a.get(f'/files?collection={cid}').text)
check('Gallery includes photos','image.png' in a.get('/gallery?kind=image&fav=1').text and 'image.png' not in a.get('/gallery?kind=video').text)
thumb=a.get('/studio/thumb/'+str(pic))
check('WebP thumbnails',thumb.mimetype=='image/webp' and Image.open(io.BytesIO(thumb.data)).width==520)
check('Other account cannot load thumbnails',b.get('/studio/thumb/'+str(pic)).status_code==404)
check('Private notes',post(a,f'/studio/item/{fid}',note='Lemon project').json['ok'])
check('Search notes','memo.txt' in a.get('/files?q=lemon').text and 'memo.txt' in a.get('/studio/find?q=lemon').text)
check('Search scopes',not b.get('/studio/find?q=lemon').json['results'] and not a.get('/studio/find?q=private').json['results'])
check('Other user cannot edit notes',post(b,f'/studio/item/{fid}',note='test').status_code==404)
check('Folder export scoped',zipfile.ZipFile(io.BytesIO(post(a,'/backups/export',folder=folder).data)).namelist()==['Drive/Design/','Drive/Design/Archive/','Drive/Design/Archive/memo.txt','Nexora.json'])
check('Other account cannot export folder',post(b,'/backups/export',folder=folder).location.endswith('/backups'))
with a.session_transaction() as ses:ses[f'unlock_{pin}']='2099-01-01 00:00:00'
data=post(a,'/backups/export').data
z=zipfile.ZipFile(io.BytesIO(data))
check('Folder hierarchy and content',z.read('Drive/Design/Archive/memo.txt')==b'hello')
check('Trash and PIN folders excluded even after unlock',all('private' not in n and 'Confidential' not in n and 'trash' not in n for n in z.namelist()))
check('Invalid ZIP rejected',restore(b'Invalid').location.endswith('/backups'))
bad=io.BytesIO()
with zipfile.ZipFile(bad,'w') as zz:
    for n in z.namelist():
        zz.writestr(n,b'other' if n.endswith('memo.txt') else z.read(n))
check('Corrupt backup rejected',restore(bad.getvalue()).location.endswith('/backups'))
check('Nothing imported after failure',one('select count(*) from folders where user_id=?',uid2)==0)
with A.app.app_context(): A.db().execute("UPDATE users SET custom_quota=1 WHERE id=?",(uid2,))
check('Insufficient quota rejected',restore(data).location.endswith('/backups') and one('select count(*) from files where user_id=?',uid2)==0)
with A.app.app_context(): A.db().execute("UPDATE users SET custom_quota=NULL WHERE id=?",(uid2,))
result=restore(data)
check('Backup restored to a separate folder','folder=' in result.location and one('select count(*) from files where user_id=?',uid2)==2)
check('Private notes restored','memo.txt' in b.get('/files?q=Lemon').text)
check('Stars restored','image.png' in b.get('/files?view=fav').text)
check('Collections restored',one('select count(*) from collection_files m join collections c on c.id=m.collection_id where c.user_id=?',uid2)==2)
check('No overwrites on repeat restore','folder=' in restore(data).location and one('select count(*) from files where user_id=?',uid2)==4)
post(a,'/collections',cid=cid,action='remove')
check('Collection deletion preserves files',a.get(f'/file/{fid}/download').data==b'hello')
post(a,"/folders/batch",names=chr(10).join(["Item "+str(x) for x in range(78)]+["Item 1","पढ़ाई"]))
check('Skip duplicate names',one("select count(*) from folders where name='Item 1'")==1)
check('Folders paginate', 'Page 2 of 3' in a.get('/folders?page=2').text)
check('Unicode folder', 'पढ़ाई' in a.get('/folders?q=पढ़ाई').text)
client_name='मेरा काम.txt'
with a.session_transaction() as s: headers={'X-CSRF-Token':s['csrf']}
tick=a.post('/upload/init',json=dict(name=client_name,size=7,relpath='पढ़ाई/'+client_name),headers=headers)
path='/upload/'+tick.json['id']
a.post(path+'/chunk/0',headers=headers,data=b'content')
tick2=a.post('/upload/init',json=dict(name=client_name,size=7,relpath='पढ़ाई/'+client_name),headers=headers)
check('Folder upload resumes',tick2.json['id']==tick.json['id'] and tick2.json['resumed'])
check('Unicode file uploaded',a.post(path+'/complete',headers=headers).status_code==200 and client_name in a.get('/files?view=files').text)
chunked=post(a,'/backups/export')
check('Chunked uploads back up with Unicode paths',zipfile.ZipFile(io.BytesIO(chunked.data)).read('Drive/पढ़ाई/'+client_name)==b'content')
check('Chunked backup can be restored', 'folder=' in restore(chunked.data).location)
check('Insights limited to administrators',a.get('/admin/insights').status_code in (302,403))
admin=A.app.test_client()
admin.get('/admin/login')
post(admin,'/admin/login',ident='admin',password='TestInstall123')
admin.get('/admin/password')
post(admin,'/admin/password',old='TestInstall123',new='UpdatedFixturePassword132')
check('Admin insights', 'Drive insights' in admin.get('/admin/insights').text)
check('Aggregated CSV', 'backup_restored,3' in admin.get('/admin/insights?days=7&export=csv').text)
print('ALL STUDIO TESTS PASSED')

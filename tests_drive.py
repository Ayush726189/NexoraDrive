"""Regression tests for the new workspace. All data lives in an isolated directory."""
import tempfile, os, io
from pathlib import Path
tmp = tempfile.TemporaryDirectory()
root = Path(tmp.name)
os.environ.update(NEXORA_DB=str(root/'db.sqlite'), NEXORA_STORAGE=str(root/'storage'),
    NEXORA_BACKUPS=str(root/'backups'), NEXORA_ADMIN_USER='testadmin', NEXORA_ADMIN_PASS='FixtureOnly-123')
import app as A
A.app.testing = True
def post(client,path,**data):
    with client.session_transaction() as s:
        data["csrf"] = s["csrf"]
    return client.post(path,data=data)
def signup(name):
    c=A.app.test_client()
    c.get('/register')
    post(c,'/register',username=name,email=name+'@example.com',password='SamplePassword1',confirm='SamplePassword1',
        full_name='Test User',terms='1',plan='FREE')
    c.get('/login')
    assert post(c,'/login',ident=name,password='SamplePassword1').location.endswith('/dashboard')
    c.get('/dashboard')
    return c
def first(query):
    with A.app.app_context():
        return A.db().execute(query).fetchone()[0]
def check(label,value):
    assert value, label
    print('PASS',label)
user=signup('tester001')
other=signup('tester002')
post(user,'/folder/new',name='Artwork')
fid=first("SELECT id FROM folders WHERE name='Artwork'")
folder='/folder/'+str(fid)
check('Other accounts cannot organize a folder',post(other,folder+'/organize',action='pin').status_code==404)
post(user,folder+'/organize',action='pin')
post(user,folder+'/organize',action='edit',name='Design',color='#21aaee')
check('Pin, rename and recolor', '#21aaee' in user.get('/dashboard').text and 'Design' in user.get('/folders?q=des').text)
check('Folder search filters results', 'Design' not in user.get('/folders?q=other').text)
post(user,'/upload',folder=str(fid),files=(io.BytesIO(b'first draft'),'brief.txt'))
item=first("SELECT id FROM files WHERE name='brief.txt'")
fileurl=f'/file/{item}/download'
check('Text preview',user.get(fileurl+'?inline=1').data==b'first draft')
check('Preview excluded from downloads',first("SELECT count(*) FROM events WHERE kind='download'")==0)
with A.app.app_context():
    db=A.db()
    db.execute("UPDATE users SET plan='PRO' WHERE username='tester001'")
    db.execute("INSERT INTO grants(user_id, plan,reason,admin,ts) SELECT id,'PRO','Test','testadmin',? FROM users WHERE username='tester001'",(A.now(),))
for url in ('/dashboard','/files','/monitor','/shares','/vault','/storage','/tools','/tools/duplicates','/appearance'):
    r=user.get(url)
    check('Pro page '+url, r.status_code==200 and 'Pro tools' in r.text)
post(user,folder+'/lock',pin='6789')
check('Private folder hidden in web views',all('brief.txt' not in user.get(url).text for url in ('/dashboard','/files?view=files','/files?view=recent')))
check('Folder access required for download',user.get(fileurl).status_code in [403,404])
device=A.app.test_client(use_cookies=False)
api='/api/desktop/v1'
r=device.post(api+'/auth/login',json={'username':'tester001','password':'SamplePassword1','device_id':'sample-device-01','app_version':'1.0.0'})
check('Desktop API login',r.status_code==200 and r.json.get('access_token'))
headers={'Authorization':'Bearer '+r.json['access_token']}
check('Desktop API list',device.get(api+'/fs/list',headers=headers).status_code==200)
check('Desktop respects folder protection',device.get(api+'/fs/download/'+str(item),headers=headers).status_code in [403,404])
ticket=device.post('/upload/init',json={'name':'memo.txt','size':4},headers=headers)
check('Desktop transfer authorized',ticket.status_code==200)
path='/upload/'+ticket.json['id']
check('Desktop upload chunk',device.post(path+'/chunk/0',data=b'memo',headers=headers).status_code==200)
check('Desktop upload complete',device.post(path+'/complete',headers=headers).status_code==200)
post(user,folder+'/unlock' ,pin='6789')
check('Folder unlock restores access',user.get(fileurl).data==b'first draft')
post(user,'/share/create',file_id=str(item),allow_preview='1',password='sample-pass',expires_days='1')
share='/s/'+first('SELECT token FROM share_links')
guest=A.app.test_client()
gate=guest.get(share)
check('Share gate includes a form token','name="csrf" value=' in gate.text)
check('Password unlock', 'brief.txt' in post(guest,share,password='sample-pass').text)
check('Preview-only link',guest.get(share+'?action=download&inline=1').data==b'first draft' and guest.get(share+'?action=download').status_code==403)
check('Sharing permission unchanged after preview',first('SELECT download_count FROM share_links')==0)
print('ALL WORKSPACE TESTS PASSED')

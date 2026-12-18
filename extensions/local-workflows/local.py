import os,sys,time,json,sqlite3,subprocess as sp,hashlib,base64,re,uuid,shutil,msvcrt,contextlib,zipfile,platform
from pathlib import Path
R=Path(__file__).resolve().parent
DB=R/'tasks.db'
W=R/'work'
W.mkdir(exist_ok=True)
LIMIT=256*1024**2
BLOCK=24576
now=lambda:int(time.time())
sha=lambda b:hashlib.sha256(b).hexdigest()
def digest(p):
 with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
def check(v,code):
 if not v:raise ValueError(code)
@contextlib.contextmanager
def db():
 with contextlib.closing(sqlite3.connect(DB,timeout=10)) as d:
  d.row_factory=sqlite3.Row
  with d:
   d.execute('begin immediate')
   yield d
def init():
 with db() as d:
  d.executescript("""create table if not exists grants(project primary key,rev,mode,root);
create table if not exists jobs(id primary key,request unique,source,project,rev,mode,session,state,created,start,finish,beat,rc,error,data,manifest,cancel default 0);
create table if not exists events(id,at,state,detail);
create table if not exists uploads(id primary key,name,size,hash,ready);
""")
def state(d,i,s,msg='',rc=None):
 t=now()
 d.execute('insert into events values(?,?,?,?)',(i,t,s,msg))
 d.execute('update jobs set state=?,beat=?,error=?,rc=coalesce(?,rc) where id=?',(s,t,msg,rc,i))
 if s in ('completed','cancelled','failed','interrupted','uncertain'):
  d.execute('update jobs set finish=? where id=?',(t,i))
def resources():
 import ctypes
 a=(ctypes.c_ulonglong*8)();a[0]=64
 ctypes.windll.kernel32.GlobalMemoryStatusEx(ctypes.byref(a))
 def cpu():
  x=[ctypes.c_ulonglong() for _ in range(3)]
  ctypes.windll.kernel32.GetSystemTimes(*[ctypes.byref(v) for v in x])
  return x[0].value,x[1].value+x[2].value
 i,t=cpu();time.sleep(.12);j,u=cpu()
 info=dict(cpu=round(100*(1-(j-i)/max(1,u-t))),free_ram=a[2],free_disk=shutil.disk_usage(R).free,gpu=None)
 try:
  v=sp.check_output([str(Path(os.environ['SystemRoot'])/'System32/nvidia-smi.exe'),'--query-gpu=utilization.gpu,memory.used,memory.free','--format=csv,noheader,nounits'],timeout=3,creationflags=sp.CREATE_NO_WINDOW).decode().splitlines()[0]
  info['gpu']=dict(zip(['percent','used_MiB','free_MiB'],map(int,v.split(','))))
 except Exception:pass
 return info
def get(d,i):
 j=d.execute('select * from jobs where id=?',(i,)).fetchone()
 check(j,'unknown_task')
 return j
def auth(d,j):
 g=d.execute('select * from grants where project=? and rev=?',(j['project'],j['rev'])).fetchone()
 check(g,'revoked')
 return g
def safe(p):
 check(p.is_file() and p.resolve()==p and p.stat().st_nlink==1,'unsafe_file')
 return p
def unpack(p,out):
 with zipfile.ZipFile(p) as z:
  files=z.infolist()
  check(len(files)<=500 and sum(f.file_size for f in files)<=LIMIT,'archive_limit')
  for f in files:
   parts=f.filename.rstrip('/').split('/')
   check(all(re.fullmatch('[A-Za-z0-9_.-]{1,100}',x) and not x.endswith('.') and not Path(x).is_reserved() for x in parts) and (f.external_attr>>28)!=10,'unsafe_zip')
   if f.is_dir():continue
   dest=out.joinpath(*parts);dest.parent.mkdir(parents=True,exist_ok=True)
   with dest.open('xb') as o,z.open(f) as src:shutil.copyfileobj(src,o)
def transfer(d,j,a):
 i=j['id'];p=W/i/'input.bin';u=d.execute('select * from uploads where id=?',(i,)).fetchone()
 check(j['state']=='waiting_dependency','closed')
 name=a['name'];size=a['size'];h=a['sha256']
 check(re.fullmatch(r'[\w.-]{1,100}',name) and 0<=size<=LIMIT and re.fullmatch('[0-9a-f]{64}',h),'invalid_file')
 if not u:d.execute('insert into uploads values(?,?,?,?,0)',(i,name,size,h))
 else:check((name,size,h)==tuple(u)[1:4],'conflict')
 b=base64.b64decode(a['chunk'],validate=True);pos=a['offset']
 check(0<=pos and pos+len(b)<=size and len(b)<=BLOCK,'range')
 if not p.exists():p.touch()
 with safe(p).open('r+b') as f:
  n=f.seek(0,2)
  if pos==n:
   check(shutil.disk_usage(W).free>2**31+len(b),'disk_low')
   f.write(b);f.flush();os.fsync(f.fileno());n+=len(b)
  elif pos<n:
   f.seek(pos);check(f.read(len(b))==b,'chunk_conflict')
 if n==size:
  if digest(p)!=h:
   p.unlink();return dict(error='checksum',offset=0)
  d.execute('update uploads set ready=1 where id=?',(i,))
 return dict(offset=n,verified=n==size)
def api(a):
 op=a['op'];i=a.get('task_id','')
 if op=='health':
  info=resources()
  with db() as d:return dict(version='0.4-local.3',host=platform.node(),resources=info,projects=[dict(x) for x in d.execute('select project,mode from grants')],recent=[dict(x) for x in d.execute('select id,state,project from jobs order by rowid desc limit 20')],block=BLOCK,limit=LIMIT)
 with db() as d:
  if op=='submit':
   req=a['request_id'];check(re.fullmatch('[0-9a-f]{32}',req),'bad_request')
   check(isinstance(a['source'],str) and isinstance(a.get('prompt',''),str),'invalid')
   data=json.dumps(a,sort_keys=True)
   old=d.execute('select * from jobs where request=?',(req,)).fetchone()
   if old:
    check(old['data']==data,'id_conflict');return dict(task_id=old['id'],state=old['state'])
   g=d.execute('select * from grants where project=?',(a['project'],)).fetchone()
   check(g,'needs_local_grant')
   check(g['mode']!='animation' or not a.get('upload'),'no_upload')
   check(isinstance(a['project'],str),'invalid_project')
   check(0<len(a['source'])<=100 and len(data)<30000,'invalid')
   check(g['mode']=='codex' or not a.get('prompt'),'fixed_tool')
   check(g['mode']!='codex' or a.get('prompt','').strip(),'missing_prompt')
   check(d.execute('select count(*) from jobs where finish is null').fetchone()[0]<16,'queue_full')
   check(shutil.disk_usage(W).free>2**31,'disk_low')
   i=uuid.uuid4().hex;(W/i).mkdir()
   d.execute('insert into jobs(id,request,source,project,rev,mode,session,created,data) values(?,?,?,?,?,?,?,?,?)',(i,req,a['source'],g['project'],g['rev'],g['mode'],uuid.uuid4().hex,now(),data))
   state(d,i,'accepted');state(d,i,'waiting_dependency' if a.get('upload') else 'queued')
  j=get(d,i)
  if op=='cancel' and not j['finish']:
   d.execute('update jobs set cancel=1 where id=?',(i,))
   if j['state'] not in ('claimed','running','uploading'):state(d,i,'cancelled')
  if op in ('put','commit','get','verify'):
   auth(d,j)
   if op=='put':return transfer(d,j,a)
   if op=='commit' and j['state']=='waiting_dependency':
    check(d.execute('select 1 from uploads where id=? and ready=1',(i,)).fetchone(),'incomplete')
    state(d,i,'queued')
   if op in ('get','verify'):
    check(j['state']=='completed','unavailable')
    m=json.loads(j['manifest']);p=safe(W/i/m['name'])
    if op=='verify':return dict(verified=digest(p)==m['sha256'],**m)
    offset=a['offset'];check(0<=offset<=m['size'],'range')
    with p.open('rb') as f:f.seek(offset);b=f.read(BLOCK)
    return dict(offset=offset,chunk=base64.b64encode(b).decode(),chunk_sha256=sha(b),**m)
  j=get(d,i)
  result=dict(j);result.pop('data');result['task_id']=i;result['delivery']='not_confirmed'
  result['events']=[list(x) for x in d.execute('select at,state,detail from events where id=? order by rowid desc limit 30',(i,))]
  if j['manifest']:result['manifest']=json.loads(j['manifest'])
  if j['state']=='waiting_dependency':
   p=W/i/'input.bin';result['offset']=p.stat().st_size if p.exists() else 0
 if result['state']=='queued' or (result['state'] in ('running','claimed','uploading') and now()-result['beat']>30):wake()
 return result
def wake():
 sp.Popen([sys.executable,'-I','-B',str(R/'local.py'),'drain'],cwd=R,stdin=sp.DEVNULL,stdout=sp.DEVNULL,stderr=sp.DEVNULL,creationflags=sp.CREATE_NO_WINDOW|sp.CREATE_NEW_PROCESS_GROUP,env=clean())
def clean():
 return {k:v for k,v in os.environ.items() if k.upper() in 'USERPROFILE HOME SYSTEMROOT WINDIR USERNAME USERDOMAIN LOCALAPPDATA APPDATA PROGRAMDATA PROGRAMFILES PROGRAMFILES(X86) COMSPEC TEMP TMP PATH PATHEXT HOMEDRIVE HOMEPATH SYSTEMDRIVE NUMBER_OF_PROCESSORS'.split()}

def run(j,g):
 i=j['id'];p=W/i;mode=j['mode'];a=json.loads(j['data']);env=clean()
 def command(cmd,root=p,inp=None):
  with db() as d:
   auth(d,j);check(not get(d,i)['cancel'],'cancelled')
   state(d,i,'running',Path(cmd[0]).name)
  with (p/'run.log').open('ab') as log:
   proc=sp.Popen(cmd,cwd=root,stdout=log,stderr=sp.STDOUT,stdin=sp.PIPE if inp else sp.DEVNULL,env=env,creationflags=sp.CREATE_NO_WINDOW)
   try:
    if inp:proc.stdin.write(inp);proc.stdin.close()
    while proc.poll() is None:
     with db() as d:
      auth(d,j);check(not get(d,i)['cancel'],'cancelled')
      check(now()-j['start']<14400,'timeout')
      d.execute('update jobs set beat=? where id=?',(now(),i))
     time.sleep(.5)
   finally:
    if proc.poll() is None:
     sp.run([os.environ['SystemRoot']+'\\System32\\taskkill.exe','/PID',str(proc.pid),'/T','/F'],capture_output=True)
     proc.wait(timeout=8)
   with db() as d:d.execute('update jobs set rc=? where id=?',(proc.returncode,i))
   check(proc.returncode==0,'exit_'+str(proc.returncode))
 with db() as d:u=d.execute('select * from uploads where id=?',(i,)).fetchone()
 if mode=='animation':check(not u,'no_upload')
 if u:
  check(digest(safe(p/'input.bin'))==u['hash'],'checksum')
  if u['name'].lower().endswith('.zip'):unpack(p/'input.bin',p/'expanded')
 else:(p/'input.bin').write_text('TinyOps Python test',encoding='utf8')
 config=json.loads((R/'tools.json').read_text(encoding='utf8'))
 def tool(name):
  path,h=config[name];check(digest(safe(Path(path)))==h,'tool_changed');return path
 if mode=='animation':
  scene=a.get('scene','forge');desc=a.get('description','');seed=a.get('seed',27)
  check(scene in ('forge','carry','free') and isinstance(desc,str) and len(desc)<=600 and type(seed)==int and 0<=seed<2147483648,'invalid_animation')
  check(not u and (scene!='free' or len(desc.strip())>=4),'input')
  cfg=dict(KIMODO_HOME=config['home'],BLENDER=tool('blender'),FFMPEG=tool('ffmpeg'),ANIMATION_RUNS=str(R/'runs'),PYTHONUTF8='1')
  env.update(cfg)
  root=Path(g['root'])
  pins=config['pins']
  for n,h in pins.items():
   fp=Path(cfg[n.upper()]) if n in ('blender','ffmpeg') else root/n
   check(digest(safe(fp))==h,'animation_changed')
  py=Path(tool('python'))
  args=[str(py),'-I','-X','utf8',str(root/'run.py'),i,'--scene',scene,'--seed',str(seed)]
  if desc:args.append('--prompt='+desc)
  command(args)
  run=Path(cfg['ANIMATION_RUNS'])/i
  hashes=json.loads((run/'done.json').read_text())
  outdir=Path.home()/'Downloads'/'TinyOps-Animation'/i
  outdir.mkdir(parents=True)
  out=p/'animation.zip'
  with zipfile.ZipFile(out,'x',zipfile.ZIP_DEFLATED) as z:
   for n in ('01_Kimodo_Raw.mp4','02_Character.mp4','03_Motion.bvh','04_Motion.npz','05_Character.blend','06_Report.json'):
    f=safe(run/'delivery'/n)
    check(digest(f)==hashes[n],'media_checksum')
    shutil.copyfile(f,outdir/n);check(digest(outdir/n)==hashes[n],'copy_checksum')
    z.write(outdir/n,n)
  with zipfile.ZipFile(out) as z:check(z.testzip() is None,'archive')
  publish(j,out,'application/zip');return
 if mode in ('codex','proof'):
  root=Path(g['root']) if mode=='codex' else Path(os.environ['LOCALAPPDATA'])/'TinyOps-Projects'/'acceptance'/i
  if mode=='proof':root.mkdir()
  if mode=='proof':a['prompt']='In this empty directory only use Python to write proof.json containing a JSON object with the single key product set to 37 times 19 as an integer. Read it back with Python. No other files. Return the number.'
  check(root.resolve(strict=True)==root,'root_changed')
  if u:
   dest=root/('incoming-'+i);dest.mkdir();shutil.copyfile(p/'input.bin',dest/'input.bin')
  prompt='Only work in this project. Never expose credentials. Report validation and any required local approval. '+('Input: incoming-'+i+'/input.bin. ' if u else '')+a['prompt']
  command([tool('codex'),'exec','-c','approval_policy="never"','-c','sandbox_mode="workspace-write"','-c','windows.sandbox="unelevated"','--ignore-user-config','--skip-git-repo-check','--sandbox','workspace-write','--disable','multi_agent','--output-last-message',str(p/'review.txt'),'-'],root,prompt.encode())
  header=(p/'run.log').open('rb').read(4096).decode('utf8','replace')
  match=re.search(r'(?m)^session id: ([0-9a-f-]{36})',header)
  if match:
   with db() as d:d.execute('update jobs set session=? where id=?',(match[1],i))
  check('approval: never' in header and 'sandbox: workspace-write' in header,'policy_mismatch')
  if mode=='proof':
   check(json.loads(safe(root/'proof.json').read_text(encoding='utf-8-sig'))=={'product':703},'proof_failed')
   out=p/'proof.json';out.write_text('{"product":703}',encoding='ascii')
   publish(j,out,'application/json');return
  with db() as d:state(d,i,'waiting_approval','review_local_output')
  return
 if mode=='python':
  command([tool('python'),'-I',str(R/'job.py'),'process'])
  out=p/'result.json';mime='application/json'
  check(json.loads(out.read_text(encoding='utf8'))['sha256']==digest(p/'input.bin'),'invalid_result')
 elif mode=='video':
  command([tool('blender'),'-b','--factory-startup','--disable-autoexec','--python-exit-code','1','--python',str(R/'job.py')])
  out=p/'orbit.mp4';mime='video/mp4'
  command([tool('ffmpeg'),'-v','error','-framerate','24','-i','%03d.png','-c:v','libx264','-threads','3','-pix_fmt','yuv420p','-movflags','+faststart',out.name])
  command([tool('ffmpeg'),'-v','error','-xerror','-i',out.name,'-f','null','-'])
 else:raise ValueError('mode')
 publish(j,out,mime)
def publish(j,out,mime):
 i=j['id'];n=safe(out).stat().st_size;check(0<n<=LIMIT,'size')
 m=dict(name=out.name,size=n,sha256=digest(out),mime=mime)
 with db() as d:
  auth(d,j);check(not get(d,i)['cancel'],'cancelled')
  state(d,i,'uploading','verified_local')
  d.execute('update jobs set manifest=? where id=?',(json.dumps(m),i))
  state(d,i,'completed');d.execute('update jobs set error=NULL where id=?',(i,))
def drain():
 with (R/'lock').open('a+b') as lock:
  lock.seek(0)
  try:msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
  except OSError:return
  with db() as d:
   for j in d.execute("select id from jobs where state in ('claimed','running','uploading')").fetchall():state(d,j[0],'uncertain','lost_worker')
  while True:
   with db() as d:
    j=d.execute("select * from jobs where state='queued' order by rowid limit 1").fetchone()
    if not j:return
    i=j['id']
    try:g=auth(d,j)
    except ValueError:state(d,i,'failed','revoked');continue
    state(d,i,'claimed');d.execute('update jobs set start=? where id=?',(now(),i));j=get(d,i)
   try:
    res=resources()
    check(res['free_disk']>2**31,'disk_low')
    check(res['free_ram']>1024**3 and res['cpu']<98,'resource_busy')
    run(j,g)
   except Exception as e:
    msg=str(e) if type(e)==ValueError and re.fullmatch(r'[\w-]{1,45}',str(e)) else type(e).__name__
    with db() as d:state(d,i,'cancelled' if msg=='cancelled' else 'uncertain' if msg in ('timeout','TimeoutExpired') else 'failed',msg)
def admin(args):
 op,*v=args
 if op=='drain':return drain()
 if op=='health':return print(api({'op':'health'}))
 if op in ('interactive','export'):
  i=v[0]
  with db() as d:j=get(d,i);g=auth(d,j)
  check(j['mode']=='codex' and j['state']=='waiting_approval','not_pending')
  root=Path(g['root']);check(root.resolve(strict=True)==root,'root_changed')
  if op=='interactive':
   path,h=json.loads((R/'tools.json').read_text(encoding='utf8'))['codex']
   check(digest(safe(Path(path)))==h,'tool_changed')
   return sp.run([path,'--sandbox','workspace-write','--ask-for-approval','on-request','resume',j['session']],cwd=root,env=clean()).returncode
  import mimetypes
  src=safe(root/v[1]);check(src.is_relative_to(root) and 0<src.stat().st_size<=LIMIT and re.fullmatch(r'[\w.-]{1,100}',src.name),'unsafe_export')
  print(src,src.stat().st_size,digest(src))
  check(input('Confirm verified result and release only this file? YES: ')=='YES','declined')
  out=W/i/src.name;check(not out.exists(),'name_collision')
  shutil.copyfile(src,out);check(digest(out)==digest(src),'changed')
  publish(j,out,mimetypes.guess_type(src.name)[0] or 'application/octet-stream');return
 if op=='review':
  i,=v
  with db() as d:j=get(d,i);g=auth(d,j)
  check(j['state']=='waiting_approval','not_pending')
  p=W/i/'review.txt'
  print('Review locally:',p,'Project:',g['root'])
  if input('Release this report to the private bridge? YES: ')=='YES':publish(j,p,'text/plain')
  return
 name=v[0];check(re.fullmatch('[a-z0-9-]{1,40}',name),'name')
 if op=='grant':
  mode=v[1];check(mode in ('codex','python','video','proof','animation'),'mode')
  root=Path(v[2]).resolve(strict=True) if mode=='codex' else W
  if mode=='animation':
   root=R/'animation'
   check((R/'tools.json').is_file(),'configure_first')
  if mode=='codex':
   check(not R.is_relative_to(root),'unsafe_root')
   check(root.is_dir() and len(root.parts)>=3 and not root.is_relative_to(R) and not R.is_relative_to(root) and not str(root).startswith('\\\\'),'root')
   check(input('Grant private bridge workspace-write to '+str(root)+'? Type YES: ')=='YES','declined')
  with db() as d:d.execute('insert or replace into grants values(?,?,?,?)',(name,uuid.uuid4().hex,mode,str(root)))
 elif op=='revoke':
  with db() as d:d.execute('delete from grants where project=?',(name,))
if __name__=='__main__':
 init();admin(sys.argv[1:])




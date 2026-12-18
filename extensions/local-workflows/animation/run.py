import os,sys,json,hashlib,shutil,subprocess as sp,time,msvcrt,re
from pathlib import Path
import numpy as np
from argparse import ArgumentParser
p=ArgumentParser()
p.add_argument('id',type=str)
p.add_argument('--scene',choices=['forge','carry','free'],default='forge')
p.add_argument('--prompt')
p.add_argument('--seed',type=int,default=27)
args=p.parse_args()
assert re.fullmatch('[a-z0-9][a-z0-9-]{2,50}',args.id) and 0<=args.seed<2**31
home=Path(os.environ['KIMODO_HOME'])
ff=os.environ['FFMPEG'];bl=os.environ['BLENDER']
base=Path(__file__).resolve().parent
out=Path(os.environ['ANIMATION_RUNS']).resolve();out.mkdir(parents=True,exist_ok=True)
lock=open(out/'gpu.lock','a+b');msvcrt.locking(lock.fileno(),msvcrt.LK_NBLCK,1)
run=out/args.id
hits=list(range(45,295,41))
hands=[];root=[[i,0] for i in range(0,324,10)]
if args.scene=='forge':
 prompt='A village blacksmith stands firmly with feet apart, holding tongs forward in his left hand. He repeatedly raises a heavy hammer high over his right shoulder and swings it down hard onto hot iron on an anvil. His torso bends forward on each powerful blow and straightens as he lifts the hammer again. He pauses and lowers his right arm.'
 for t in hits:
  for dt in [-3,0,3]:
   hands.extend([[t-16+dt,'Right',-.24,1.91,.18],[t+dt,'Right',-.18,.92,.48],[t+dt,'Left',.26,1.01,.47],[t-16+dt,'Left',.26,1.01,.47]])
 root=[[t,0] for t in sorted({x[0] for x in hands}|{0,323})]
elif args.scene=='carry':
 prompt='A farmer walks three steps, squats to lift a heavy grain sack in both hands, walks forward carrying it against his chest and puts it on a wooden platform. He releases it and straightens up.'
 root=[[0,0],[54,1.54],[86,1.52],[96,1.50],[104,1.50],[136,1.57],[158,1.68],[196,2.85],[241,4.0],[255,4.05],[271,4.08],[280,4.08],[308,4.03],[323,4.03]]
 for t,z,h in [(96,2.05,.35),(104,2.05,.35),(136,1.97,1.1),(158,2.04,1.12),(196,3.22,1.12),(241,4.40,1.14),(271,4.60,1.07),(280,4.60,1.07)]:
  for side,k in [('Left',1),('Right',-1)]:hands.append([t,side,.238*k,h,z-.055])
else:prompt=''
job=dict(prompt=args.prompt or prompt,scene=args.scene,seed=args.seed,hands=hands,root=root,hits=hits)
assert 4<=len(job['prompt'])<=600
def sha(f):return hashlib.sha256(f.read_bytes()).hexdigest()
if run.exists() and (run/'job.json').is_file():
 assert json.loads((run/'job.json').read_text())==job,'ID conflict'
 if (run/'done.json').exists():
  for n,h in json.loads((run/'done.json').read_text()).items():assert sha(run/'delivery'/n)==h
  print('Verified existing',run);sys.exit()
 sys.exit('Interrupted run. Inspect before resubmitting.')
assert shutil.disk_usage(out).free>2*1024**3
run.mkdir();os.chdir(run)
Path('job.json').write_text(json.dumps(job))
for f in base.iterdir():
 if f.name in ('bake.py','encode.py','generate.py','export_raw.py','llama-manifest.json','fit.py','final_fit.py','raw_view.py','render_final.py'):shutil.copyfile(f,f.name)
py=sys.executable
def stage(label,*cmd):
 Path('status').write_text(label)
 with open(label+'.log','w') as log:
  try:sp.run(cmd,stdout=log,stderr=sp.STDOUT,check=True,timeout=2400)
  except Exception:
   Path('status').write_text('failed '+label);raise
stage('encode',py,'encode.py')
stage('generate',py,'generate.py','contact:'+str(args.seed))
name='contact-'+str(args.seed)
stage('export',py,'export_raw.py',name+'.npz')
stage('raw',py,'raw_view.py',ff)
stage('fit',py,'final_fit.py' if args.scene=='carry' else 'fit.py')
opts=['--disable-autoexec','--python-exit-code','1','-t','4','-P']
stage('bake',bl,'-b','--factory-startup',*opts,'bake.py')
stage('render',bl,'-b','delivery/05_Character.blend',*opts,'render_final.py')
dest=Path('delivery')
assert len(list(Path('finalframes').glob('*.png')))==324
stage('mp4',ff,'-v','error','-n','-framerate','30','-start_number','1','-i','finalframes/%04d.png','-c:v','libx264','-threads','4','-crf','17','-pix_fmt','yuv420p','-movflags','+faststart',str(dest/'02_Character.mp4'))
for f in dest.glob('*.mp4'):
 stage('decode-'+f.stem,ff,'-v','error','-xerror','-i',str(f),'-f','null','-')
 info=json.loads(sp.check_output([str(Path(ff).with_name('ffprobe.exe')),'-v','error','-show_streams','-of','json',str(f)]))['streams'][0]
 assert int(info['nb_frames'])==324 and info['codec_name']=='h264'
assert sha(dest/'04_Motion.npz')==sha(Path(name+'.npz'))
assert len((dest/'03_Motion.bvh').read_text().split('MOTION')[1].strip().splitlines())==326
fit=np.load('fit.npz')
assert np.isfinite(fit['a']).all()
report=json.loads(Path(name+'.json').read_text())
report.update(scene=args.scene,fps=30,frames=324,model='Kimodo-SOMA-RP-v1.2',adjustments='Retargeted joints, tool alignment and amplified wrist motion' if args.scene=='forge' else 'Scene retargeting')
if args.scene=='forge':
 impacts=fit['hits']
 assert len(impacts)==7 and np.allclose(fit['bag'][impacts,2]-.125,.89)
 report.update(impact_frames=(impacts+1).tolist())
(dest/'06_Report.json').write_text(json.dumps(report,indent=2))
files={f.name:sha(f) for f in dest.iterdir() if f.is_file()}
Path('done.json').write_text(json.dumps(files,indent=2))
Path('status').write_text('completed')
print(run,files)


"""Local operator only. Run after reviewing tools and animation sources."""
import argparse,json,hashlib,os
from pathlib import Path
root=Path(__file__).resolve().parent
cmd=argparse.ArgumentParser()
for k in ['home','python','blender','ffmpeg','codex']:
 cmd.add_argument('--'+k,type=Path,required=k!='codex')
args=vars(cmd.parse_args())
def digest(p):
 with p.open('rb') as f:return hashlib.file_digest(f,'sha256').hexdigest()
config={'home':str(args.pop('home').resolve(strict=True))}
for k,p in args.items():
 if p:
  f=p.resolve(strict=True)
  config[k]=[str(f),digest(f)]
config['pins']={p.name:digest(p) for p in (root/'animation').iterdir() if p.suffix in ('.py','.json')}
tmp=root/'tools.tmp'
tmp.write_text(json.dumps(config,indent=2),encoding='utf8')
tmp.replace(root/'tools.json')


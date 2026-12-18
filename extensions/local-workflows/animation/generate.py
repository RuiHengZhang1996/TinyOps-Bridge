from pathlib import Path
import os,sys,json,hashlib
R=Path(__file__).resolve().parent;os.chdir(R)
os.environ.update(HF_HUB_OFFLINE='1',CHECKPOINT_DIR=str(Path(os.environ['KIMODO_HOME'])),HF_HUB_CACHE=str(Path(os.environ['KIMODO_HOME'])/'hub'),HF_HUB_DISABLE_IMPLICIT_TOKEN='1')
import numpy as np,torch
from kimodo import load_model
from kimodo.constraints import Root2DConstraintSet
from kimodo.sanitize import sanitize_texts
torch.set_num_threads(3)
vectors=np.load('llm2vec.npz',allow_pickle=False)
texts=vectors['prompts'].tolist()
emb=torch.from_numpy(vectors['vectors'])
assert emb.shape==(2,1,4096) and emb.norm(dim=-1).min()>0
used=[]
class Cached(torch.nn.Module):
 def forward(self,p):
  assert all(x in texts and x for x in p),p
  ids=[texts.index(x) for x in p]
  used.extend(ids)
  return emb[ids].clone().cuda(),[1]*len(ids)
class Contact(Root2DConstraintSet):
 def update_constraints(self,d,i):
  super().update_constraints(d,i)
  for n,v,idx in self.extra:
   d[n].append(v);i[n].append(idx)
def targets(sk):
 job=json.loads(Path('job.json').read_text())
 stamps=np.array(job['root'])
 f=torch.tensor(stamps[:,0],device='cuda',dtype=torch.long)
 c=Contact(sk,f,torch.tensor(np.c_[stamps[:,0]*0,stamps[:,1]],device='cuda',dtype=torch.float32),global_root_heading=torch.tensor([[1.,0.]]*len(f),device='cuda'))
 goals=[];indices=[]
 for frame,side,x,h,z in job['hands']:
  indices.append([frame,sk.bone_index[side+'Hand']]);goals.append([x,h,z])
 c.extra=[('global_joints_positions',torch.tensor(goals,device='cuda'),torch.tensor(indices,device='cuda'))]
 return [c] if goals else []
def generate(m,mode,seed):
 used.clear();torch.manual_seed(seed);multi=False
 p=[texts[0]]
 constraints=targets(m.skeleton) if mode in ('contact','control') else []
 o=m(p,324,50,multi_prompt=multi,num_samples=1,constraint_lst=constraints,cfg_type='separated',cfg_weight=[1.35,2.5],return_numpy=True,post_processing=False,progress_bar=lambda it,**kw:it)
 assert used and set(used)=={texts.index(t) for t in p},used
 v={k:x[0] for k,x in o.items() if isinstance(x,np.ndarray)}
 j=v['posed_joints'];assert j.shape==(324,77,3) and np.isfinite(j).all(),j.shape
 name=f'{mode}-{seed}'
 np.savez_compressed(name+'.npz',**v)
 Path(name+'.json').write_text(json.dumps(dict(prompts=p,used_embeddings=used,seed=seed,steps=50,mode=mode,feature_sha256=hashlib.sha256(emb[used].numpy().tobytes()).hexdigest(),sha256=hashlib.sha256(j.tobytes()).hexdigest()),indent=2))
 print(name,used,j[[0,97,148,270,323],0].round(2).tolist(),flush=True)
with torch.inference_mode():
 m=load_model('Kimodo-SOMA-RP-v1.2',device='cuda',text_encoder=Cached())
 for arg in sys.argv[1:]:
  mode,seed=arg.split(':');generate(m,mode,int(seed))



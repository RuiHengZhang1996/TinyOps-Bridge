"""Offline LLM2Vec. Materialize one Llama block at a time to bound VRAM."""
import os,sys,json,hashlib
from pathlib import Path
R=Path(__file__).resolve().parent;os.chdir(R);H=Path(os.environ['KIMODO_HOME'])/'hub'
os.environ.update(HF_HUB_OFFLINE='1',HF_HUB_CACHE=str(H),HF_HUB_DISABLE_IMPLICIT_TOKEN='1',TOKENIZERS_PARALLELISM='false')
import torch,numpy as np
from accelerate import init_empty_weights
from safetensors import safe_open
from transformers import AutoTokenizer,LlamaConfig
from kimodo.model.llm2vec.llm2vec import LLM2Vec
from kimodo.model.llm2vec.models.bidirectional_llama import LlamaBiModel
from kimodo.sanitize import sanitize_texts
torch.set_num_threads(3)
repo='meta-llama/Meta-Llama-3-8B-Instruct'
rev='8afb486c1db24fe5011ec46dfbe5b5dccdb575c2'
base=H/('models--'+repo.replace('/','--'))/'snapshots'/rev
mntp='models--McGill-NLP--LLM2Vec-Meta-Llama-3-8B-Instruct-mntp'
adapters=[next((H/(mntp+s)/'snapshots').glob('*/adapter_model.safetensors')) for s in ('','-supervised')]
tok=AutoTokenizer.from_pretrained(str(adapters[0].parent),local_files_only=True)
tok.padding_side='left';tok.pad_token=tok.eos_token
cfg=LlamaConfig.from_pretrained(str(base));cfg._name_or_path=repo;cfg.use_cache=False
cfg._attn_implementation='sdpa'
with init_empty_weights(): model=LlamaBiModel(cfg)
model.eval()
llm=LLM2Vec(model,tok).eval()
prompts=sanitize_texts([json.loads(Path('job.json').read_text())['prompt'],'Standing quietly.'])
inputs=[llm.tokenize([llm.prepare_for_tokenization(llm._convert_to_str('',s))]) for s in prompts]
index=json.loads((base/'model.safetensors.index.json').read_text())['weight_map']
for adapter in adapters:
 c=json.loads((adapter.parent/'adapter_config.json').read_text());assert c['r']==16 and c['lora_alpha']==32 and not c.get('use_dora')
print('ready',len(model.layers),[x['input_ids'].shape[1] for x in inputs],len(index),flush=True)
if '--check' in sys.argv:sys.exit()
manifest=json.loads(Path('llama-manifest.json').read_text())
assert manifest['revision']==rev
assert all((base/n).stat().st_size==v[0] for n,v in manifest['files'].items())
files={n:safe_open(str(base/n),framework='pt',device='cpu') for n in set(index.values())}
lora=[safe_open(str(p),framework='pt',device='cpu') for p in adapters]
seen=set()
def get(n):
 seen.add(n)
 return files[index[n]].get_tensor(n).to('cuda')
def delta(x,A,B):
 return (x.float()@A.T@B.T*2).to(x.dtype)
def load_block(m,prefix):
 weights={}
 for k in m.state_dict():
  name=prefix+'.'+k
  w=get('model.'+name)
  tag='base_model.model.'+name[:-7]
  if tag+'.lora_A.weight' in lora[0].keys():
   a,b=[lora[0].get_tensor(tag+'.lora_'+x+'.weight').to('cuda').float() for x in 'AB']
   w.add_((b@a*2).to(w.dtype))
   a,b=[lora[1].get_tensor(tag+'.lora_'+x+'.weight').to('cuda').float() for x in 'AB']
   m.get_submodule(k[:-7]).register_forward_hook(lambda mod,inp,out,A=a,B=b:out+delta(inp[0],A,B))
  weights[k]=w
 m.load_state_dict(weights,strict=True,assign=True)
with torch.no_grad():
 model.rotary_emb.to('cuda')
 load_block(model.embed_tokens,'embed_tokens')
 h=[model.embed_tokens(x['input_ids'].cuda()) for x in inputs]
 model.embed_tokens.to_empty(device='meta')
 pos=[torch.arange(x.shape[1],device='cuda')[None] for x in h]
 rope=[model.rotary_emb(x,p) for x,p in zip(h,pos)]
 for i,m in enumerate(model.layers):
  assert not m.self_attn.is_causal
  load_block(m,'layers.'+str(i))
  for k,x in enumerate(h):
   # Single unpadded sequence. LLM2Vec attention is bidirectional.
   h[k]=m(x,position_embeddings=rope[k],attention_mask=None,position_ids=pos[k],use_cache=False)
  m.to_empty(device='meta')
  print('layer',i+1,flush=True)
 load_block(model.norm,'norm')
 feats=torch.cat([llm.get_pooling(x,model.norm(y)).float().cpu() for x,y in zip(inputs,h)])[:,None,:]
 assert set(index)-seen=={'lm_head.weight'}
 assert feats.shape==(len(prompts),1,4096) and torch.isfinite(feats).all() and torch.all(feats.norm(dim=2)>0)
 assert not torch.allclose(feats[0],feats[-1])
 np.savez('llm2vec.npz',prompts=np.array(prompts),vectors=feats.numpy())
 print('EMBED_OK',feats.norm(dim=2).flatten().tolist(),hashlib.sha256(feats.numpy().tobytes()).hexdigest(),torch.cuda.max_memory_allocated())


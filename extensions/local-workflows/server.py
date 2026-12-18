"""Private stdio extension for one trusted owner. No network listeners."""
from pathlib import Path
import sys,uuid
sys.path.insert(0,str(Path(__file__).resolve().parent))
from mcp.server.fastmcp import FastMCP
import local
from typing import Literal
app=FastMCP('TinyOps local workflows')
local.init()

@app.tool()
def tinyops_local_health()->dict:
    """Return local machine resources, grants, recent jobs and a fresh ID."""
    return dict(local.api({'op':'health'}),request_id=uuid.uuid4().hex)

@app.tool()
def tinyops_local_submit(project:str,request_id:str,source:str,scene:Literal['forge','carry','free']='forge',description:str='',seed:int=27,prompt:str='',upload:bool=False)->dict:
    """Queue a granted workflow. Keep the same request_id when checking retries.
    Use description for motion, prompt only for approved development projects."""
    return local.api(dict(locals(),op='submit'))

@app.tool()
def tinyops_local_task(task_id:str,action:Literal['status','cancel','commit','verify','get']='status',offset:int=0)->dict:
    """Read progress, cancel, finish upload, verify output or fetch a block."""
    if not 0<=offset<=local.LIMIT:raise ValueError('invalid offset')
    return local.api(dict(op=action,task_id=task_id,offset=offset))

@app.tool()
def tinyops_local_put(task_id:str,name:str,size:int,sha256:str,offset:int,chunk:str)->dict:
    """Append up to 24 KiB of input as base64. Resume at the returned offset."""
    if len(chunk)>32768:raise ValueError('oversize')
    return local.api(dict(locals(),op='put'))

if __name__=='__main__':app.run(transport='stdio')


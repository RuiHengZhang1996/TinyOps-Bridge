"""Exercise the private worker on an isolated copy using the running interpreter."""
import tempfile,shutil,subprocess as sp,sys,time,json,hashlib,uuid
from pathlib import Path
with tempfile.TemporaryDirectory() as td:
 root=Path(td)
 for n in ['job.py','local.py']:shutil.copyfile(Path(__file__).with_name(n),root/n)
 sys.path.insert(0,td)
 import local
 local.init()
 exe=Path(sys.executable).resolve()
 (root/'tools.json').write_text(json.dumps({'python':[str(exe),local.digest(exe)]}))
 local.admin(['grant','example','python'])
 request=dict(op='submit',project='example',request_id=uuid.uuid4().hex,source='test')
 job=local.api(request)
 i=job['task_id']
 assert local.api(request)['task_id']==i
 for _ in range(100):
  s=local.api(dict(op='status',task_id=i))
  if s['finish']:break
  time.sleep(.15)
 assert s['state']=='completed',s['error']
 assert local.api(dict(op='verify',task_id=i))['verified']
 local.admin(['revoke','example'])
 try:local.api(dict(op='get',task_id=i,offset=0))
 except ValueError as e:assert str(e)=='revoked'
 else:raise RuntimeError('revocation failed')
 time.sleep(.5)
 print('queue, deduplication, verification and revocation passed')


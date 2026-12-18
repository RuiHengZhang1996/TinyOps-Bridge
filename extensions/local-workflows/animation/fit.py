import numpy as np,json
from scipy.ndimage import gaussian_filter1d
from pathlib import Path
job=json.loads(Path('job.json').read_text())
a=np.load('delivery/04_Motion.npz')['posed_joints'][:,:,[2,0,1]].astype(float)
a+=np.array([0,.77,0])
a[:,:,2]+=(.078-a[:,[69,74],2].min(1))[:,None]
angle=np.arctan2(*(a[:,4]-a[:,0])[:,[0,2]].T)
b=a[:,42].copy();pitch=np.zeros(len(a));events=[]
if job['scene']=='forge':
 from scipy.interpolate import PchipInterpolator
 h=gaussian_filter1d(a[:,42,2],1.3)
 low=[];high=[]
 for t in job['hits']:
  low.append(t-7+np.argmin(h[t-7:t+9]))
  high.append(t-25+np.argmax(h[t-25:t-7]))
 amp=h[high]-h[low]
 print('wrist lift m',amp)
 if min(amp)<.075:raise ValueError('insufficient stroke')
 x=np.arange(len(h))
 u=((h-PchipInterpolator(low,h[low])(x).clip(min(h[low]),max(h[low])))/PchipInterpolator(low,amp)(x).clip(.08,.65)).clip(0,1)
 u[low]=0;u[high]=1
 u=gaussian_filter1d(u,1.1)
 u=np.clip(u-PchipInterpolator(low,u[low])(x).clip(0,.07),0,1);u[low]=0
 pitch=-1.19*u
 b=np.column_stack([.49-.31*u,.59+.12*(a[:,42,1]-.59)*u,1.015+.77*u])
 a[:,42]=b;a[:,14]=[.41,1.01,.991]
 for shoulder,sign in [(12,1),(40,-1)]:
  p=a[:,shoulder];w=a[:,shoulder+2];v=w-p
  norm=lambda v:np.linalg.norm(v,axis=1,keepdims=True)
  axis=v/norm(v);pole=a[:,shoulder+1]-p+[0,sign*.14,-.13]
  pole-=axis*(pole*axis).sum(1,keepdims=True)
  a[:,shoulder+1]=(p+w)/2+pole/norm(pole)*np.sqrt(np.maximum(.001,.329**2-(norm(v)/2)**2))
 events=list(map(int,low))
 print('impacts',events)
np.savez('fit.npz',a=a,angle=angle,bag=b,grip=np.ones((len(a),1)),pitch=pitch,hits=events)


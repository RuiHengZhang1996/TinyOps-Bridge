import numpy as np
from scipy.ndimage import gaussian_filter1d as gf
from scipy.signal import find_peaks
j=np.load('delivery/04_Motion.npz')['posed_joints'][:,:,[2,0,1]].copy()
j[:,:,0]-=3;j[:,:,1]+=.77
def sm(v,s=2):return gf(v,s,axis=0,mode='nearest')
def unit(v):return v/np.maximum(1e-7,np.linalg.norm(v,axis=-1,keepdims=True))
def ease(a,b):
 u=np.clip((np.arange(len(j))-a)/(b-a),0,1);return (u*u*(3-2*u))[:,None]
def mix(a,b,t):return a+(b-a)*t
def bend(p,q,pole,l1,l2):
 v=q-p;u=unit(v);d=np.linalg.norm(v,axis=1,keepdims=True).clip(.04,l1+l2-.0005)
 x=(d*d+l1*l1-l2*l2)/(2*d)
 return p+x*u+np.sqrt(np.maximum(l1*l1-x*x,0))*unit(pole-u*(u*pole).sum(1,keepdims=True))
q=sm(j);pel=sm(j[:,0],3)
pel[:,0]=mix(pel[:,0:1],np.full((324,1),1.045),ease(240,276))[:,0]
pel[:,2]=sm(pel[:,2],4).clip(.56,.965)
pel[:,2]-=.128*(ease(73,86)*(1-ease(100,116)))[:,0]+.04*(ease(249,267)*(1-ease(281,300)))[:,0]
pel[:,1]=.77+(pel[:,1]-.77)*.66
torso=q[:,4]-q[:,0]
angle=sm(np.clip(np.arctan2(torso[:,0],torso[:,2]),-.07,.94),3)
angle*=1-.72*ease(284,310)[:,0]
up=np.stack([np.sin(angle),torso[:,1]*.8,np.cos(angle)],axis=1)
up=unit(up);neck=pel+.475*up
a=np.zeros_like(q);a[:,0]=pel;a[:,4]=neck;a[:,6]=neck+.14*unit(up+[0,0,.65])
grip=ease(74,91)*(1-ease(280,302))
mid=sm((q[:,14]+q[:,42])/2,3.8)
mid[:,0]=np.maximum(mid[:,0]+.035,neck[:,0]+.325)
mid[:,1]=.77+.3*(mid[:,1]-.77)
mid[:,2]=np.clip(mid[:,2],.31,1.135)
mid[:,2]=np.maximum(mid[:,2],(.31+.76*ease(109,134)[:,0])*(1-ease(245,270)[:,0]))
bag=mix(np.array([-.95,.77,.30]),mid,ease(102,129))
bag=mix(bag,np.array([1.63,.77,1.05]),ease(246,273))
bag[230:273,2]=np.maximum(bag[230:273,2],1.05)
# Derive alternating support intervals from model heel trajectories
feet=sm(j[:,[69,74]],2.3)
feet[:,:,2]-=feet[:,:,2].min(axis=1,keepdims=True)
support=np.zeros((324,2),bool)
for k,(hip,arm,s) in enumerate([(67,12,1),(72,40,-1)]):
 h=pel+[0,s*.102,-.065]+(q[:,hip]-q[:,0]-[0,s*.1,-.065])*.32
 foot=feet[:,k].copy()
 foot[:,2]=.078+np.minimum(foot[:,2],.145)
 foot[:,1]=.77+.6*(foot[:,1]-.77)+s*.045
 anchors=[]
 for start,end in [(0,9),(56,151),(244,323)]:
  v=np.median(foot[start:min(start+13,end+1)],axis=0)
  if start==244:v[0]=1.035+s*.055
  anchors.append((start,end,v))
 for l,r in [(10,55),(152,243)]:
  plant=(foot[l:r+1,2]<.096)
  for piece in np.split(np.where(plant)[0]+l,np.where(np.diff(np.where(plant)[0])>1)[0]+1):
   if len(piece)>3:anchors.append((piece[0],piece[-1],np.median(foot[piece],axis=0)))
 for start,end,v in anchors:
  v[2]=.078
  t=ease(start-4,start)*(1-ease(end,end+4))
  foot=mix(foot,v,t);support[start:end+1,k]=True
 foot[:,2]=np.maximum(.078,foot[:,2]);foot[:,0]=np.minimum(foot[:,0],1.16)
 # Ease the boundaries of the contact locks, preserving the generated stride centers.
 foot[:,:2]=sm(foot[:,:2],3.55)
 speed=np.linalg.norm(np.gradient(foot[:,:2],axis=0),axis=1)
 foot[:,2]=np.maximum(foot[:,2],.078+.54*np.maximum(speed-.021,0))
 foot[:,2]=sm(foot[:,2],1.2)
 support[:,k]=speed<.009


 knee=bend(h,foot,q[:,hip+1]-q[:,hip]+[.18,.05*s,0],.45,.44)
 a[:,hip]=h;a[:,hip+1]=knee;a[:,hip+2]=foot;a[:,hip+3]=foot+[.155,.018*s,-.047]
 sh=neck-.062*up+[0,s*.192,0]+.3*(q[:,arm]-q[:,4]-[0,s*.165,-.05])
 hand=q[:,arm+2]-q[:,arm]+sh
 hand=mix(hand,bag+[-.022,s*.231,.023],grip)
 hand=mix(hand,sh+[.06,s*.093,-.55],ease(288,312))
 elbow=bend(sh,hand,(q[:,arm+1]-q[:,arm])*.7+[-.09,s*.14,-.13],.316,.317)
 a[:,arm]=sh;a[:,arm+1]=elbow;a[:,arm+2]=hand
 print('reach',np.percentile(np.linalg.norm(hand-sh,axis=1),[5,50,95,100]),'leg',np.percentile(np.linalg.norm(foot-h,axis=1),[5,50,95,100]))
floor_offset=np.minimum(a[:,69,2],a[:,74,2])-.078
for foot in [69,74]:
 a[:,foot:foot+2,2]-=floor_offset[:,None]
print('bag',bag[[90,110,127,155,185,240,270,301]])
print('max contact err',np.max(abs(a[91:281,14]-bag[91:281]-[-.022,.231,.023])))
print('ground heights',np.percentile(np.minimum(a[:,69,2],a[:,74,2])-.078,[0,50,95,100]))
np.savez('fit.npz',a=a,bag=bag,angle=angle,grip=grip,support=support)



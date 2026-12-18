import numpy as np,torch
from kimodo.skeleton import SOMASkeleton77,global_rots_to_local_rots
from kimodo.exports.bvh import save_motion_bvh
from pathlib import Path
import shutil
p=Path('delivery');p.mkdir(exist_ok=True)
import sys
shutil.copyfile(sys.argv[1],p/'04_Motion.npz')
o=np.load(p/'04_Motion.npz')
s=SOMASkeleton77()
save_motion_bvh(str(p/'03_Motion.bvh'),global_rots_to_local_rots(torch.from_numpy(o['global_rot_mats']),s),torch.from_numpy(o['posed_joints'][:,0]),skeleton=s,fps=30)
print(o.files)
print(s.bone_index)


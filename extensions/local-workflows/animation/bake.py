"""Neutral motion review rig. No character or location assets required."""
from pathlib import Path
import bpy as b
import numpy as np
from mathutils import Vector
b.ops.wm.read_factory_settings(use_empty=True)
sc=b.context.scene
sc.frame_start,sc.frame_end,sc.render.fps=1,324,30
data=np.load('fit.npz')
j=data['a']
def mat(name,color):
 m=b.data.materials.new(name)
 m.diffuse_color=(*color,1)
 return m
body=mat('body',(.05,.42,.4))
accent=mat('accent',(.88,.34,.04))
floor=mat('floor',(.25,.29,.36))
def shape(add,material):
 add()
 ob=b.context.object
 ob.data.materials.append(material)
 return ob
plane=shape(b.ops.mesh.primitive_plane_add,floor)
plane.scale=(40,40,1)
def track(ob,keys,frame):
 for k in keys:ob.keyframe_insert(data_path=k,frame=frame)
for a,c,r in [(0,4,.12),(4,6,.08),(12,40,.075),(67,72,.07)]+[(x,x+1,.047) for x in (12,13,40,41,67,68,69,72,73,74)]:
 ob=shape(b.ops.mesh.primitive_cylinder_add,accent if a in (40,41) else body)
 ob.rotation_mode='QUATERNION'
 for t,row in enumerate(j,1):
  ob.location=(row[a]+row[c])/2
  v=Vector(row[c]-row[a])
  ob.rotation_quaternion=v.to_track_quat('Z','Y')
  ob.scale=(r,r,v.length/2)
  track(ob,['location','rotation_quaternion','scale'],t)
for k in (6,14,42):
 ob=shape(b.ops.mesh.primitive_uv_sphere_add,accent)
 ob.scale=(.14,)*3 if k==6 else (.062,)*3
 for t,row in enumerate(j,1):
  ob.location=row[k];track(ob,['location'],t)
if 'pitch' in data and len(data['hits']):
 for x,d in [(.115,(.25,.02,.02)),(.34,(.07,.075,.125))]:
  ob=shape(b.ops.mesh.primitive_cube_add,accent)
  ob.scale=d
  for t,(pos,angle) in enumerate(zip(data['bag'],data['pitch']),1):
   ob.rotation_euler=(0,angle,0)
   ob.location=Vector(pos)+ob.rotation_euler.to_matrix()@Vector((x,0,0))
   track(ob,['location','rotation_euler'],t)
 ob=shape(b.ops.mesh.primitive_cube_add,floor)
 ob.scale=(.23,.18,.445);ob.location=(.83,.59,.445)
elif 'support' in data:
 ob=shape(b.ops.mesh.primitive_uv_sphere_add,accent);ob.scale=(.24,.21,.3)
 for t,v in enumerate(data['bag'],1):
  ob.location=v;track(ob,['location'],t)
b.ops.object.light_add(type='SUN',rotation=(.55,-.5,.3))
b.context.object.data.energy=4
b.ops.object.light_add(type='AREA',location=(1,-2,4))
b.context.object.data.energy=380
b.ops.object.camera_add()
cam=sc.camera=b.context.object
for t,row in enumerate(j,1):
 cam.location=(row[0,0]+2,row[0,1]-5.4,2)
 cam.rotation_euler=Vector((-1.8,5.4,-.91)).to_track_quat('-Z','Y').to_euler()
 track(cam,['location','rotation_euler'],t)
sc.render.engine='CYCLES'
sc.cycles.samples=12
sc.render.resolution_x,sc.render.resolution_y,sc.render.resolution_percentage=1152,648,100
sc.render.image_settings.file_format='PNG'
sc.frame_set(1)
b.ops.wm.save_as_mainfile(filepath=str(Path.cwd()/'delivery/05_Character.blend'),compress=True)


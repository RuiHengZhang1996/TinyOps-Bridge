import sys,hashlib,json,subprocess,math
from pathlib import Path
if sys.argv[1]=='process':
 data=Path('input.bin').read_bytes()
 Path('result.json').write_text(json.dumps(dict(bytes=len(data),sha256=hashlib.sha256(data).hexdigest(),text=data.decode('utf8')[:256].upper(),sum=sum(range(101)))),encoding='utf8')
else:
 import bpy
 from mathutils import Vector
 bpy.ops.wm.read_factory_settings(use_empty=True)
 sc=bpy.context.scene
 sc.render.engine='CYCLES';sc.cycles.samples=4;sc.cycles.use_denoising=True
 sc.render.resolution_x=480;sc.render.resolution_y=270;sc.render.resolution_percentage=100
 sc.render.threads_mode='FIXED';sc.render.threads=4
 sc.world=bpy.data.worlds.new('Dawn');sc.world.color=(.2,.25,.35)
 def paint(rgb):
  mat=bpy.data.materials.new('ceramic');mat.diffuse_color=(*rgb,1);bpy.context.object.data.materials.append(mat)
 bpy.ops.mesh.primitive_plane_add(size=100);paint((.04,.13,.16))
 bpy.ops.mesh.primitive_torus_add(major_radius=1,minor_radius=.26,location=(0,0,1.35))
 ring=bpy.context.object;paint((.96,.29,.045));bpy.ops.object.shade_smooth()
 bpy.ops.mesh.primitive_uv_sphere_add(radius=.48,location=(0,0,1.35));paint((.1,.7,.74));bpy.ops.object.shade_smooth()
 bpy.ops.object.camera_add(location=(4,-7,3.6));sc.camera=bpy.context.object
 sc.camera.rotation_euler=(Vector((0,0,1.25))-sc.camera.location).to_track_quat('-Z','Y').to_euler()
 for pos in [(-3,-3,6),(2,3,5)]:
  bpy.ops.object.light_add(type='AREA',location=pos);lamp=bpy.context.object;lamp.data.energy=650;lamp.data.size=4
 sc.render.image_settings.file_format='PNG'
 for i in range(36):
  ring.rotation_euler=(1.25,0,math.tau*i/36)
  sc.render.filepath=str(Path.cwd()/('%03d.png'%i))
  bpy.ops.render.render(write_still=True)

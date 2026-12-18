from pathlib import Path
import bpy as b
S=b.context.scene
p=b.context.preferences.addons['cycles'].preferences;p.compute_device_type='OPTIX';p.refresh_devices()
for d in p.devices:d.use=d.type=='OPTIX'
S.cycles.device='GPU';S.cycles.denoiser='OPTIX';S.render.use_persistent_data=True
S.render.filepath=str(Path.cwd()/'finalframes')+'/'
S.render.use_overwrite=False
b.ops.render.render(animation=True)



"""Station-local rotary animation of engaged common cartridges. Neighbouring station data are shared unchanged."""
import bpy,math
from mathutils import Matrix
OUT={
    'Spindle | 01 Integral output spindle','Spindle | 02 Sliding D dog collar','Spindle | 04 Keyed encoder and upper journal',
    'Spindle | 05 D-bore handwheel','Spindle | 10 Ground inner spacer','Spindle | Wheel M2x6 socket screw',
    'Spindle | Wheel load washer','Spindle | floating inner ring','Spindle | locating inner ring',
    'Spindle | lower transverse pin','Spindle | upper transverse pin','Service | 45T bronze idler with fixed dogs'}
MOTOR={'Selected winding / variable shaft','Service | DIN84 M1.2 x 4','Service | 17T steel split pinion'}
def label(st,part):return 'Link drive / '+st+' / '+part
def install(station_name):
    root=bpy.data.objects[station_name]
    if root.get('local_link_drive'):return
    src=root.instance_collection;orig=bpy.data.collections['Low-play | common 258-part cartridge']
    dest=bpy.data.collections.new(label(station_name,'assembly'))
    stationary=bpy.data.collections.new(label(station_name,'housing'));dest.children.link(stationary)
    output=bpy.data.collections.new(label(station_name,'output parts'));motor=bpy.data.collections.new(label(station_name,'input parts'))
    for o in orig.all_objects:
        n=o.get('service_fit_part','')
        target=output if n in OUT or n.startswith(('Handwheel •','Sensor • code strip')) else motor if n in MOTOR else stationary
        target.objects.link(o)
    assert len(motor.objects)==3 and len(output.objects)==39,(len(motor.objects),len(output.objects))
    # The original receiver includes an EMPTY for this station's fully assembled small cup.
    cups=[o for o in src.objects if o.instance_collection];assert len(cups)==1
    output.objects.link(cups[0])
    for tag,c in [('output carrier',output),('motor carrier',motor)]:
        obj=bpy.data.objects.new(label(station_name,tag),None);obj.instance_type='COLLECTION';obj.instance_collection=c
        obj.empty_display_size=1;dest.objects.link(obj)
    root.instance_collection=dest;root['local_link_drive']=True
    pose(station_name,0.)
def pose(station_name,angle_deg):
    """Rotate the output (positive right-hand about local +Z). Motor pinion rotates oppositely at 45/17."""
    root=bpy.data.objects[station_name];assert root.get('local_link_drive')
    a=math.radians(angle_deg);out=bpy.data.objects[label(station_name,'output carrier')];motor=bpy.data.objects[label(station_name,'motor carrier')]
    out.rotation_euler[2]=a
    pivot=(-15.5,0,0)
    motor.matrix_world=Matrix.Translation(pivot)@Matrix.Rotation(-a*45/17,4,'Z')@Matrix.Translation((15.5,0,0))
    root['mounted_output_angle_deg']=float(angle_deg)

"""Export the slotted and relieved service deck, restoring the original print datum at Z=0."""
from pathlib import Path
import struct,bpy
from mathutils import Vector
HERE=Path(__file__).resolve().parent;BASE=HERE.parent
obj=bpy.data.objects['Service deck'];ob=obj.evaluated_get(bpy.context.evaluated_depsgraph_get())
mesh=ob.to_mesh()
try:
    mesh.calc_loop_triangles()
    pts=[ob.matrix_world@v.co+Vector((344,18,-32)) for v in mesh.vertices]
    assert abs(min(v.z for v in pts))<.001
    dst=BASE/'review'/'AX09-service-deck.stl'
    with dst.open('wb') as f:
        f.write(b'TriAct AX09 loader service deck / mm'.ljust(80,b'\0'));f.write(struct.pack('<I',len(mesh.loop_triangles)))
        for tri in mesh.loop_triangles:
            a,b,c=[pts[i] for i in tri.vertices]
            n=(b-a).cross(c-a).normalized()
            f.write(struct.pack('<12fH',*n,*a,*b,*c,0))
finally:ob.to_mesh_clear()

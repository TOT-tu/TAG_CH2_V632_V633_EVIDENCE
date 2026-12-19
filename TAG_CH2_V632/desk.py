"""Static cross-check only. Use PYTHONPATH=source from the evidence root."""
import json, math, hashlib
import xml.etree.ElementTree as ET
from pathlib import Path
from scripts.e2.verify_bookstore_spawn_clearance import wall_triangles,pose,mesh_box
from scripts.e2.multistart_contract import WORLD_ROOT
world=WORLD_ROOT/'bookstore/bookstore.world'
origin=pose(ET.parse(world).find(".//model[@name='DeskB_01_002']/pose").text)
p,=Path('runs').glob('B1J_*/episode/gazebo_initial_entity_pose.json')
r=json.loads(p.read_bytes())
x,y,z=r['position_xyz']
s,c=math.sin(r['yaw_rad']),math.cos(r['yaw_rad'])
for path in sorted((world.parent/'models/aws_robomaker_retail_DeskB_01/meshes').glob('*.DAE')):
    print(path.name,hashlib.sha256(path.read_bytes()).hexdigest(),mesh_box(path,[1]*3))
    import tempfile
    ns="{http://www.collada.org/2005/11/COLLADASchema}"
    tree=ET.parse(path)
    for poly in tree.iter(ns+"polylist"):
        stride=max(int(v.attrib["offset"]) for v in poly.findall(ns+"input"))+1
        data=poly.find(ns+"p").text.split()
        fan=[]
        for n in map(int,poly.find(ns+"vcount").text.split()):
            for i in range(1,n-1): fan.extend(data[:stride]+data[i*stride:(i+2)*stride])
            data=data[n*stride:]
        assert not data
        poly.tag=ns+"triangles"
        poly.set("count",str(len(fan)//(3*stride)))
        poly.find(ns+"p").text=" ".join(fan)
    with tempfile.NamedTemporaryFile() as tmp:
        tree.write(tmp.name)
        tris=wall_triangles(tmp.name,origin,[1]*3)
    for height in [z+0.15]:
        lines=[]
        for tri in tris:
            pts=[]
            for a,b in zip(tri,tri[1:]+tri[:1]):
                if min(a[2],b[2])<=height<max(a[2],b[2]):
                    f=(height-a[2])/(b[2]-a[2])
                    dx=a[0]+f*(b[0]-a[0])-x
                    dy=a[1]+f*(b[1]-a[1])-y
                    pts.append((c*dx+s*dy,c*dy-s*dx))
            if pts: lines.append(pts)
        def gap(a,b):
            dx,dy=b[0]-a[0],b[1]-a[1]
            t=max(0,min(1,-(a[0]*dx+a[1]*dy)/max(1e-12,dx*dx+dy*dy)))
            return math.hypot(a[0]+t*dx,a[1]+t*dy)
        print(len(tris),height,len(lines),min((gap(*line) for line in lines),default=None))

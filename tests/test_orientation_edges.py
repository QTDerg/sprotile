"""Shallow terrain slopes and fresh Unfold must not arbitrarily turn tiles."""
from pathlib import Path
import sys
import math
import json
import traceback
sys.path.insert(0,str(Path(__file__).resolve().parent))
import test_shared_blend as t
addon,bpy,bmesh=t.addon,t.bpy,t.bmesh
from mathutils import Matrix   # after bpy: the stand-alone bpy module provides mathutils


def test_ground_slopes():
    for degrees in (0,5,8,9,12,25,40):
        for bearing in range(0,360,45):
            bm=bmesh.new()
            try:
                slope=math.tan(math.radians(degrees));dx=slope*math.cos(math.radians(bearing));dy=slope*math.sin(math.radians(bearing))
                points=[(-1,-1), (1,-1),(1,1),(-1,1)]
                face=bm.faces.new([bm.verts.new((x,y,dx*x+dy*y)) for x,y in points]);bm.normal_update()
                actual=addon.upright_face_uvs(face,Matrix.Identity(4))
                assert actual==[(0,0),(1,0),(1,1),(0,1)],(degrees,bearing,actual)
            finally:bm.free()


def test_unfold_wall_anchor():
    coords=[(-1,0,-1),(1,0,-1),(1,0,1),(-1,0,1)]
    for offset in range(4):
        for triangulated in (False,True):
            bm=bmesh.new()
            try:
                vs=[bm.verts.new(co) for co in coords];ring=vs[offset:]+vs[:offset]
                if triangulated:
                    bm.faces.new((ring[0],ring[1],ring[2]));bm.faces.new((ring[0],ring[2],ring[3]))
                else:bm.faces.new(ring)
                bm.normal_update();chart=addon.patch_loop_uvs(list(bm.faces),Matrix.Identity(4),'UNFOLD')
                for face in bm.faces:
                    for loop in face.loops:
                        expected=((loop.vert.co.x+1)/2,(loop.vert.co.z+1)/2)
                        assert max(abs(a-b) for a,b in zip(chart[loop],expected))<1e-4,(offset,triangulated,chart[loop],expected)
            finally:bm.free()


results=[]
for test in (test_ground_slopes,test_unfold_wall_anchor):
    try:test()
    except Exception:
        traceback.print_exc();results.append(dict(name=test.__name__,passed=False,traceback=traceback.format_exc()))
    else:results.append(dict(name=test.__name__,passed=True))
report=dict(results=results,passed=sum(r['passed'] for r in results),total=len(results))
(t.HERE/'orientation_edges_results.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report,indent=2));t.leave();addon.unregister()
if report['passed']!=report['total']:raise SystemExit(1)

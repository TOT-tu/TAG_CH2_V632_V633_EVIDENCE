import ast,math,unittest,subprocess as sp,hashlib,sys
from types import SimpleNamespace as NS
from enum import Enum
import numpy as np
from design import D,H,UP,validate,plan,terminal,read
def blob(m,path):
    folder,sha=UP[m]
    repo=H/'TAG_CH2_V648'/folder
    data=sp.check_output(['git','-C',repo,'show',sha+':'+path])
    print(m,path,hashlib.sha256(data).hexdigest())
    return data
class Checks(unittest.TestCase):
    def test_upstream(self):
        for f in ['LICENSE','explore/config/params.yaml','explore/src/explore.cpp','explore/src/costmap_client.cpp','explore/src/frontier_search.cpp']:
            blob('ME',f)
        blob('WFD','LICENSE')
        src=blob('WFD','nav2_wfd/wavefront_frontier.py')
        tree=ast.parse(src)
        tree.body=[z for z in tree.body if 40<=z.lineno<253]
        env=dict(np=np,math=math,Enum=Enum)
        exec(compile(tree,'pinned WFD core','exec'),env)
        info=NS(width=24,height=16,resolution=1.,origin=NS(position=NS(x=0.,y=0.)))
        msg=NS(info=info,data=[0]*384)
        grid=env['OccupancyGrid2d'](msg)
        def run():return env['getFrontier'](NS(position=NS(x=6.,y=8.)),grid,None)
        self.assertEqual(run(),[])
        msg.data=[-1 if x<4 or x>=18 else 0 for y in range(16) for x in range(24)]
        centers=run()
        print('WFD centers',centers)
        self.assertEqual(sorted(centers),[(3.5,8.5),(18.5,8.5)])
        # Execute the exact upstream selection block, excluding ROS actions.
        fn=next(z for z in ast.walk(ast.parse(src)) if isinstance(z,ast.FunctionDef) and z.name=='moveToFrontiers')
        body=[z for z in fn.body if 295<=z.lineno<=303]
        env.update(frontiers=centers,self=NS(currentPose=NS(position=NS(x=6.,y=8.))))
        exec(compile(ast.Module(body=body,type_ignores=[]),'pinned selection','exec'),env)
        self.assertEqual(env['location'],[(18.5,8.5)])
        self.assertEqual(grid.worldToMap(24,16),(24,16))
        self.assertFalse(any(z.mapX==0 for z in env['getNeighbors'](env['FrontierPoint'](1,4),grid,env['FrontierCache']())))
    def test_parameters(self):
        spec=read(D.parent/'v647/release.json')['shared_parameters']
        def check(expected,identity='new',nodes=None):
            validate(expected,dict(identity='new',parameters=spec),list(spec) if nodes is None else nodes,identity)
        check(spec)
        for tag,kwargs in [('IDENTITY',dict(identity='stale')),('NODES',dict(nodes=list(spec)*2))]:
            with self.assertRaisesRegex(ValueError,tag):check(spec,**kwargs)
        for val,tag in [(1,'VALUE'),(False,'VALUE'),(None,'KEYS')]:
            changed={k:v.copy() for k,v in spec.items()}
            node=changed['/tag_ch2_online_decision_node']
            if val is None:del node['da_direction_gate']
            else:node['da_direction_gate']=val
            with self.assertRaisesRegex(ValueError,tag):check(changed)
    def test_terminal(self):
        for r,p,expected in [([],False,'HOLD'),([('a',5)],True,'HOLD'),([('b',4)],False,'HOLD'),([('a',4)],False,'RETURN_ELIGIBLE')]:
            self.assertEqual(terminal('EMPTY_VALID',['a'],r,p),expected)
        self.assertEqual(terminal('ALL_BLACKLISTED',['a'],[('a',6)],False),'EXHAUSTED_BY_BLACKLIST')
    def test_draft(self):
        self.assertEqual(len(plan()),96)
        self.assertTrue(all('run_id' not in x for x in plan()))
        p=sp.run([sys.executable,'-B',D/'design.py','run'],capture_output=True)
        self.assertIn(b'invalid choice',p.stderr)
if __name__=='__main__':unittest.main(verbosity=2)

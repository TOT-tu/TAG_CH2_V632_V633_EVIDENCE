"""Check nearest-in-time costmap and map snapshots, never issue commands."""
import collections, gzip, json, math, sys
from pathlib import Path

e=Path(sys.argv[1])/'episode'
text=(e/'frontier_explorer.log').read_text()
after=text.split('dispatch_id=2 NavigateToPose terminal_status=5',1)[1]
groups=[]
group=[]
for line in after.splitlines():
    if 'FRONTIER_GRID_CHECK phase=frontier' in line:
        group.append(dict(x.split('=',1) for x in line.split() if '=' in x))
    if 'All selected frontier goals are blocked' in line:
        if not group:
            raise ValueError('missing detailed rejection')
        groups.append(group)
        group=[]
print('rounds',len(groups),'checks',sum(map(len,groups)),collections.Counter(v['result'] for g in groups for v in g))
print('sizes',collections.Counter(map(len,groups)), 'goals_after',after.count('NavigateToPose goal accepted'))
print('first_last_s',int(groups[0][0]['now_ns'])/1e9,int(groups[-1][0]['now_ns'])/1e9)
def cell(m,x,y,dx=0,dy=0):
    assert m['frame']=='map' and abs(m['qw'])>.999999
    i=math.floor((x-m['x'])/m['res'])+dx
    j=math.floor((y-m['y'])/m['res'])+dy
    if 0<=i<m['width'] and 0<=j<m['height']:
        return m['data'][i+j*m['width']]
    return -2
for path in sys.argv[2:]:
    for line in gzip.open(path):
        obs=json.loads(line)
        glob=obs['/global_costmap/costmap']
        raw=obs['/map']
        group=min(groups,key=lambda g:abs(int(g[0]['now_ns'])-glob['stamp']))
        pairs=[]
        for point in group:
            x,y=float(point['x']),float(point['y'])
            opts=[math.hypot(i,j)*glob['res'] for i in range(-6,7) for j in range(-6,7)
                  if math.hypot(i,j)*glob['res']<=.301 and 0<=cell(glob,x,y,i,j)<65
                  and cell(raw,x+glob['res']*i,y+glob['res']*j)==0]
            pairs.append((cell(raw,x,y),cell(glob,x,y),min(opts,default=None)))
        print('grid_s',glob['stamp']/1e9,'map_s',raw['stamp']/1e9,'check_s',int(group[0]['now_ns'])/1e9,
              'pairs',collections.Counter((a,b) for a,b,_ in pairs),'nearby',sum(d is not None for _,_,d in pairs),'of',len(pairs))

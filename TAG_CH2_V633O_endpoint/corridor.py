import json,csv,pathlib
for path in sorted((pathlib.Path.home()/'TAG_CH2_V632/runs').glob('C?J_8701[789]/episode')):
    print(path.parent.name)
    a,b=[json.loads((path/f'environment_readiness{s}.json').read_text()) for s in ('','_stable')]
    for key in ('occupancy','global_costmap'):
        stamps=[v['samples'][key]['stamp'] for v in (a,b)]
        counts=[v['message_counts'][key] for v in (a,b)]
        print(key, stamps,counts)
        assert stamps[1]>stamps[0]>0 and min(counts)>0
    rows=list(csv.DictReader((path/'metrics/episode_timeseries.csv').open()))
    print('separate stationary metrics', max(float(r['distance_m']) for r in rows))

#!/usr/bin/env python3
"""Offline comparison; historical Nav2 values remain unverified without readback."""
import csv
import json
from pathlib import Path
import re
import yaml

ROOT = Path(__file__).resolve().parents[2]
EXPLORER = Path('/home/robot/frontier_exploration_ros2/src/frontier_explorer_node.cpp')
BENCHMARK = Path('/home/robot/autonomous-exploration-demo-benchmark/simulation/Week-7-8-ROS2-Navigation/bme_ros2_navigation')
MODES = ('original', 'heuristic', 'ours')
CONFIGS = ('original_mrtsp_explorer.yaml', 'tag_ch2_online_explorer_heuristic.yaml', 'tag_ch2_online_explorer_ours.yaml')
EPISODES = ('TAG_CH2_THREE_BASELINE_S0_REAL_PILOT_ORIGINAL_98201', 'TAG_CH2_HEURISTIC_LIGHTWEIGHT_S0_REAL_PILOT_98302', 'TAG_CH2_THREE_BASELINE_S0_REAL_PILOT_OURS_98203')


def explorer_defaults(source):
    pattern = r'declare_parameter(?:<[^>]+>)?\("([^"]+)",\s*([^;]+)\);'
    result = {}
    for name, raw in re.findall(pattern, source):
        raw = raw.strip()
        if raw in ('true', 'false'):
            value = raw == 'true'
        else:
            try:
                value = json.loads(raw)
            except (ValueError, TypeError):
                try:
                    value = float(raw) if '.' in raw else int(raw)
                except ValueError:
                    continue
        result[name] = value
    return result


def audit(output):
    defaults = explorer_defaults(EXPLORER.read_text())
    configs = [yaml.safe_load((ROOT / 'scripts/e2/config' / name).read_text())['frontier_explorer']['ros__parameters'] for name in CONFIGS]
    historical = []
    for episode in EPISODES:
        path = Path('/home/robot') / episode / 'episode/prestart_parameter_readback.json'
        data = json.loads(path.read_text()) if path.exists() else {}
        historical.append({r['name']: r['actual_value'] for r in data.get('parameter_results', {}).get('/frontier_explorer', []) if r.get('status') == 'PASS'})
    rows = []
    def add(name, source, values, status, evidence):
        rows.append(dict(parameter_name=name, parameter_source=source, original_value=str(values[0]), heuristic_value=str(values[1]), ours_value=str(values[2]), comparison_status=status, evidence_path=evidence))
    for name in sorted(set(defaults).union(*[set(config) for config in configs])):
        values = [config.get(name, defaults.get(name, 'DEFAULT_NOT_RESOLVED')) for config in configs]
        verified = all(name in record and record[name] == value for record, value in zip(historical, values))
        if len(set(map(str, values))) == 1:
            status = 'IDENTICAL_VERIFIED' if verified else 'NOT_VERIFIED'
        elif name.startswith(('tag_ch2_', 'mrtsp_', 'dp_solver_', 'ours_')):
            status = 'DIFFERENT_BY_RESEARCH_DESIGN'
        else:
            status = 'NOT_VERIFIED'
        source = 'YAML_EXPLICIT' if all(name in config for config in configs) else 'EXPLORER_CODE_DEFAULT_OR_YAML'
        add('explorer.' + name, source, values, status, 'scripts/e2/config/; '+str(EXPLORER)+'; historical episode/prestart_parameter_readback.json')
    navpath = BENCHMARK / 'config/navigation.yaml'
    nav = yaml.safe_load(navpath.read_text())
    for section in ('controller_server', 'velocity_smoother', 'collision_monitor'):
        params = nav[section]['ros__parameters']
        if section == 'controller_server':
            selected = params.get('controller_plugins', [])
            keys = ['controller_plugins', 'general_goal_checker'] + selected
        else:
            keys = list(params)
        for key in keys:
            if key in params:
                add('nav2.' + section + '.' + key, 'CURRENT_BENCHMARK_YAML_HISTORICAL_RUNTIME_NOT_VERIFIED', [params[key]]*3, 'NOT_VERIFIED', str(navpath))
    robot = BENCHMARK / 'urdf/mogi_bot.urdf'
    add('robot.model', 'CURRENT_BENCHMARK_URDF_HISTORICAL_RUNTIME_NOT_VERIFIED', ['mogi_bot']*3, 'NOT_VERIFIED', str(robot))
    with open(output, 'w', newline='') as file:
        writer = csv.DictWriter(file, fieldnames=('parameter_name', 'parameter_source', 'original_value', 'heuristic_value', 'ours_value', 'comparison_status', 'evidence_path'), lineterminator='\n')
        writer.writeheader()
        writer.writerows(rows)
    return rows


if __name__ == '__main__':
    import argparse
    p = argparse.ArgumentParser()
    p.add_argument('--output', type=Path, required=True)
    args = p.parse_args()
    print(json.dumps({'rows': len(audit(args.output)), 'output': str(args.output)}))

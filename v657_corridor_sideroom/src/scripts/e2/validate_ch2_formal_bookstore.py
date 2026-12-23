#!/usr/bin/env python3
"""Static host gate for the paired S1 Endgame-off experiment entry."""
import argparse
import os
import hashlib
import json
import pathlib
import subprocess

import yaml

from scripts.e1.prestart_parameter_gate import expected_parameters
from scripts.e2.multistart_contract import make_plan_key, resolve_scene_start

ALGORITHMS = {
    'original': ('ORIGINAL_MRTSP', 'original_mrtsp', None, 'NOT_APPLICABLE'),
    'heuristic': ('HEURISTIC_DP_ONLINE', 'heuristic_dp', 0, True),
    'ours': ('TWO_STAGE_OURS_ONLINE', 'two_stage_ours', 3, True),
    'full_plancost_dp': ('FULL_PLANCOST_DP_V1', 'FULL_PLANCOST_DP_V1', 16, False),
    'full_plancost_da': ('FULL_PLANCOST_DA_V1', 'FULL_PLANCOST_DA_V1', 16, False),
    'full_plancost_direction': ('FULL_PLANCOST_DIRECTION_V1', 'FULL_PLANCOST_DIRECTION_V1', 16, False),
    'full_plancost': ('FULL_PLANCOST_DA_DIRECTION_V1', 'FULL_PLANCOST_DA_DIRECTION_V1', 16, False),
    'full_plancost_da_direction': ('FULL_PLANCOST_DA_DIRECTION_V1', 'FULL_PLANCOST_DA_DIRECTION_V1', 16, False),
}
FULL_PLANCOST_ALGORITHMS = {
    'full_plancost_dp',
    'full_plancost_da',
    'full_plancost_direction',
    'full_plancost',
    'full_plancost_da_direction',
}
FROZEN = {
    'config': '6e352455962c53b71a651bbcb7537e8993266f03e4854db2e391137ccbc90d11',
    'original_yaml': '5bfd7585cef2fa089261a73c35d92aa33fbab26813be6a889ef7d0bffdaf3f89',
    'heuristic_yaml': '5bebb6c938c11a2dd37abae68d77b39d7fb9cd03d7895d07171a2c3388b5b677',
    'ours_yaml': 'cd56e03f4761ad9edac2a02394f8334e26b1d91d979fbade5ae8f0c23bcd83b7',
    'full_plancost_dp_yaml': 'c7bc13c9093e124ac7e5eac62fa10642b0ce5a372fb4b96daec5a71638b5aef1',
    'full_plancost_da_yaml': '8dfae4fab09458ad3c35d89b803fcf90704720f7e84fb627ad5d0196cadab86f',
    'full_plancost_direction_yaml': '4e5a4caf14f2d3bdc547c13595222d17a4bf3c4f7316983402d151aeb4537c4c',
    'full_plancost_yaml': '909bbd5608fa5d9105690ef919940973e7e42b8550484569d74948d2354c8f37',
    'starts': '4f6e2b6afcfc5a15bac4cb894af86d65c1e21f5b637311f8c30f5189701eac69',
    'world': 'ff40af6491f64be438fbf6d40298d981ef7a5f5ffb7f4489aeee00d885121498',
}


def sha(path):
    return hashlib.sha256(pathlib.Path(path).read_bytes()).hexdigest()


def git_head(path):
    return subprocess.check_output(['git','-C',str(path),'rev-parse','HEAD'],text=True).strip()


def validate(repo, explorer, world, algorithm, strategy, algorithm_sha, explorer_sha, seed,
             start_name='S1', candidate_gain_exponent=0.0, scene='bookstore',
             repetition=1, plan_key=None):
    import math
    if algorithm not in ALGORITHMS:
        raise ValueError('ALGORITHM_INVALID')
    if isinstance(candidate_gain_exponent, bool) or not isinstance(candidate_gain_exponent, (int, float)):
        raise ValueError('CANDIDATE_GAIN_EXPONENT_INVALID')
    cge_val = float(candidate_gain_exponent)
    if not math.isfinite(cge_val) or cge_val < 0.0 or cge_val > 2.0:
        raise ValueError('CANDIDATE_GAIN_EXPONENT_INVALID')
    if abs(cge_val) > 1e-12 and algorithm not in {'full_plancost', 'full_plancost_da_direction'}:
        raise ValueError('CANDIDATE_GAIN_EXPONENT_FULL_PLANCOST_ONLY')
    mode, required_strategy, budget, lightweight = ALGORITHMS[algorithm]
    if strategy != required_strategy:
        raise ValueError('ALGORITHM_STRATEGY_MISMATCH')
    if algorithm_sha != git_head(repo) or explorer_sha != git_head(explorer):
        raise ValueError('SOURCE_SHA_MISMATCH')
    if not seed.isdecimal() or int(seed) > 2**32-1:
        raise ValueError('SEED_INVALID')
    if repetition not in (1, 2):
        raise ValueError('REPETITION_INVALID')
    paths = {'config':repo/'scripts/e2/e2_pilot_configuration.json',
             'original_yaml':repo/'scripts/e2/config/original_mrtsp_explorer.yaml',
             'heuristic_yaml':repo/'scripts/e2/config/tag_ch2_online_explorer_heuristic.yaml',
             'ours_yaml':repo/'scripts/e2/config/tag_ch2_online_explorer_ours.yaml',
             'full_plancost_dp_yaml':repo/'scripts/e2/config/tag_ch2_online_explorer_full_plancost_dp.yaml',
             'full_plancost_da_yaml':repo/'scripts/e2/config/tag_ch2_online_explorer_full_plancost_da.yaml',
             'full_plancost_direction_yaml':repo/'scripts/e2/config/tag_ch2_online_explorer_full_plancost_direction.yaml',
             'full_plancost_yaml':repo/'scripts/e2/config/tag_ch2_online_explorer_full_plancost_da_direction.yaml'}
    for key,path in paths.items():
        if key in FROZEN and sha(path) != FROZEN[key]:
            raise ValueError('FROZEN_RESOURCE_SHA_MISMATCH:'+key)
    start_identity = resolve_scene_start(repo, scene, start_name)
    if sha(world) != start_identity['world_sha256']:
        raise ValueError('WORLD_SHA_MISMATCH')
    if world.resolve() != pathlib.Path(start_identity['world_path']).resolve():
        raise ValueError('WORLD_SCENE_MISMATCH')
    expected_plan_key = make_plan_key(start_identity, mode, repetition, int(seed))
    v641 = bool(os.environ.get('TAG_CH2_V641_REFERENCE'))
    if v641:
        from scripts.e2.multistart_contract import canonical_sha256
        if mode != 'FULL_PLANCOST_DA_DIRECTION_V1':
            raise ValueError('V641_METHOD')
        expected_plan_key = canonical_sha256(['V641_RECOVERY_641002' if os.environ['TAG_CH2_V641_REFERENCE']=='30' else 'V641_PILOT', expected_plan_key])
    if plan_key is not None and plan_key != expected_plan_key:
        raise ValueError('PLAN_KEY_MISMATCH')
    config = json.loads(paths['config'].read_text())['algorithms'][mode]
    if algorithm == 'original':
        if (config.get('mode') != 'original_mrtsp' or config.get('query_budget') is not None or
            config.get('max_candidates') != 12 or config.get('planning_horizon') != 8):
            raise ValueError('ORIGINAL_ALGORITHM_CONFIG_MISMATCH')
    elif algorithm in FULL_PLANCOST_ALGORITHMS:
        if (config.get('mode') != 'tag_ch2_refinement' or config.get('query_budget') != budget or
            config.get('max_candidates') != 4 or config.get('planning_horizon') != 3 or
            config.get('dp_budget') != 32 or config.get('phase1_alpha') != .4 or
            config.get('distance_weight') != 1.0 or config.get('sensor_range_m') != 0.0 or
            config.get('gain_exponent') != 0.0 or config.get('candidate_gain_exponent', 0.0) != 0.0 or
            config.get('relative_cost_slack') != .1 or
            config.get('orientation_weight') != .2 or
            config.get('full_plancost_max_decision_requests') != 150 or
            config.get('full_plancost_episode_query_budget') != 450):
            raise ValueError('FULL_PLANCOST_ALGORITHM_CONFIG_MISMATCH')
    elif (config['mode'] != 'tag_ch2_refinement' or config['query_budget'] != budget or
          config['max_candidates'] != 12 or config['planning_horizon'] != 8 or
          config['dp_budget'] != 32 or config['phase1_alpha'] != .4):
        raise ValueError('ALGORITHM_CONFIG_MISMATCH')
    yaml_key = 'full_plancost_yaml' if algorithm == 'full_plancost_da_direction' else algorithm+'_yaml'
    yaml_path = paths[yaml_key]
    parsed = yaml.safe_load(yaml_path.read_text())['frontier_explorer']['ros__parameters']
    if parsed.get('tag_ch2_decision_mode') != config['mode']:
        raise ValueError('EXPLORER_YAML_MODE_MISMATCH')
    if algorithm == 'original':
        if parsed.get('mrtsp_solver') != 'dp' or parsed.get('dp_solver_candidate_limit') != 12 or parsed.get('dp_planning_horizon') != 8:
            raise ValueError('ORIGINAL_MRTSP_CONFIG_MISMATCH')
        if parsed.get('tag_ch2_candidate_export_enabled') is not False:
            raise ValueError('ORIGINAL_TAG_CH2_EXPORT_MUST_BE_DISABLED')
    elif parsed.get('tag_ch2_selection_strategy') != required_strategy:
        raise ValueError('EXPLORER_YAML_STRATEGY_MISMATCH')
    if algorithm in {'heuristic', 'ours'}:
        pair = [yaml.safe_load(paths[k].read_text())['frontier_explorer']['ros__parameters']
                for k in ('heuristic_yaml','ours_yaml')]
        if {k for k in pair[0] if pair[0].get(k) != pair[1].get(k)} != {'tag_ch2_selection_strategy'}:
            raise ValueError('UNREGISTERED_YAML_DIFFERENCE')
    specs = expected_parameters(mode,yaml_path,paths['config'],explorer_sha,'PREFLIGHT','/tmp/preflight',
                                 lightweight_raw_cost_currency_enabled=lightweight,
                                 ours_endgame_policy_mode='off',
                                 candidate_gain_exponent=cge_val)
    values = {node:{s.name:s.value for s in entries} for node,entries in specs.items()}
    if values['/frontier_explorer']['ours_endgame_policy_mode'] != 'off':
        raise ValueError('PRESTART_EXPECTATION_MISMATCH')
    if algorithm != 'original' and values['/tag_ch2_online_decision_node']['lightweight_raw_cost_currency_enabled'] != lightweight:
        raise ValueError('PRESTART_EXPECTATION_MISMATCH')
    if algorithm in FULL_PLANCOST_ALGORITHMS:
        if (values['/tag_ch2_online_decision_node'].get('max_candidates') != 4 or
            values['/tag_ch2_online_decision_node'].get('planning_horizon') != (4 if v641 else 3) or
            values['/tag_ch2_online_decision_node'].get('gain_exponent') != 0.0 or
            abs(values['/tag_ch2_online_decision_node'].get('candidate_gain_exponent', -1.0) - cge_val) > 1e-12 or
            values['/tag_ch2_online_decision_node'].get('tag_ch2_selection_strategy') != required_strategy or
            values['/frontier_explorer'].get('tag_ch2_selection_strategy') != required_strategy or
            values['/frontier_explorer'].get('dp_planning_horizon') != 8 or
            values['/frontier_explorer'].get('tag_ch2_baseline_fallback_enabled') is not False):
            raise ValueError('PRESTART_EXPECTATION_MISMATCH')
    resource_hashes = {key: sha(path) for key, path in paths.items()}
    resource_hashes.update({
        'starts': start_identity['start_config_sha256'],
        'roi_definition': start_identity['roi_definition_sha256'],
        'world': start_identity['world_sha256'],
    })
    return {'status':'PASS_STATIC','algorithm':algorithm,'algorithm_id':mode,'strategy':strategy,
            'query_budget':budget,'lightweight':lightweight,'candidate_gain_exponent':cge_val,
            'endgame':'NOT_APPLICABLE' if algorithm == 'original' else 'off',
            'scene_id':scene,'start':start_identity['start_name'],
            'start_alias':start_identity['start_alias'],'repetition':repetition,
            'plan_key':expected_plan_key,'start_identity':start_identity,
            'seed_recorded':int(seed),'seed_applied_to_simulator':'NOT_VERIFIED',
            'source_sha':algorithm_sha,'explorer_sha':explorer_sha,
            'resource_sha256':resource_hashes,
            'expected_parameter_counts':{node:len(entries) for node,entries in specs.items()},
            'actual_ros_parameter_readback':'NOT_RUN'}


def main():
    p=argparse.ArgumentParser()
    for name in ('repo','explorer','world'): p.add_argument('--'+name,required=True,type=pathlib.Path)
    for name in ('algorithm','strategy','algorithm-sha','explorer-sha','seed'): p.add_argument('--'+name,required=True)
    p.add_argument('--scene', choices=('bookstore', 'corridor'), default='bookstore')
    p.add_argument('--start', default='S1')
    p.add_argument('--repetition', type=int, default=1)
    p.add_argument('--plan-key')
    p.add_argument('--candidate-gain-exponent', type=float, default=0.0)
    p.add_argument('--output',required=True,type=pathlib.Path); a=p.parse_args()
    value=validate(a.repo,a.explorer,a.world,a.algorithm,a.strategy,a.algorithm_sha,
                   a.explorer_sha,a.seed,a.start,a.candidate_gain_exponent,a.scene,
                   a.repetition,a.plan_key)
    a.output.write_text(json.dumps(value,indent=2,sort_keys=True)+'\n')
    print(json.dumps(value,sort_keys=True))


if __name__=='__main__': main()

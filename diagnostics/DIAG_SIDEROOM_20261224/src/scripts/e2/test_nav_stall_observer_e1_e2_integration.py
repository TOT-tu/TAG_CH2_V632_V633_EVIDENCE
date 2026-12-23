import json,subprocess,tempfile,unittest,os,stat
from pathlib import Path
ROOT=Path(__file__).parents[2]
class E1E2ObserverIntegrationTest(unittest.TestCase):
 def run_preflight(self,enabled):
  with tempfile.TemporaryDirectory() as d:
   out=Path(d)/"episode"; fake=Path(d)/"fake_runner.sh"; fake.write_text('#!/usr/bin/env bash\nset -eu\nout=""\nfor ((i=1;i<=$#;i++)); do if [[ "${!i}" == --output ]]; then j=$((i+1)); out="${!j}"; fi; done\nprintf "{\\"preflight\\":\\"PASS\\"}\\n" > "$out/preflight_result.json"\nprintf "{\\"runtime_started\\":false}\\n" > "$out/nav_stall_observer_request.json"\n'); fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
   env=os.environ.copy(); env.update({'E2_RUNNER_OVERRIDE':str(fake),'E2_CONTROLLED_TEST':'1'})
   cmd=["bash",str(ROOT/"scripts/e2/run_e2_experiment.sh"),"--preflight","--algorithm-id","ORIGINAL_MRTSP","--episode-id","synthetic-observer","--output",str(out),"--configuration",str(ROOT/"scripts/e2/e2_pilot_configuration.json"),"--source-revision","explorer-sha","--deployment-manifest","manifest.json"]
   if enabled:cmd.append("--enable-nav-stall-observer")
   p=subprocess.run(cmd,cwd=ROOT,env=env,capture_output=True,text=True);self.assertEqual(p.returncode,0,p.stderr);return json.loads((out/"episode_request.json").read_text())
 def test_default_disabled_preserves_preflight(self):self.assertFalse(self.run_preflight(False)["nav_stall_observer_enabled"])
 def test_explicit_enable_is_only_a_declared_preflight_option(self):self.assertTrue(self.run_preflight(True)["nav_stall_observer_enabled"])
 def test_invalid_observer_config_is_rejected(self):
  with tempfile.TemporaryDirectory() as d:
   bad=Path(d)/"bad.json"; bad.write_text('{"schema":"bad"}')
   out=Path(d)/"episode"; cmd=["bash",str(ROOT/"scripts/e2/run_e2_experiment.sh"),"--preflight","--algorithm-id","ORIGINAL_MRTSP","--episode-id","bad-config","--output",str(out),"--configuration",str(ROOT/"scripts/e2/e2_pilot_configuration.json"),"--enable-nav-stall-observer","--nav-stall-observer-config",str(bad)]
   p=subprocess.run(cmd,cwd=ROOT,capture_output=True,text=True); self.assertNotEqual(p.returncode,0); self.assertIn("CONFIG_INVALID",p.stderr+p.stdout)
 def test_diagnostic_mode_forwards_hard_budget_and_params(self):
  with tempfile.TemporaryDirectory() as d:
   d=Path(d); out=d/'episode'; fake=d/'fake_runner.sh'
   fake.write_text('#!/usr/bin/env bash\nset -eu\nout=""\nfor ((i=1;i<=$#;i++)); do if [[ "${!i}" == --output ]]; then j=$((i+1)); out="${!j}"; fi; done\nprintf "%s\\n" "$*" > "$out/fake_runner_args.txt"\nexit 0\n')
   fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
   env=os.environ.copy(); env.update({'E2_RUNNER_OVERRIDE':str(fake),'E2_CONTROLLED_TEST':'1'})
   cmd=['bash',str(ROOT/'scripts/e2/run_e2_experiment.sh'),'--readiness-only','--diagnostic-only','--diagnostic-params-file',str(ROOT/'scripts/e2/config/original_mrtsp_nav_diagnostic.yaml'),'--algorithm-id','ORIGINAL_MRTSP','--episode-id','diagnostic-budget','--output',str(out),'--configuration',str(ROOT/'scripts/e2/e2_pilot_configuration.json'),'--source-revision','explorer-sha','--deployment-manifest','manifest.json']
   p=subprocess.run(cmd,cwd=ROOT,env=env,capture_output=True,text=True); self.assertEqual(p.returncode,0,p.stderr)
   args=(out/'fake_runner_args.txt').read_text(); self.assertIn('--max-navigate-submissions 8',args); self.assertIn('--params-file '+str(ROOT/'scripts/e2/config/original_mrtsp_nav_diagnostic.yaml'),args)
   request=json.loads((out/'episode_request.json').read_text()); self.assertEqual(request['execution_class'],'DIAGNOSTIC_ONLY'); self.assertEqual(request['formal_episode_admission'],'NOT_ADMITTED'); self.assertEqual(request['max_navigate_submissions'],8); self.assertIsNone(request['diagnostic_navigation_override'])

 def test_ours_diagnostic_override_is_forwarded_and_identity_preserved(self):
  with tempfile.TemporaryDirectory() as d:
   d=Path(d); out=d/'episode'; fake=d/'fake_runner.sh'
   fake.write_text('#!/usr/bin/env bash\nset -eu\nout=""\nfor ((i=1;i<=$#;i++)); do if [[ "${!i}" == --output ]]; then j=$((i+1)); out="${!j}"; fi; done\nprintf "%s\\n" "$*" > "$out/fake_runner_args.txt"\nexit 0\n'); fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
   env=os.environ.copy(); env.update({'E2_RUNNER_OVERRIDE':str(fake),'E2_CONTROLLED_TEST':'1'})
   cmd=['bash',str(ROOT/'scripts/e2/run_e2_experiment.sh'),'--readiness-only','--diagnostic-only','--diagnostic-max-navigate-submissions','100','--algorithm-id','TWO_STAGE_OURS_ONLINE','--episode-id','ours-diagnostic-budget','--output',str(out),'--configuration',str(ROOT/'scripts/e2/e2_pilot_configuration.json'),'--source-revision','explorer-sha','--deployment-manifest','manifest.json']
   p=subprocess.run(cmd,cwd=ROOT,env=env,capture_output=True,text=True); self.assertEqual(p.returncode,0,p.stderr)
   args=(out/'fake_runner_args.txt').read_text(); self.assertIn('--max-navigate-submissions 100',args); self.assertIn('--params-file '+str(ROOT/'scripts/e2/config/tag_ch2_online_explorer_ours.yaml'),args)
   request=json.loads((out/'episode_request.json').read_text()); self.assertEqual(request['execution_class'],'DIAGNOSTIC_ONLY'); self.assertEqual(request['formal_episode_admission'],'NOT_ADMITTED'); self.assertEqual(request['max_navigate_submissions'],100); self.assertEqual(request['diagnostic_navigation_override'],100)

 def test_diagnostic_navigation_override_rejects_invalid_values_before_output(self):
  for value, marker in (('-1','E2_DIAGNOSTIC_NAVIGATION_OVERRIDE_INVALID_INTEGER'),('abc','E2_DIAGNOSTIC_NAVIGATION_OVERRIDE_INVALID_INTEGER'),('101','E2_DIAGNOSTIC_NAVIGATION_OVERRIDE_EXCEEDS_LIMIT')):
   with self.subTest(value=value), tempfile.TemporaryDirectory() as d:
    out=Path(d)/'episode'
    cmd=['bash',str(ROOT/'scripts/e2/run_e2_experiment.sh'),'--readiness-only','--diagnostic-only','--diagnostic-max-navigate-submissions',value,'--algorithm-id','TWO_STAGE_OURS_ONLINE','--episode-id','invalid-diagnostic-budget','--output',str(out),'--configuration',str(ROOT/'scripts/e2/e2_pilot_configuration.json')]
    p=subprocess.run(cmd,cwd=ROOT,capture_output=True,text=True); self.assertNotEqual(p.returncode,0); self.assertIn(marker,p.stderr); self.assertFalse(out.exists())

 def test_ours_diagnostic_params_cannot_replace_frozen_source(self):
  with tempfile.TemporaryDirectory() as d:
   d=Path(d); out=d/'episode'; alternate=d/'alternate.yaml'; alternate.write_text('frontier_explorer: {}\n')
   cmd=['bash',str(ROOT/'scripts/e2/run_e2_experiment.sh'),'--readiness-only','--diagnostic-only','--diagnostic-params-file',str(alternate),'--algorithm-id','TWO_STAGE_OURS_ONLINE','--episode-id','alternate-params','--output',str(out),'--configuration',str(ROOT/'scripts/e2/e2_pilot_configuration.json')]
   p=subprocess.run(cmd,cwd=ROOT,capture_output=True,text=True); self.assertNotEqual(p.returncode,0); self.assertIn('E2_DIAGNOSTIC_PARAMS_NOT_ALLOWED_FOR_OURS',p.stderr); self.assertFalse(out.exists())
 def test_ours_raw_costmap_observer_flag_reaches_e1(self):
  with tempfile.TemporaryDirectory() as d:
   d=Path(d); out=d/'episode'; fake=d/'fake_runner.sh'
   fake.write_text('#!/usr/bin/env bash\nset -eu\nout=""\nfor ((i=1;i<=$#;i++)); do if [[ "${!i}" == --output ]]; then j=$((i+1)); out="${!j}"; fi; done\nprintf "%s\\n" "$*" > "$out/fake_runner_args.txt"\nexit 0\n')
   fake.chmod(fake.stat().st_mode | stat.S_IXUSR)
   env=os.environ.copy(); env.update({'E2_RUNNER_OVERRIDE':str(fake),'E2_CONTROLLED_TEST':'1'})
   cmd=['bash',str(ROOT/'scripts/e2/run_e2_experiment.sh'),'--readiness-only','--algorithm-id','TWO_STAGE_OURS_ONLINE','--episode-id','raw-pair-forwarding','--output',str(out),'--configuration',str(ROOT/'scripts/e2/e2_pilot_configuration.json'),'--source-revision','explorer-sha','--deployment-manifest','manifest.json','--enable-raw-costmap-pair-observability']
   p=subprocess.run(cmd,cwd=ROOT,env=env,capture_output=True,text=True); self.assertEqual(p.returncode,0,p.stderr)
   self.assertIn('--enable-raw-costmap-pair-observability',(out/'fake_runner_args.txt').read_text())
if __name__=="__main__":unittest.main()

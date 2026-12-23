#!/usr/bin/env python3
import json, subprocess, tempfile, unittest

HARNESS = r'''#!/usr/bin/env bash
set -eo pipefail
out="$1"; fake_rc="$2"; trigger=NONE; stage=GATE
if bash -c "exit $fake_rc"; then gate_rc=0; else gate_rc=$?; fi
if [[ "$gate_rc" -ne 0 ]]; then trigger=PERSISTENT_LIFECYCLE_GATE_FAILED; stage=LIFECYCLE_GATE; fi
python3 - "$out" "$gate_rc" "$trigger" "$stage" <<'PY'
import json,sys
json.dump({'gate_rc':int(sys.argv[2]),'cleanup_trigger':sys.argv[3],'stage':sys.argv[4]},open(sys.argv[1],'w'))
PY
exit "$gate_rc"
'''

class ShellExitCapture(unittest.TestCase):
    def test_all_exit_codes_preserved_and_classified(self):
        with tempfile.TemporaryDirectory() as d:
            script=f"{d}/harness.sh"
            with open(script,"w") as stream: stream.write(HARNESS)
            for rc in (0,1,2,124):
                out=f"{d}/{rc}.json"
                p=subprocess.run(["bash",script,out,str(rc)])
                self.assertEqual(p.returncode,rc)
                with open(out) as stream: data=json.load(stream)
                self.assertEqual(data['gate_rc'],rc)
                if rc == 0: self.assertEqual(data['cleanup_trigger'],'NONE')
                else: self.assertEqual(data['cleanup_trigger'],'PERSISTENT_LIFECYCLE_GATE_FAILED')
                self.assertEqual(data['stage'],'GATE' if rc == 0 else 'LIFECYCLE_GATE')

if __name__ == '__main__': unittest.main()

set -eu
python3 -B - <<'PY'
import sys
sys.path.insert(0,'scripts/eval49')
from transport import *
from contracts import plan
sp.run(['docker','run','--rm',*flags(plan()[0],WORK/'probe'),SETUP+'python3 -B -m unittest -v test_entry'],check=True)
PY

from pathlib import Path
import re,sys,json
root=Path(sys.argv[1])
files=0
flag=[]
sensitive=re.compile(rb'-----BE[G]IN [^\r\n]*PRIVATE KEY-----|gh[pousr]_[a-zA-Z0-9]{25,}|github_pat_[a-zA-Z0-9_]+|(?i:authorization:\s*(?:bearer|basic)\s+\S+|https?://[^/\s]+:[^/\s]+@|(?:API[_-]?KEY|ACCESS_TOKEN|SECRET_KEY|password|passwd|auth_token|cookie)\s*[:=]\s*[^\s,]{4,})')
for p in root.rglob('*'):
 if p.is_symlink(): raise ValueError(p)
 if not p.is_file(): continue
 files+=1
 if re.search(r'(?i)^(?:\.env|.*xauthority|\.netrc|.*\.pem|id_rsa|.*credentials.*|.*\.key|.*cookie.*)$',p.name): flag.append(str(p))
 if p.stat().st_size>40*1024*1024: flag.append(str(p))
 if sensitive.search(p.read_bytes()):flag.append(str(p))
 if p.name.endswith(('.container_state.json','.container_prestart_state.json','.before_stop.json')):
  env=json.loads(p.read_bytes())[0]['Config']['Env']
  for entry in env:
   if re.search(r'(?i)token|password|credential|secret|proxy|cookie|api_key',entry.split('=')[0]):flag.append(str(p))
print('scanned',files,'flagged',len(flag),flag[:12])
if flag:raise SystemExit(2)

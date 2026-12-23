import hashlib,zipfile,stat
from pathlib import Path
root=Path(__file__).resolve().parent
sha=root/'SHA256SUMS'
z=root/'V657_CORRIDOR_SIDEROOM_BUNDLE.zip'
def digest(f):
    h=hashlib.sha256()
    for data in iter(lambda:f.read(1048576),b''):h.update(data)
    return h.hexdigest()
paths=sorted(p for p in root.rglob('*') if p.is_file() and p not in (sha,z))
assert all(not p.is_symlink() for p in paths)
with sha.open('x') as out:
    for p in paths:
        with p.open('rb') as f:out.write(digest(f)+'  '+str(p.relative_to(root))+'\n')
with zipfile.ZipFile(z,'x') as bundle:
    for p in paths+[sha]:
        zi=zipfile.ZipInfo(p.relative_to(root).as_posix(),(2026,12,24,0,0,0))
        zi.external_attr=(stat.S_IFREG|p.stat().st_mode&0o777)<<16
        bundle.writestr(zi,p.read_bytes(),compress_type=zipfile.ZIP_DEFLATED,compresslevel=6)
with zipfile.ZipFile(z) as b:
    assert b.read(sha.name)==sha.read_bytes() and len(b.namelist())==len(paths)+1
    for line in sha.read_text().splitlines():
        h,name=line.split('  ',1)
        with b.open(name) as f:assert digest(f)==h,name
print(len(paths),'PASS',z.stat().st_size)

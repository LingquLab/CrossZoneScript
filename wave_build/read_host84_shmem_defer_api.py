"""Read only selected API signatures from the SDK actually used by token build."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
code=r'''
import hashlib,json,re,subprocess
from pathlib import Path
build=Path('/root/deepep-build-validation/ep16-token-b999528-host84-build-v1')
receipt=json.loads((build/'prepare-receipt.json').read_text());cfg=json.loads((build/'config.json').read_text())
sdk=Path(cfg['sdk']);lib=sdk/'lib/libshmem.so'
r=dict(read_only=True,device_launch=False,test_reexecuted=False,sdk=str(sdk),sdk_sha256=hashlib.sha256(lib.read_bytes()).hexdigest(),revision=receipt['revision'],headers_scanned=0,matches=[],related=[])
# Only the active SDK include/source trees, no systemwide search or configuration export.
paths=[]
for sub in ('include','src/device','src/host'):
 p=sdk/sub
 if p.exists():paths += [f for f in p.rglob('*') if f.is_file() and f.suffix in ('.h','.hpp','.cuh','.inl')]
paths=list(dict.fromkeys(paths));r['headers_scanned']=len(paths)
exact=re.compile(r'\bshmem_udma_put_nbi\b')
related=re.compile(r'(?:udma.*(?:defer|flush|doorbell)|(?:defer|flush|doorbell).*udma)',re.I)
for p in paths:
 try:lines=p.read_text(errors='replace').splitlines()
 except OSError:continue
 for i,line in enumerate(lines):
  if exact.search(line):
   # Return a bounded signature/context excerpt, never whole implementation.
   r['matches'].append(dict(file=str(p.relative_to(sdk)),line=i+1,excerpt='\n'.join(lines[max(0,i-1):min(len(lines),i+5)])[:900]))
  elif related.search(line) and len(r['related'])<10:
   r['related'].append(dict(file=str(p.relative_to(sdk)),line=i+1,text=line.strip()[:240]))
r['exact_symbol_found']=bool(r['matches']);r['matches']=r['matches'][:4]
# Inventory token/defer-family names if the exact spelling is absent.
if not r['exact_symbol_found']:
 names=set()
 for p in paths:
  try:text=p.read_text(errors='replace')
  except OSError:continue
  names.update(re.findall(r'\b\w*(?:udma\w*(?:put|defer|flush)|(?:put|defer|flush)\w*udma)\w*\b',text,re.I))
 r['candidate_names']=sorted(names)[:30]
text=json.dumps(r,separators=(',',':'));assert len(text.encode())<=6000;print(text)
'''
ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']('90.90.93.84')
q=subprocess.run([*ssh,'python3 -'],input=code,capture_output=True,text=True,timeout=180)
Path('shmem-defer-api.stderr.log').write_text(q.stderr)
assert q.returncode==0,'Active SDK read failed; inspect saved log'
json.loads(q.stdout);print(q.stdout.strip())

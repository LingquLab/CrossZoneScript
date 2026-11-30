"""Query only the explicitly assigned eight devices; no runtime initialization."""
import concurrent.futures
import json
import re
import subprocess

def probe(index):
 try:
  p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(index)],capture_output=True,text=True,timeout=8)
  if p.returncode: state='unknown'
  elif re.search(r'Process id\s*:',p.stdout): state='busy'
  elif re.search(r'NPU ID\s*:\s*'+str(index)+r'(?:\s|$)',p.stdout): state='idle'
  else: state='unknown'
 except (OSError,subprocess.TimeoutExpired): state='unknown'
 return {'device':index,'state':state}
with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:
 devices=list(pool.map(probe,range(8)))
print(json.dumps({'devices':devices,'safe_to_use':all(d['state']=='idle' for d in devices)}))

import concurrent.futures,json,os,pathlib,re,subprocess,time
def external():
 def check(i):
  try:
   p=subprocess.run(['/usr/local/sbin/npu-smi','info','-t','proc-mem','-i',str(i)],capture_output=True,text=True,timeout=8)
   if p.returncode:return 'unknown'
   ids=re.findall(r'(?im)Process id\s*:\s*(\d+)',p.stdout)
   if not ids:
    return 'idle' if ('No process in device.' in p.stdout or re.search(r'NPU ID\s*:\s*'+str(i)+r'\b',p.stdout)) else 'unknown'
   for pid in ids:
    proc=pathlib.Path('/proc')/pid
    try:
     env=(proc/'environ').read_bytes().split(b'\0')
     if ('MEGAMOE_TEST_RUN_ID='+cfg['run']).encode() not in env or ('MEGAMOE_TEST_ROOT='+cfg['root']).encode() not in env:return 'external'
    except FileNotFoundError:continue
    except OSError:return 'unknown'
   return 'owned'
  except Exception:return 'unknown'
 with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:return list(pool.map(check,range(8)))
print(json.dumps(external()))

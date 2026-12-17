"""Read early preflight termination evidence and runtime exit-code propagation."""
import shlex

import abba_pushonly as abba
from abba_preflight_owners import NODE as OWNER
import tilexr1216_ep16 as driver
from preload_build import OPTS


def main():
    driver.OUTPUT=abba.OUTPUT
    program='import concurrent.futures as cf,hashlib,json,pathlib,re,shlex,subprocess as sp\n'
    program+='opts='+repr(OPTS)+'\nowner='+repr(OWNER)+'\n'
    program+='recipe=pathlib.Path('+repr(str(abba.REMOTE))+')\nreport=recipe.parent/"reports/perf"\n'
    program+='''def one(node):
 p=report/('device-preflight-retry02-node'+str(node)+'.log')
 text=p.read_text(errors='replace');stages=[];cleanup=[]
 for line in text.splitlines():
  if not line.startswith('{'):continue
  try:row=json.loads(line)
  except json.JSONDecodeError:continue
  if row.get('stage','').startswith('ABBA_PREFLIGHT_'):stages.append(row)
  if 'image_cleanup' in row:cleanup.append(row['image_cleanup'])
 assert len(cleanup)==1
 deferred=cleanup[0].get('deferred_directory')
 assert deferred and deferred.startswith('/home/cyj/verified32-sentinel/.image-run.')
 code=owner.replace('__DEFERRED__',repr(deferred))
 code+='\\np=pathlib.Path('+repr(str(recipe/'run-image-pushonly1217.sh'))+')\\n'
 code+='data=p.read_bytes();lines=data.decode().splitlines()\\n'
 code+="selected=[dict(line=i,text=line[:400]) for i,line in enumerate(lines,1) if any(t in line for t in ('subprocess','Popen','returncode','sys.exit','os.chroot','SIGTERM','prctl','timeout'))][:8]\\n"
 code+='print(json.dumps(dict(stage="ABBA_RUNTIME_EXIT_SEMANTICS",sha256=__import__("hashlib").sha256(data).hexdigest(),lines=selected if '+str(node==65)+' else [])),flush=True)\\n'
 r=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),'python3 -c '+shlex.quote(code)],capture_output=True,text=True,timeout=130)
 rows=[json.loads(line) for line in r.stdout.splitlines() if line.startswith('{')]
 assert r.returncode==0 and len(rows)==2,'READ_ONLY_EXIT_QUERY_FAILED'
 terminal=[line[:350] for line in text.splitlines() if re.search(r'(?i)(terminated|killed|signal|timeout|fatal|error:)',line) and not line.startswith('{')]
 return dict(node=node,device_stages=stages,non_json_termination_lines=terminal[:4],state=rows[0],runtime=rows[1])
with cf.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(one,(65,66)))
print(json.dumps(dict(stage='ABBA_PREFLIGHT_EXIT241_EVIDENCE',new_npu_tests=0,processes_stopped=0,nodes=rows)),flush=True)
'''
    code,rows=driver.relay('python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())'),source=program,
                            timeout=160,label='preflight-exit241-read-only')
    assert code==0 and len(rows)==1
    return 0


if __name__=='__main__':
    raise SystemExit(main())

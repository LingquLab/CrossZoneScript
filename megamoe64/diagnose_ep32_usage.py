import json, os, subprocess, tempfile
from pathlib import Path
JOB='7fbb3c25-9e50-4d3d-bed9-3e20cdfb7923'; GATEWAY='csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com'; PORT=31811
NODES=[('10.129.108.192',30062),('10.129.107.164',30106),('10.129.111.95',30107),('10.129.111.111',30108)]
REMOTE=r'''
import concurrent.futures,json,os,pathlib,re,subprocess
JOB='7fbb3c25-9e50-4d3d-bed9-3e20cdfb7923'; NODES=[('10.129.108.192',30062),('10.129.107.164',30106),('10.129.111.95',30107),('10.129.111.111',30108)]
assert os.environ.get('MA_JOB_NAME')=='ma-job-'+JOB and os.environ.get('VC_TASK_INDEX')=='0'
NODE=r"""
import json,os,pathlib,re,subprocess
assert os.environ.get('MA_JOB_NAME')=='ma-job-'+JOB and os.environ.get('VC_TASK_INDEX')==str(INDEX)
def proc_mem(d):
 p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(d)],capture_output=True,text=True,timeout=8,env=dict(os.environ,LC_ALL='C'))
 return p.returncode,sorted({int(x) for x in re.findall(r'Process id\s*:\s*(\d+)',p.stdout,re.I)}),p.stderr[:120]
def usage(d):
 p=subprocess.run(['npu-smi','info','-t','usages','-i',str(d)],capture_output=True,text=True,timeout=8,env=dict(os.environ,LC_ALL='C'))
 lines=[x.strip() for x in p.stdout.splitlines() if re.search(r'usage|util|aicore|aiv|cube|memory',x,re.I)]; vals=[]
 for line in lines: vals += [float(x) for x in re.findall(r'(\d+(?:\.\d+)?)\s*%',line)]
 return p.returncode,vals[:12],lines[:8],p.stderr[:120]
def info(pid):
 out={'pid':pid}
 try:
  path=pathlib.Path('/proc')/str(pid);stat=(path/'stat').read_text().rsplit(')',1)[1].split();hz=os.sysconf('SC_CLK_TCK');up=float(pathlib.Path('/proc/uptime').read_text().split()[0]);argv=[x.decode(errors='replace') for x in (path/'cmdline').read_bytes().split(bytes([0])) if x]
  out.update(name=(path/'comm').read_text().strip()[:80],state=stat[0],elapsed_seconds=max(0,int(up-int(stat[19])/hz)),argv=argv[:8])
 except (OSError,ValueError,IndexError):out['identity']='not_visible_or_exited'
 return out
rows=[]
for d in range(8):
 pr,pids,pe=proc_mem(d);ur,vals,lines,ue=usage(d);rows.append({'device':d,'proc_query_exit':pr,'pids':pids,'usage_query_exit':ur,'usage_percent_values':vals,'usage_lines':lines,'errors':(pe+' '+ue).strip()[:160]})
pids=sorted({x for r in rows for x in r['pids']})
result={'worker':INDEX,'devices':rows,'processes':[info(x) for x in pids],
        'busy_device_count':sum(bool(r['pids']) for r in rows),
        'devices_with_nonzero_usage':sum(any(v>0 for v in r['usage_percent_values']) for r in rows)}
print(json.dumps(result,separators=(',',':')))
"""
def query(item):
 idx,(ip,port)=item;body='JOB='+repr(JOB)+'\nINDEX='+str(idx)+'\n'+NODE;argv=['python3','-'] if idx==0 else ['ssh','-T','-F','/dev/null','-o','BatchMode=yes','-o','ConnectTimeout=10','-o','ConnectionAttempts=1','-o','StrictHostKeyChecking=accept-new','-p',str(port),'root@'+ip,'python3 -']
 try:
  p=subprocess.run(argv,input=body,capture_output=True,text=True,timeout=30); rows=[json.loads(x) for x in p.stdout.splitlines() if x.startswith('{')]; return rows[-1] if p.returncode==0 and rows else {'worker':idx,'error':p.stderr[-240:]}
 except subprocess.TimeoutExpired:return {'worker':idx,'error':'worker query timeout'}
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool: rows=list(pool.map(query,enumerate(NODES)))
print(json.dumps({'job_id':JOB,'workers':rows,'read_only':True},separators=(',',':')))
'''
def main():
 ssh=Path(os.environ.get('SystemRoot','C:/Windows'))/'System32/OpenSSH/ssh.exe';profile=Path(os.environ.get('USERPROFILE','C:/Users/d00943142'));key=next((p for p in [profile/'.ssh/public_huabei3_fp8.pem',profile/'.ssh/public_huabei3_fp8'] if p.is_file()),None);assert ssh.is_file() and key is not None
 with tempfile.TemporaryDirectory() as tmp:
  cfg=Path(tmp)/'ssh-config';cfg.write_text('');argv=[str(ssh),'-T','-F',str(cfg),'-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o','ConnectTimeout=10','-o','ConnectionAttempts=1','-o','ProxyCommand=none','-o','ProxyJump=none','-o','StrictHostKeyChecking=accept-new','-i',str(key),'-p',str(PORT),'root@'+GATEWAY,'env','EP32_USAGE_REMOTE=1','python3','-'];p=subprocess.run(argv,input=REMOTE,capture_output=True,text=True,timeout=100)
 rows=[json.loads(x) for x in p.stdout.splitlines() if x.startswith('{')];assert p.returncode==0 and len(rows)==1,p.stderr[-600:];print(json.dumps(rows[0],separators=(',',':')))
if __name__=='__main__':main()

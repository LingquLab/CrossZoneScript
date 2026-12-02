"""Wait for read-only SSH recovery, then resume one guarded link validation."""
import pathlib,runpy,subprocess,json,concurrent.futures,time,sys
HERE=pathlib.Path(__file__).resolve().parent

def main():
 shared=pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829');m=runpy.run_path(str(shared/'productfa10-performance-driver.py'))
 pre=list(m['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','BatchMode=yes','-o','ConnectTimeout=10']
 sf=pathlib.Path('pair-ssh-resume-status.json');deadline=time.monotonic()+3600
 while True:
  started=time.monotonic()
  def probe(h):
   try:
    p=subprocess.run(pre+['root@'+h,'/root/ep8flow/bin/python -c "print(123)"'],capture_output=True,text=True,timeout=20)
    return {'host':h,'login_ok':p.returncode==0 and p.stdout.strip()=='123','rc':p.returncode}
   except subprocess.TimeoutExpired:return {'host':h,'login_ok':False,'status':'TIMEOUT'}
  with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:rows=list(pool.map(probe,['90.90.93.188','90.90.93.79']))
  state={'status':'SSH_READY' if all(x['login_ok'] for x in rows) else 'WAITING_SSH','hosts':rows,'checked_epoch':time.time()};sf.write_text(json.dumps(state))
  if state['status']=='SSH_READY':break
  if time.monotonic()>=deadline:print(json.dumps(state));return
  time.sleep(max(0,120-(time.monotonic()-started)))
 print(json.dumps(state),flush=True)
 sys.path.insert(0,str(HERE));ns=runpy.run_path(str(HERE/'wait_pair188_79_poll120.py'));ns['main']()
if __name__=='__main__':main()

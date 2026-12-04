import pathlib,runpy,subprocess,json,argparse

def main():
 a=argparse.ArgumentParser();a.add_argument('--args-file');o=a.parse_args();v=json.loads(pathlib.Path(o.args_file).read_text()) if o.args_file else {};b=int(v.get('batch',32));assert b in [32,64,128]
 h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py');pre=list(h['PRE'])+['-o','ConnectTimeout=10','-o','ServerAliveInterval=10'];code='BATCH='+str(b)+'\n'+pathlib.Path(__file__).with_name('ep16_188_hostweights_run_remote.py').read_text();p=subprocess.run(pre+['root@90.90.93.188','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=1550);pathlib.Path('ep16-188-hostweights-BS'+str(b)+'.transport.log').write_text(p.stdout+p.stderr)
 if p.stdout:print(json.dumps(json.loads(p.stdout.splitlines()[-1]),separators=(',',':')))
 assert p.returncode==0,'Test stopped; read saved state before any retry: '+p.stderr[-500:]
if __name__=='__main__':main()

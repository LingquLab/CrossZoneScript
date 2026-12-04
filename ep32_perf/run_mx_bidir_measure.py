import pathlib,runpy,subprocess,json,argparse

def main():
 p=argparse.ArgumentParser();p.add_argument('--args-file');opts=p.parse_args();args=json.loads(pathlib.Path(opts.args_file).read_text()) if opts.args_file else {};n=int(args.get('aiv',8));assert n in [8,16,32]
 h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py');pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
 code='AIV_COUNT='+repr(n)+'\n'+pathlib.Path(__file__).with_name('mx_bidir_measure_remote.py').read_text();r=subprocess.run(pre+['root@90.90.93.81','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=850);pathlib.Path('mx-bidir-n'+str(n)+'-transport.log').write_text(r.stdout+r.stderr)
 if r.stdout:print(json.dumps(json.loads(r.stdout.splitlines()[-1]),separators=(',',':')))
 assert r.returncode==0,'Stopped; inspect saved receipt before any retry: '+r.stderr[-600:]
if __name__=='__main__':main()

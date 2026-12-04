import pathlib,runpy,subprocess,json,argparse

def main():
 parser=argparse.ArgumentParser();parser.add_argument('--args-file');args=parser.parse_args();values=json.loads(pathlib.Path(args.args_file).read_text()) if args.args_file else {};stage=values['stage'];pins={'baseline':'5abd8cb157e1e6d23bae6efe269a21da0f7853ee','P1a':'ba1363dc2e836e3fa76e83be920e63e57f87a7cf','P1b':'985d7af1eeb6460fe24070ed76e17366a0fa3fd4','P2a':'4f89c3b6affedd836b83b2c62e4a7a4ac56fcab8'};prior={'P1a':'baseline','P1b':'P1a','P2a':'P1b'};assert stage in prior;rev=pins[stage];root='/root/deepep-build-validation/ep16-2x8p-'+rev[:12]+'-host79-v1';pred='/root/deepep-build-validation/ep16-2x8p-'+pins[prior[stage]][:12]+'-host79-v1'
 here=pathlib.Path(__file__).parent;h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py');pre=list(h['PRE'])+['-o','UserKnownHostsFile='+str(pathlib.Path('newpair-known-hosts').resolve()),'-o','StrictHostKeyChecking=accept-new','-o','ConnectTimeout=10','-o','ServerAliveInterval=10'];rows=[]
 for batch in [32,64,128]:
  code='CANDIDATE_REV='+repr(rev)+'\nCANDIDATE_ROOT='+repr(root)+'\nPREDECESSOR_ROOT='+repr(pred)+'\nBATCH='+str(batch)+'\n'+(here/'ep16_79_candidate_run_remote.py').read_text();p=subprocess.run(pre+['root@90.90.93.79','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=1550);pathlib.Path('ep16-79-'+stage+'-BS'+str(batch)+'.transport.log').write_text(p.stdout+p.stderr)
  obj=json.loads(p.stdout.splitlines()[-1]) if p.stdout else {'status':'TRANSPORT_OR_SCRIPT_FAILED','error':p.stderr[-300:]};pathlib.Path('ep16-79-'+stage+'-BS'+str(batch)+'.result.json').write_text(json.dumps(obj,indent=2));run=obj.get('run',{});row={'B':batch,'process_exit':p.returncode,'status':obj.get('status'),'run':{k:v for k,v in run.items() if k in ['status','correctness','exit','post_idle','statistics','clock_acceptance','tail_samples','rank_count','error','first_errors']}}
  if obj.get('error'):row['error']=obj['error']
  rows.append(row)
  if p.returncode!=0 or run.get('status')!='PASS':break
 out={'host':'90.90.93.79','stage':stage,'revision':rev,'root':root,'runs':rows,'status':'PASS' if len(rows)==3 and all(x['run'].get('status')=='PASS' for x in rows) else 'STOPPED','full_receipts_saved':True};s=json.dumps(out,separators=(',',':'));assert len(s.encode())<3800;print(s)
if __name__=='__main__':main()

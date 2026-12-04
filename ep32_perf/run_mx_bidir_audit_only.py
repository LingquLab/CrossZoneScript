import pathlib,runpy,subprocess,json

def main():
 h=runpy.run_path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py');pre=list(h['PRE'])+['-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
 code=pathlib.Path(__file__).with_name('mx_bidir_measure_remote.py').read_text();tail="if __name__=='__main__':main()";assert code.endswith(tail+'\n');code=code[:-len(tail+'\n')]+"s=json.loads((R/'result.json').read_text());assert not s['experiment_launched'] and not s.get('runs');v=review(s);print(json.dumps({'status':'STATIC_AUDIT_ONLY_PASS','build_status':s['status'],'experiment_launched':s['experiment_launched'],'quant_minimal_difference':v['quant_codegen'],'device_gate_execution':'NOT_RUN','no_npu_launch':True},separators=(',',':')))\n"
 p=subprocess.run(pre+['root@90.90.93.81','/usr/bin/python3 -'],input=code,capture_output=True,text=True,timeout=120);pathlib.Path('mx-bidir-audit-only.log').write_text(p.stdout+p.stderr)
 if p.stdout:print(json.dumps(json.loads(p.stdout.splitlines()[-1]),separators=(',',':')))
 assert p.returncode==0,'Read-only static audit failed: '+p.stderr[-1200:]
if __name__=='__main__':main()

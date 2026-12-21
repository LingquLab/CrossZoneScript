"""Execute the candidate native summary CLI on accepted node reports."""
from pathlib import Path
import combine_ep16_correctness as runner
from combine_5758_f1_combinations_variants_prepare import REVISION,HOSTS,DESTINATION

def compare_native_reports(nodes,run_name):
    """Copy both reports to node 0 and execute the exact candidate summary CLI."""
    code = """from pathlib import Path
import json,subprocess,sys
root=Path(destination)
assert json.loads((root/'.combine-deployment.json').read_text())['commit']==revision
folder=Path('/home/cyj')/run_name/'native-summary'
folder.mkdir(parents=True,exist_ok=False)
paths=[]
for report in reports:
    path=folder/('node'+str(report['node'])+'.json')
    path.write_text(json.dumps(report,indent=2));paths.append(path)
p=subprocess.run([sys.executable,str(root/'tests/megamoe_pooled/run_combine_variants.py'),'summary',*[str(p) for p in paths],'--baseline','v4'],
                 capture_output=True,text=True,timeout=90)
(folder/'summary.stdout').write_text(p.stdout);(folder/'summary.stderr').write_text(p.stderr)
assert p.returncode==0, 'NATIVE_SUMMARY_FAILED'
summary=json.loads(p.stdout)
(folder/'summary.json').write_text(json.dumps(summary,indent=2))
print('CZD_VARIANTS_SUMMARY '+json.dumps({'host':host,'status':'PASS','summary':summary,'log_dir':str(folder)}))
"""
    prelude=('host='+repr(HOSTS[0])+'\nrevision='+repr(REVISION)+'\ndestination='+repr(DESTINATION)+
             '\nrun_name='+repr(run_name)+'\nreports='+repr([n['native_report'] for n in nodes])+'\n')
    out=runner.remote_program(HOSTS[0],prelude+code,'CZD_VARIANTS_SUMMARY ',125)
    assert out['status']=='PASS'
    return out['summary']

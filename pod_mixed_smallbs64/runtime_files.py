"""Adapt only control routing/container selection; retain exact prepared kernels."""
import ast
from pathlib import Path
import sys
import mixed_config as cfg
sys.path.insert(0,str(Path(__file__).parent.parent/'podc_m128_smallbs64'))
import runtime_bundle


def function(code,name,new):
    node=next(n for n in ast.parse(code).body if isinstance(n,ast.FunctionDef) and n.name==name)
    lines=code.splitlines(keepends=True)
    return ''.join(lines[:node.lineno-1])+new+'\n'+''.join(lines[node.end_lineno:])


def files():
    output=runtime_bundle.files()
    output['constants.py']=('from pathlib import Path\nCOMMITS='+repr({'m128':cfg.COMMIT})+'\nROOT='+repr(cfg.ROOT)
        +'\nCANN='+repr(cfg.CANN)+'\nARTIFACTS='+repr({'m128':cfg.ARTIFACT_ROOT+'/m128'})
        +'\nHOSTS='+repr(cfg.HOSTS)+'\nPORTS='+repr(cfg.PORTS)+'\nCONTAINERS='+repr(cfg.CONTAINERS)
        +'\nGROUPS='+repr(cfg.GROUPS)+'\nRESOURCE_WAIT_SECONDS=1800\nCOMPILER_OVERRIDE="+-U__cpp_concepts"\n')
    controller=output['controller.py'].replace("HOSTS=['7.248.102.'+str(n) for n in range(57,65)]",'from constants import HOSTS,PORTS,CONTAINERS')
    controller=function(controller,'ssh','''def ssh(host,source,timeout=30):
 source=source.replace('"deepep_test"',repr(CONTAINERS[host]))
 p=subprocess.run(['ssh','-T','-p',str(PORTS[host]),'-o','BatchMode=yes','-o','UpdateHostKeys=no','-o','ConnectTimeout=8','root@'+host,'python3 -B -'],input=source,capture_output=True,text=True,timeout=timeout)
 assert p.returncode==0,p.stderr[-700:]
 return json.loads(p.stdout)
''')
    controller=function(controller,'occupancy','''def occupancy():
 def one(host):
  source='import sys,json;sys.path.insert(0,'+repr(str(ROOT))+');from occupancy import inspect_devices;print(json.dumps(inspect_devices()))'
  try:return dict(host=host,**ssh(host,source,25))
  except Exception as exc:return dict(host=host,devices=[],counts=dict(idle=0,busy=0,indeterminate=8),all_idle=False,error_type=type(exc).__name__)
 with ThreadPoolExecutor(max_workers=len(HOSTS)) as pool:nodes=list(pool.map(one,HOSTS))
 summary=dict(environments=len(HOSTS),devices=8*len(HOSTS),idle=sum(n['counts']['idle'] for n in nodes),busy=sum(n['counts']['busy'] for n in nodes),unknown=sum(n['counts']['indeterminate'] for n in nodes))
 partial=[n for n in nodes if 0<n['counts']['busy']<8]
 return dict(safe_to_use=all(n['all_idle'] for n in nodes),summary=summary,environments=nodes,partial_ownership=partial)
''')
    output['controller.py']=controller
    lease=output['lease.py']
    lease='import os\nCONTAINER=os.environ.get("MEGAMOE_TEST_CONTAINER","deepep_test")\n'+lease
    lease=lease.replace("'deepep_test'",'CONTAINER')
    lease=lease.replace("['docker', 'exec', CONTAINER, 'bash'", "['docker', 'exec', '-e', 'MEGAMOE_TEST_MASTER='+os.environ['MEGAMOE_TEST_MASTER'], CONTAINER, 'bash'")
    output['lease.py']=lease
    launch=output['launch.py'].replace("'--master-addr=7.248.102.57'", "'--master-addr='+os.environ['MEGAMOE_TEST_MASTER']")
    launch=launch.replace("PYTHONPATH=str(task/'snapshot')+':'+str(task/'snapshot/tests'),", "PYTHONPATH=str(task/'snapshot')+':'+str(task/'snapshot/tests')+':'+"+repr(cfg.DEPENDENCIES)+",")
    launch=launch.replace('from constants import ARTIFACTS','from constants import ARTIFACTS,COMPILER_OVERRIDE')
    launch=launch.replace("env.update(ASCEND_HOME_PATH=", "env.update(CCC_OVERRIDE_OPTIONS=COMPILER_OVERRIDE,ASCEND_HOME_PATH=")
    launch=launch.replace(" env['ASCEND_PROCESS_LOG_PATH']=", " env['TMPDIR']=str(output/'scratch');Path(env['TMPDIR']).mkdir(parents=True,exist_ok=True)\n env['ASCEND_PROCESS_LOG_PATH']=")
    output['launch.py']=launch
    runner=output['run_server.py']
    runner='from constants import PORTS,CONTAINERS\n'+runner
    runner=runner.replace("['python3', '-B', str(ROOT / 'lease.py')", "['env', 'MEGAMOE_TEST_CONTAINER='+CONTAINERS[host], 'MEGAMOE_TEST_MASTER='+controller.HOSTS[0], 'python3', '-B', str(ROOT / 'lease.py')")
    runner=runner.replace("['ssh', '-T', '-o', 'BatchMode=yes'", "['ssh', '-T', '-p', str(PORTS[host]), '-o', 'BatchMode=yes'")
    output['run_server.py']=runner
    output['prestart_protocol.py']=output['prestart_protocol.py'].replace('within 300 seconds','within 1800 seconds')
    output['verify_server.py']=output['verify_server.py'].replace('PYTHONPATH=str(snapshot),',"PYTHONPATH=str(snapshot)+':'+str(snapshot/'tests')+':'+"+repr(cfg.DEPENDENCIES)+",")
    output['verify_server.py']=output['verify_server.py'].replace('import torch,torch_npu,deep_gemm;assert', 'import torch,torch_npu,deep_gemm,test_mega_moe;assert')
    output['verify_server.py']=('import os\nfrom constants import COMPILER_OVERRIDE\nos.environ["CCC_OVERRIDE_OPTIONS"]=COMPILER_OVERRIDE\n'
        +output['verify_server.py'])
    output['verify_server.py']=output['verify_server.py'].replace("  Path(env['TMPDIR']).mkdir(parents=True,exist_ok=True)","  Path(env['TMPDIR']).mkdir(parents=True,exist_ok=True)\n  env['ASCEND_PROCESS_LOG_PATH']=str(ROOT/'scratch/verify/npu-logs');Path(env['ASCEND_PROCESS_LOG_PATH']).mkdir(parents=True,exist_ok=True)")
    output['verify_server.py']=output['verify_server.py'].replace("assert p.returncode==0,'Host import failed: '","assert p.returncode==0 and 'IMPORT_WITHOUT_NPU_OK' in p.stdout.splitlines(),'Host import incomplete or failed: '")
    output['campaign_policy.py']=(Path(__file__).parent.parent/'podc_m128_smallbs64/bounded_campaign_server.py').read_text()
    for name,code in output.items():ast.parse(code,filename=name)
    return output

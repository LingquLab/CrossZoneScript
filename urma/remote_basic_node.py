"""只读取当前节点上指定容器的基础 Dispatch 部署条件。"""
import json
import subprocess

QUERY = r'''
import glob, json, os, pathlib, platform, shutil
sdk=pathlib.Path('/usr/local/Ascend/cann-9.3.0')
report={'architecture':platform.machine(),'python':platform.python_version(),'npu_initialized':False,
        'sdk_root':str(sdk),'sdk_present':(sdk/'set_env.sh').is_file(),'device_access':{}}
for value in ['/dev/davinci'+str(i) for i in range(8)]+['/dev/davinci_manager','/dev/uburma','/dev/hisi_hdc']:
    report['device_access'][value]=pathlib.Path(value).exists() and os.access(value,os.R_OK|os.W_OK)
report['versions']={}
for value in [sdk/'aarch64-linux/ascend_toolkit_install.info',pathlib.Path('/usr/local/Ascend/driver/version.info')]:
    if value.is_file() and value.stat().st_size<65536:
        report['versions'][str(value)]=[line.strip() for line in value.read_text(errors='replace').splitlines() if '=' in line and line.split('=',1)[0].strip().lower() in ('version','innerversion')][:4]
report['workspace_writable']=pathlib.Path('/workspace').is_dir() and os.access('/workspace',os.W_OK)
report['workspace_free_gib']=round(shutil.disk_usage('/workspace').free/2**30,2) if pathlib.Path('/workspace').is_dir() else None
print(json.dumps(report))
'''

report={'probe':'basic-dispatch-node-v1','npu_test_run':False,'occupancy_checked':False}
try:
    p=subprocess.run(['docker','inspect','deepep_test_zzy'],capture_output=True,text=True,timeout=8)
    report['container_inspect_exit']=p.returncode
    if p.returncode==0:
        data=json.loads(p.stdout)[0]
        report['container_running']=data['State']['Running']
        report['network']=data['HostConfig']['NetworkMode']
        p=subprocess.run(['docker','exec','-i','deepep_test_zzy','python3','-'],input=QUERY,capture_output=True,text=True,timeout=18)
        report['container_probe_exit']=p.returncode
        if p.returncode==0:report['environment']=json.loads(p.stdout)
except (OSError,ValueError,subprocess.TimeoutExpired) as exc:
    report['error_type']=type(exc).__name__
print(json.dumps(report))

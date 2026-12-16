"""固定公开仓库提交，在已知兼容环境完成一次 CPU 原生扩展重编。"""
import base64
import json
from pathlib import Path
import subprocess
import sys
import tempfile

folder=Path(__file__).parent
sys.path.insert(0,str(folder.parent/'ep16_smoke'))
from auth import run_jump
revision='1df84331f0cb5349e7944068a254dc84d6bbf58a'
clone=Path(tempfile.mkdtemp(prefix='gemm-jettycache-'))
git=['git','-c','core.autocrlf=false','-c','core.eol=lf']
commands=[git+['clone','--depth','1','--branch','feat/ep16-send-bench','https://github.com/WUHUastronaut/DeepGEMM-Ascend-public.git',str(clone)],
          git+['-C',str(clone),'fetch','--depth','1','origin',revision],git+['-C',str(clone),'checkout','--detach',revision]]
for command in commands:
    completed=subprocess.run(command,capture_output=True,timeout=120)
    assert completed.returncode==0,'Pinned candidate fetch failed'
assert subprocess.check_output(git+['-C',str(clone),'rev-parse','HEAD'],text=True).strip()==revision
archive=subprocess.check_output(git+['-C',str(clone),'archive','--format=tar',revision])
assert len(archive)<256*1024*1024
remote='''import base64,json,shlex,subprocess
from pathlib import Path
stage=Path('/dev/shm/gemm-ep16-jettycache-native-prepare-4abdd6b8-v1');stage.mkdir(exist_ok=False)
code='import base64;exec(base64.b64decode('+repr(NODE64)+'))'
command=shlex.join(['docker','exec','-i','deepep_test','/usr/local/python3.12.13/bin/python3','-c',code])
p=subprocess.run(['ssh','-T','-o','BatchMode=yes','-o','ConnectTimeout=5','root@7.248.102.57',command],input=base64.b64decode(ARCHIVE64),capture_output=True,timeout=750)
(stage/'build.stdout.log').write_bytes(p.stdout);(stage/'build.stderr.log').write_bytes(p.stderr)
try:r=json.loads(p.stdout)
except ValueError:r=dict(status='MISSING_BUILD_RECEIPT',remote_exit=p.returncode,npu_started=False)
(stage/'result.json').write_text(json.dumps(r,indent=2));print(json.dumps(r))
'''.replace('NODE64',repr(base64.b64encode((folder/'build_node.py').read_bytes()).decode())).replace('ARCHIVE64',repr(base64.b64encode(archive).decode()))
compile(remote,'jettycache-native-build','exec')
record=json.loads(run_jump('python3 -',input_data=remote.encode(),timeout=800))
base=Path('D:/project/moegaMoePod/benchMark测试/gemm-ep16-jettycache-20261216');base.mkdir(parents=True,exist_ok=True)
path=base/'native-build-v1.json';path.write_text(json.dumps(record,indent=2),encoding='utf-8')
record['evidence_saved']=str(path);print(json.dumps(record))
raise SystemExit(0 if record.get('status')=='PREPARED' else 1)

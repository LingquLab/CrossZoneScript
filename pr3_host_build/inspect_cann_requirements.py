"""在已激活CANN的私有venv中只读核对metadata依赖约束，不导入候选包。"""
import argparse
import json
from pathlib import Path
import shlex
import sys

sys.path.insert(0, str(Path(__file__).resolve().parents[1] / 'megamoe_pr22'))
from common import connect

parser = argparse.ArgumentParser(description='读取CANN激活环境中的缺失/冲突依赖，不安装、不执行设备测试')
parser.add_argument('--args-file', type=Path, required=True, help='当前必须为空JSON对象，复用已保存143号canary路径')
assert json.loads(parser.parse_args().args_file.read_text(encoding='utf-8')) == {}
root = Path.cwd() / 'run/pr3-host-build-84048d5e3053'
row = json.loads((root / 'build-canaryenvfix/result.json').read_text(encoding='utf-8'))['nodes'][0]
assert row['host'] == '141.61.94.143' and row['reason'] == 'installed-pip-check_failed'
stage = row['build_root']
assert stage.startswith('/home/c00996840/ai/DeepGEMM-Ascend/deployments/pr3-host-build-84048d5e3053-')
probe = '''import importlib.metadata as m,json
from packaging.requirements import Requirement
from packaging.markers import default_environment
from packaging.version import Version
env=default_environment();env['extra']=''
problems=[]
for distribution in m.distributions():
 for text in distribution.requires or []:
  r=Requirement(text)
  if r.marker and not r.marker.evaluate(env):continue
  assert not r.url,'direct_dependency_url_not_exported'
  wanted=r.name+('['+','.join(sorted(r.extras))+']' if r.extras else '')+str(r.specifier)
  try:
   actual=m.version(r.name)
   if not r.specifier or Version(actual) in r.specifier:continue
   reason='version_conflict'
  except m.PackageNotFoundError:
   actual=None;reason='missing'
  problems.append({'owner':distribution.metadata['Name'],'owner_version':distribution.version,'requirement':wanted,'actual':actual,'reason':reason})
print(json.dumps({'problems':problems,'needed_requirements':sorted(set(row['requirement'] for row in problems)),'npu_tests_run':False}))
'''
command = ('unset ASCEND_HOME_PATH ASCEND_TOOLKIT_HOME ASCEND_OPP_PATH ASCEND_AICPU_PATH; '
           'source /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null 2>&1 && exec ' +
           shlex.quote(stage + '/venv/bin/python') + ' -B -c ' + shlex.quote(probe))
client = connect(row['host'])
try:
    _, stdout, stderr = client.exec_command('bash --noprofile --norc -c ' + shlex.quote(command), timeout=40)
    out, err = stdout.read(), stderr.read()
    code = stdout.channel.recv_exit_status()
    (root / 'cann-requirements.stdout.log').write_bytes(out)
    (root / 'cann-requirements.stderr.log').write_bytes(err)
    assert code == 0, 'metadata_inspection_failed_read_saved_logs'
    result = json.loads(out)
    result.update(action='inspect_cann_metadata_requirements_only', host=row['host'], build_root=stage)
    (root / 'cann-requirements.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    print(json.dumps(result))
finally:
    client.close()

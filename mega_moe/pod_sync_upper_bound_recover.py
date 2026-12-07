#!/usr/bin/env python3
"""恢复同步消融准备阶段的状态；不构建、不启动 NPU。"""
import argparse
import json
import logging
from pathlib import Path
import shlex
import sys

from pod_ep64_mte_read import connect_hosts


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', required=True, type=Path)
    assert json.loads(parser.parse_args().args_file.read_text()) == {'inspect': 'last_preparation'}
    logging.disable(logging.CRITICAL)
    sys.path.insert(0, str(Path.cwd().parent / '9892bfb4-9139-485f-b1c8-82657febd9e8/urma-bench/ssh-deps'))
    host_source = r'''import json,pathlib
root=pathlib.Path('/tmp/mega-moe-ceab9981-sync-upper-bound/prepare-sync-upper-prepare-2')
p=root/'execution.json'
report={'read_only':True,'remote_receipt_exists':p.is_file()}
if p.is_file():
 receipt=json.loads(p.read_text());report['remote_receipt']=receipt
 report['process_identity']={}
 for key,expected in (('supervisor_pid','python'),('pid','docker')):
  process=pathlib.Path('/proc')/str(receipt[key])
  try:
   command=(process/'comm').read_text().strip()
   arguments=(process/'cmdline').read_bytes().decode(errors='replace')
   report['process_identity'][key]={'exists':True,'expected_command':command.startswith(expected),'matches_segment':'sync-upper-prepare-2' in arguments}
  except OSError:report['process_identity'][key]={'exists':False}
print(json.dumps(report,separators=(',',':')))
'''
    container_source = r'''import hashlib,json,os,pathlib,re,subprocess
root=pathlib.Path('/deepep-test/megamoe-ep64-results/codex-ceab9981-sync-upper-bound')
logs=root/'segment-prepare-sync-upper-prepare-2'
expected={'base':'a498698415570fe47b11a34ab788ccb8e0be5218','candidate':'75111721bf173d3e7edbe206bb998320267cc512'}
report={'read_only':True,'tests_started':False,'prepared':False,'builds':[]}
prepared=root/'prepared.json'
if prepared.is_file():
 saved=json.loads(prepared.read_text());assert {r['variant']:r['revision'] for r in saved['builds']}==expected
 for row in saved['builds']:
  source=pathlib.Path('/workspace/codex-ceab9981-sync-upper-bound')/row['variant']
  assert subprocess.check_output(['git','-C',str(source),'rev-parse','HEAD'],text=True).strip()==row['revision']
  libraries=list((pathlib.Path(row['snapshot'])/'deep_gemm').glob('_C*.so'))
  assert len(libraries)==1 and hashlib.sha256(libraries[0].read_bytes()).hexdigest()==row['native_sha256']
  report['builds'].append({'variant':row['variant'],'revision':row['revision'],'artifact_verified':True})
 report['prepared']=True
if (logs/'result.json').is_file():
 result=json.loads((logs/'result.json').read_text())
 report['last_result']={key:result.get(key) for key in ('status','error_type','reason')}
report['processes']=[]
for p in pathlib.Path('/proc').iterdir():
 if not p.name.isdecimal() or int(p.name)==os.getpid():continue
 try:
  args=(p/'cmdline').read_bytes().decode(errors='replace').split('\0')
  if any('/workspace/codex-ceab9981-sync-upper-bound/' in arg or '/.megamoe-runs/code/.prepare.' in arg or (arg.startswith('{') and json.loads(arg).get('segment')=='sync-upper-prepare-2') for arg in args if arg):
   report['processes'].append([int(p.name),(p/'comm').read_text().strip()])
 except (OSError,ValueError,AttributeError):pass
if not report['prepared']:
 package=logs/'candidate-package.log'
 report['package_bytes']=package.stat().st_size if package.is_file() else None
 if package.is_file():
  lines=package.read_text(errors='replace').splitlines()
  report['package_tail']=[line[:200] for line in lines[-2:] if not re.search(r'password|secret|token=',line,re.I)]
  report['compiler_errors']=[line[:300] for line in lines if re.search(r'error:|fatal error:|undefined reference|FAILED:',line) and not re.search(r'password|secret|token=',line,re.I)][:4]
text=json.dumps(report,separators=(',',':'));assert len(text.encode())<1800;print(text)
'''
    clients = {}
    try:
        client = connect_hosts(clients, (0,))[0]
        for command in (['python3', '-c', host_source],
                        ['timeout', '-k', '3', '30', 'docker', 'exec', 'deepep_test', '/usr/bin/python3', '-c', container_source]):
            stdin, out, err = client.exec_command(shlex.join(command), timeout=40)
            stdin.close()
            raw, errors = out.read(1801), err.read(1200)
            assert out.channel.recv_exit_status() == 0 and not errors and len(raw) <= 1800
            print(json.dumps(json.loads(raw), separators=(',', ':')), flush=True)
    finally:
        for client in clients.values():
            client.close()


if __name__ == '__main__':
    try:
        main()
    except Exception as error:
        print(json.dumps({'status': 'FAIL', 'error_type': type(error).__name__, 'read_only': True, 'tests_started': False}))
        raise SystemExit(2)

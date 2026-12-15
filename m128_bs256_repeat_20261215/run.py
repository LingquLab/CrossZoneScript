"""Run the prepared single case in foreground and preserve its tmpfs records."""
import json
import common

ARCHIVE = r'''from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import base64,hashlib,json,pathlib,shutil,subprocess
root=pathlib.Path(ROOT_VALUE);ready=json.loads((root/'offline-state.json').read_text())
state=json.loads((root/'benchmark-state.json').read_text())
stamp=datetime.now(timezone.utc).strftime('%Y%m%dT%H%M%S%fZ')
target=pathlib.Path('/home/hzy/test-runs/pr43-m128-bs256-repeat-20261215-evidence')/stamp
target.mkdir(parents=True)
shutil.copytree(root,target/'bastion',symlinks=True)
probe=r"""import base64,io,json,pathlib,tarfile
folder=pathlib.Path(ROOT_VALUE)/'runtime/results';buffer=io.BytesIO();total=0
with tarfile.open(fileobj=buffer,mode='w:gz') as archive:
 for p in sorted(folder.rglob('*')):
  if p.is_symlink() or not p.is_file():continue
  assert total+p.stat().st_size<=64*1024*1024,'Evidence exceeds bounded archive; preserve tmpfs and inspect'
  archive.add(p,arcname=str(p.relative_to(folder)),recursive=False);total+=p.stat().st_size
print(json.dumps(dict(data=base64.b64encode(buffer.getvalue()).decode(),source_bytes=total)))
"""
containers={n['host']:n['container'] for n in ready['nodes'] if n['pass_']}
def one(host):
 code='import json,subprocess\np=subprocess.run('+repr(['docker','exec','-i',containers[host],'python3','-B','-'])+',input='+repr(probe)+',capture_output=True,text=True,timeout=45)\nassert p.returncode==0,p.stderr[-900:]\nprint(p.stdout)\n'
 p=subprocess.run(['ssh','-T','-p',str(PORTS_VALUE[host]),'-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,'python3 -B -'],input=code,capture_output=True,text=True,timeout=60)
 assert p.returncode==0,p.stderr[-900:]
 item=json.loads(p.stdout);data=base64.b64decode(item.pop('data'));path=target/(host+'-results.tar.gz');path.write_bytes(data)
 digest=hashlib.sha256(data).hexdigest();assert hashlib.sha256(path.read_bytes()).hexdigest()==digest
 return dict(host=host,path=str(path),sha256=digest,bytes=len(data),**item)
with ThreadPoolExecutor(max_workers=4) as pool:nodes=list(pool.map(one,state['selected_hosts']))
result=dict(root=str(target),nodes=nodes,archives_verified=len(nodes),tmpfs_retained=True,files_deleted=0)
(target/'archive-manifest.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result))
'''


def source():
    return r'''import json,pathlib,subprocess
root=pathlib.Path(ROOT_VALUE)
assert json.loads((root/'offline-state.json').read_text())['pass_']
assert not (root/'once.json').exists(),'Already accepted; inspect saved state rather than rerun'
p=subprocess.run(['python3','-B',str(root/'runtime/repeat_server.py')],capture_output=True,text=True,timeout=1200)
assert p.stdout.strip(),'Controller produced no summary; inspect saved state: '+p.stderr[-1600:]
result=json.loads(p.stdout)
assert (p.returncode==0)==bool(result['pass_'])
print(json.dumps(result))
'''.replace('ROOT_VALUE', repr(common.ROOT))


if __name__ == '__main__':
    result = common.jump(source(), 1250)
    common.save('result.json', result)
    try:
        archive = common.jump(ARCHIVE.replace('ROOT_VALUE', repr(common.ROOT)).replace(
            'PORTS_VALUE', repr(common.PORTS)), 150)
        result['durable_evidence'] = archive
        common.save('durable-evidence.json', archive)
    except Exception as exc:
        result['archive_error'] = str(exc)[-1600:]
    common.save('result.json', result)
    print(json.dumps(result))
    raise SystemExit(0 if result['pass_'] and not result.get('archive_error') else 1)

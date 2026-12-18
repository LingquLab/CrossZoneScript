"""从59复制稀疏快照到62/63并仅部署ABEF；不启动预检或测试。"""
import json
from pathlib import Path, PurePosixPath
import shlex
import sys

HERE = Path(__file__).resolve().parent
sys.path[:0] = [str(HERE), str(HERE.parent / 'pod2_32')]
import abef_deploy1218 as deploy
from abef6263_fixture1218 import RECIPE, sources

OUTPUT = Path('D:/1-code/261209_mega/profiling/1218_pod3_abef6263_ep16')


def copy_snapshot():
    helper = (HERE / 'abef_copy6263_node1218.py').read_text()
    program = 'import concurrent.futures as cf,hashlib,json,pathlib,shlex,subprocess as sp\n'
    program += 'opts=' + repr(deploy.experiment.OPTS) + '\nhelper_source=' + repr(helper) + '\n'
    program += '''stage=pathlib.Path('/home/cyj/combine32-compare/pod3abef6263-1218/transfer');stage.mkdir(parents=True,exist_ok=True)
helper=stage/'abef_copy6263_node1218_v2.py'
def send_helper(node):
 code='import pathlib,sys;p=pathlib.Path('+repr(str(helper))+');p.parent.mkdir(parents=True,exist_ok=True);s=sys.stdin.read();assert not p.exists() or p.read_text()==s;p.write_text(s)'
 result=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),'python3 -c '+shlex.quote(code)],input=helper_source,capture_output=True,text=True,timeout=40)
 assert result.returncode==0,'SPARSE_COPY_HELPER_TRANSFER_FAILED'
send_helper(59)
result=sp.run(['ssh',*opts,'root@7.248.102.59',shlex.join(['python3',str(helper),'--node','59','--pack'])],stdin=sp.DEVNULL,capture_output=True,text=True,timeout=180)
(stage/'source-pack-v2.log').write_text(result.stdout+'\\n'+result.stderr)
rows=[json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
assert result.returncode==0 and len(rows)==1,'SPARSE_SOURCE_PACK_FAILED'
bundle=rows[0];archive=stage/'sparse-source-v2.tar.gz'
if archive.exists():
 with archive.open('rb') as stream:assert hashlib.file_digest(stream,'sha256').hexdigest()==bundle['sha256']
else:
 temporary=archive.with_suffix('.gz.part')
 with temporary.open('xb') as stream:
  result=sp.run(['ssh',*opts,'root@7.248.102.59','cat '+shlex.quote(bundle['archive'])],stdin=sp.DEVNULL,stdout=stream,stderr=sp.PIPE,timeout=150)
 assert result.returncode==0 and temporary.stat().st_size==bundle['bytes']
 with temporary.open('rb') as stream:assert hashlib.file_digest(stream,'sha256').hexdigest()==bundle['sha256']
 temporary.rename(archive)
def one(node):
 send_helper(node)
 with archive.open('rb') as stream:
  result=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),shlex.join(['python3',str(helper),'--node',str(node),'--install-sha',bundle['sha256']])],stdin=stream,capture_output=True,text=True,timeout=240)
 (stage/('install-v2-node'+str(node)+'.log')).write_text(result.stdout+'\\n'+result.stderr)
 rows=[json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
 assert result.returncode==0 and len(rows)==1,'SPARSE_SNAPSHOT_INSTALL_FAILED'
 return rows[0]
with cf.ThreadPoolExecutor(max_workers=2) as pool:nodes=list(pool.map(one,[62,63]))
receipt=dict(stage='ABEF_6263_SNAPSHOT_COPY_COMPLETE',nodes=nodes,bundle=bundle,new_npu_tests=0,processes_stopped=0)
(stage/'copy-complete-v2.json').write_text(json.dumps(receipt,indent=2))
print(json.dumps(receipt,separators=(',',':')),flush=True)
'''
    code, rows = deploy.experiment.driver.relay('python3 -c ' + shlex.quote('import sys;exec(sys.stdin.read())'),
                                                source=program, timeout=550, label='abef6263-snapshot-copy')
    assert code == 0 and len(rows) == 1 and len(rows[0]['nodes']) == 2


def main():
    experiment = deploy.experiment
    experiment.NODES = [62, 63]
    experiment.RECIPE = PurePosixPath(RECIPE.as_posix())
    experiment.OUTPUT = OUTPUT
    experiment.sources = sources
    OUTPUT.mkdir(parents=True, exist_ok=True)
    experiment.driver.OUTPUT = OUTPUT
    copy_snapshot()
    return deploy.main()


if __name__ == '__main__':
    raise SystemExit(main())

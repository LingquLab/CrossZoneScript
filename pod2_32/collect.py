"""经跳板机下载指定结果，在绿区 Windows 上转换 BIN 与 trace。"""
import argparse
import hashlib
import json
from pathlib import Path
import re
import shlex
import shutil
import subprocess as sp
import sys
import tarfile

import native_trace


def digest(path):
    with path.open('rb') as stream:return hashlib.file_digest(stream,'sha256').hexdigest()


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path)
    args=parser.parse_args()
    params=json.loads(args.args_file.read_text(encoding='utf-8')) if args.args_file else {}
    assert set(params)<= {'export_id','cases','output_dir','recipe_subdir','include_routing','convert','source_variants','nodes','world_size'}
    nodes=params.get('nodes',[65,66,67,68]);world=params.get('world_size',32)
    assert world in (16,32) and len(nodes)==world//8 and len(set(nodes))==len(nodes)
    assert all(node in (65,66,67,68) for node in nodes)
    assert world==32 or params.get('convert') is False, 'EP16_USES_EXPLICIT_RANK_CONVERSION'
    export_id=params.get('export_id','smoke02-export01')
    cases=params.get('cases',['sentinel-32p-bs32-smoke02-smoke-mte'])
    assert re.fullmatch('[a-z0-9.-]{1,40}',export_id)
    stage=Path('D:/1-code/261209_mega/sentinel32-compare')
    # 上一轮的 idle gate 记录只作为资源状态证据。
    previous=stage/'smoke03-relay.log'
    if previous.is_file():
        for line in previous.read_text(encoding='utf-8',errors='replace').splitlines():
            if not line.startswith('{'):continue
            row=json.loads(line)
            if row.get('stage')=='WAITING_FOR_IDLE':
                print(json.dumps(dict(stage='PREVIOUS_IDLE_GATE',case=row.get('case'),nodes=[dict(node=n['node'],idle=list(n.get('occupancy',{}).values()).count('idle'),busy=list(n.get('occupancy',{}).values()).count('busy'),unknown=list(n.get('occupancy',{}).values()).count('unknown')) for n in row['nodes']])))
    out=Path(params['output_dir']) if 'output_dir' in params else stage/'reports'/export_id
    assert out.resolve().is_relative_to(Path('D:/1-code/261209_mega').resolve())
    assert not out.exists(),'EXISTING_EXPORT_NOT_REPLAYED'
    out.mkdir(parents=True)
    opts=['-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o','UpdateHostKeys=no','-o','ForwardAgent=no','-o','ConnectTimeout=8']
    ssh=shutil.which('ssh.exe') or shutil.which('ssh')
    base=[ssh,'-i','C:/Users/c00838614/.ssh/codex_tilexr_ep_demo_ed25519','-p','8120',*opts,'root@7.221.134.132']
    exporter=Path(__file__).with_name('node_export.py').read_text(encoding='utf-8')
    remote='import concurrent.futures as cf,hashlib,json,pathlib,shlex,subprocess as sp\nopts='+repr(opts)+'\nexporter='+repr(exporter)+'\nexport_id='+repr(export_id)+'\ncases='+repr(cases)+'\n'
    remote+='extra='+repr({key:params[key] for key in ('recipe_subdir','include_routing','source_variants','nodes','world_size') if key in params})+'\n'
    remote+='nodes='+repr(nodes)+'\n'
    remote+='''root=pathlib.Path('/home/cyj/combine32-compare/artifacts')
root.mkdir(exist_ok=True)
def one(node):
 config=dict(export_id=export_id,node=node,rank=nodes.index(node),cases=cases,**extra)
 command='python3 -c '+shlex.quote('import sys;exec(sys.stdin.read())')+' '+shlex.quote(json.dumps(config))
 r=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),command],input=exporter,capture_output=True,text=True,timeout=300)
 if r.returncode:return dict(node=node,exit_code=r.returncode,detail=r.stdout[-250:])
 info=json.JSONDecoder().raw_decode(r.stdout.lstrip())[0]
 destination=root/pathlib.Path(info['archive']).name
 assert not destination.exists(),'EXISTING_RELAY_ARCHIVE'
 with destination.open('xb') as stream:
  transfer=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),'cat '+shlex.quote(info['archive'])],stdin=sp.DEVNULL,stdout=stream,stderr=sp.PIPE,timeout=180)
 assert transfer.returncode==0 and destination.stat().st_size==info['bytes']
 with destination.open('rb') as stream:assert hashlib.file_digest(stream,'sha256').hexdigest()==info['sha256']
 return dict(info,relay_archive=str(destination),exit_code=0)
with cf.ThreadPoolExecutor(max_workers=4) as pool: rows=list(pool.map(one,nodes))
print(json.dumps(rows))
raise SystemExit(0 if all(row['exit_code']==0 for row in rows) else 1)
'''
    result=sp.run([*base,'python3 -c "import sys;exec(sys.stdin.read())"'],input=remote,capture_output=True,text=True,timeout=550)
    (out/'relay.log').write_text(result.stdout+'\n'+result.stderr,encoding='utf-8')
    assert result.returncode==0,'GREEN_ARCHIVE_EXPORT_FAILED'
    rows=json.JSONDecoder().raw_decode(result.stdout.lstrip())[0]
    assert len(rows)==len(nodes) and all(r['exit_code']==0 for r in rows)
    needed=sum(r['expanded_bytes'] for r in rows)*2+512*1024**2
    assert shutil.disk_usage(out).free>needed,'WINDOWS_ARTIFACT_SPACE_INSUFFICIENT'
    archives=out/'archives';archives.mkdir()
    for row in rows:
        archive=archives/Path(row['relay_archive']).name
        with archive.open('xb') as stream:
            transfer=sp.run([*base,'cat '+shlex.quote(row['relay_archive'])],stdin=sp.DEVNULL,stdout=stream,stderr=sp.PIPE,timeout=240)
        assert transfer.returncode==0 and archive.stat().st_size==row['bytes'] and digest(archive)==row['sha256']
        with tarfile.open(archive,'r:gz') as tar:
            for item in tar:
                assert item.isfile() and not item.name.startswith('/') and '..' not in Path(item.name).parts
                target=out/item.name
                assert target.resolve().is_relative_to(out.resolve())
                data=tar.extractfile(item).read()
                if target.exists():assert target.read_bytes()==data,'CONFLICTING_SHARED_METADATA'
                else:
                    target.parent.mkdir(parents=True,exist_ok=True);target.write_bytes(data)
    (out/'archive-manifest.json').write_text(json.dumps(rows,indent=2)+'\n',encoding='utf-8')
    if not params.get('convert',True):
        print(json.dumps(dict(stage='RAW_ARTIFACTS_READY',root=str(out),cases=len(cases),
            current_occupancy=[dict(node=r['node'],idle=r['occupancy'].count('idle'),busy=r['occupancy'].count('busy'),
                unknown=r['occupancy'].count('unknown'),temporary_mounts=r['temporary_mounts']) for r in rows])))
        return 0
    shutil.copy2(Path(__file__).with_name('native_trace.py'),out/'convert-traces.py')
    summary=native_trace.process(out)
    print(json.dumps(dict(stage='ARTIFACTS_READY',root=str(out),profiling_cases=summary['profiling_cases'],performance_cases=summary['performance_cases'],
        comparison_rows=len(summary['comparison']),binary_files=sum(r.get('binary_files',0) for r in summary['results']),
        trace_json=[r['trace_json'] for r in summary['results'] if r['kind']=='profiling'],
        current_occupancy=[dict(node=r['node'],idle=r['occupancy'].count('idle'),busy=r['occupancy'].count('busy'),unknown=r['occupancy'].count('unknown'),temporary_mounts=r['temporary_mounts']) for r in rows])))
    return 0


if __name__=='__main__':
    try:raise SystemExit(main())
    except Exception as error:
        print('ARTIFACT_COLLECTION_FAILED',type(error).__name__,str(error)[:200],file=sys.stderr)
        raise SystemExit(1)

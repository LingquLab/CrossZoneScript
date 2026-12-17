"""仅打包指定测试结果；归档和元数据仍保留在绿区。"""
import hashlib
import json
from pathlib import Path
import re
import subprocess as sp
import sys
import tarfile

ROOT=Path('/home/cyj/combine32-compare')


def main():
    config=json.loads(sys.argv[1])
    export_id=config['export_id'];node=config['node'];rank=config['rank'];cases=config['cases']
    recipe=ROOT/config.get('recipe_subdir','recipe')
    assert recipe.resolve().is_relative_to(ROOT) and not recipe.is_symlink()
    nodes=config.get('nodes',[65,66,67,68]);world=config.get('world_size',32)
    assert world in (16,32) and len(nodes)==world//8 and len(set(nodes))==len(nodes)
    assert all(value in range(57,65) for value in nodes)
    assert re.fullmatch('[a-z0-9.-]{1,40}',export_id) and node in nodes and rank==nodes.index(node)
    assert cases and len(cases)<=40 and len(cases)==len(set(cases))
    members=[]
    for case in cases:
        assert re.fullmatch(r'(sentinel|pr3)-'+str(world)+r'p-bs(32|64|128|256|512|1024)-[a-z0-9.-]+-(mte|urma)',case)
        output=ROOT/case/('node'+str(rank))
        assert (output/'exit').read_text().strip()=='0','INNER_TEST_NOT_SUCCESSFUL'
        for global_rank in range(rank*8,rank*8+8):
            path=output/('rank%02d.json'%global_rank)
            records=json.loads(path.read_text())
            assert records and all(row['rank']==global_rank and row['world_size']==world for row in records)
            members.append((path,'cases/'+case+'/'+output.name+'/'+path.name))
            if config.get('include_routing',False):
                routing=output/('rank%02d-routing.json'%global_rank)
                info=json.loads(routing.read_text())
                assert info['seed']==20261215+global_rank and len(info['permutation'])==records[-1]['tokens']
                assert all(row['routing']=='balanced-token-permutation' and row['permutation_sha256']==info['permutation_sha256']
                    and row['routes_sha256']==info['routes_sha256'] for row in records)
                members.append((routing,'cases/'+case+'/'+output.name+'/'+routing.name))
            if records[-1].get('abba'):
                sys.path.insert(0,str(recipe))
                from abba_pushonly_common import validate_records
                identity_path=output/('rank%02d-abba-identity.json'%global_rank)
                identity=json.loads(identity_path.read_text())
                phase='profile' if any(row['profiled'] for row in records) else 'perf'
                validate_records(records,identity,phase)
                from rank_offset_contract1217 import check_evidence,KERNEL_SHA
                offset_path=output/('rank%02d-rank-offset.json'%global_rank)
                check_evidence(json.loads(offset_path.read_text()),global_rank)
                assert phase=='perf' and identity['binary_before']['sha256']==KERNEL_SHA
                members.append((offset_path,'cases/'+case+'/'+output.name+'/'+offset_path.name))
                members.append((identity_path,'cases/'+case+'/'+output.name+'/'+identity_path.name))
                for row in records:
                    if not row['profiled']:continue
                    expected=f'rank{global_rank:02d}-abba{row["position"]}-{row["mode"]}-bank{row["bank"]}-phase.npy'
                    assert row['trace_file']==expected
                    meta=(output/expected).with_suffix('.json')
                    info=json.loads(meta.read_text())
                    assert info['complete'] and info['records']>0 and info['dropped']==0
                    assert info['clock_alignment']==row['alignment']
                    for item in (meta,meta.with_suffix('.npy')):
                        members.append((item,'cases/'+case+'/'+output.name+'/'+item.name))
            elif records[-1]['profiled']:
                last=records[-1]
                if last.get('push_only'):
                    assert last['payload_checked'] and last['mismatch']==last['nan']==0
                    assert last['reduced_output_untouched'] and not last['output_checked'] and not last['tail_restore_checked']
                else:
                    assert last['mismatch']==last['nan']==last['tail_mismatch']==0
                meta=output/('rank%02d-phase.json'%global_rank)
                info=json.loads(meta.read_text())
                assert info['complete'] and info['records']>0 and info['dropped']==0
                for item in (meta,meta.with_suffix('.npy')):
                    assert item.is_file()
                    members.append((item,'cases/'+case+'/'+output.name+'/'+item.name))
        members.append((output/'exit','cases/'+case+'/'+output.name+'/exit'))
    variants = config.get('source_variants') or {'sentinel': 'sentinel', 'original': 'original'}
    for name in ('benchmark-plan.json', *(f'phase-names-{variant}.json' for variant in variants)):
        members.append((recipe/name,'meta/'+name))
    if any('-bs1024-' in case for case in cases) and config.get('include_routing',False):
        capacity=ROOT/'randomshift1215large/capacity/manifest.json'
        assert json.loads(capacity.read_text())['data_mib']==2432
        members.append((capacity,'meta/capacity-node'+str(node)+'.json'))
    for variant,source in variants.items():
        assert re.fullmatch('[a-z0-9-]+',variant)
        assert re.fullmatch('[a-z0-9-]+',source)
        members.append((ROOT/source/'ep32-build-source.json','meta/'+variant+'-build-source.json'))
    for path,name in members:
        assert path.is_file() and not path.is_symlink() and path.resolve().is_relative_to(ROOT)
    folder=ROOT/'artifacts';folder.mkdir(exist_ok=True)
    archive=folder/(export_id+'-node'+str(node)+'.tar.gz')
    assert not archive.exists(),'EXISTING_ARCHIVE_NOT_OVERWRITTEN'
    with tarfile.open(archive,'x:gz',compresslevel=1) as tar:
        for path,name in members:tar.add(path,arcname=name,recursive=False)
    with archive.open('rb') as stream:digest=hashlib.file_digest(stream,'sha256').hexdigest()
    occupancy=[]
    for device in range(8):
        try:
            r=sp.run(['timeout','5','npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=7)
            occupancy.append('busy' if re.search(r'Process id\s*:\s*\d+',r.stdout) else 'idle' if r.returncode==0 and 'No process in device.' in r.stdout else 'unknown')
        except sp.TimeoutExpired:occupancy.append('unknown')
    print(json.dumps(dict(node=node,archive=str(archive),sha256=digest,bytes=archive.stat().st_size,
        expanded_bytes=sum(p.stat().st_size for p,_ in members),files=len(members),cases=cases,occupancy=occupancy,
        temporary_mounts=sum('/home/cyj/verified32-sentinel/.image-run.' in line for line in Path('/proc/self/mountinfo').read_text().splitlines()))))
    return 0


if __name__=='__main__':
    try:raise SystemExit(main())
    except Exception as error:
        print(json.dumps(dict(error=type(error).__name__,detail=str(error)[:180])))
        raise SystemExit(1)

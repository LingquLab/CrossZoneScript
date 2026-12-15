"""每个原始 rank BIN 对应一个 JSON；所有 case 目录放在同一层。"""
import hashlib
import json
from pathlib import Path
import re
import shutil

import native_trace

ROOT = Path('D:/1-code/261209_mega/sentinel32-compare/reports/matrix01-export05')
OUTPUT = Path('D:/1-code/261209_mega/combine32-bin-json')


def digest(path):
    with path.open('rb') as stream:
        return hashlib.file_digest(stream, 'sha256').hexdigest()


def lane_identity(lane):
    core,sub=divmod(lane,3)
    return ('AIC',core,0) if sub==0 else ('AIV',2*core+sub-1,1)


def metadata_events(rank,lanes):
    assert lanes>0 and lanes%3==0
    for group,group_index,count in (('AIC',0,lanes//3),('AIV',1,2*lanes//3)):
        pid=2*rank+group_index
        yield dict(ph='M',name='process_name',pid=pid,args=dict(name=f'Rank {rank:02d} {group}'))
        yield dict(ph='M',name='process_sort_index',pid=pid,args=dict(sort_index=group_index))
        for core in range(count):
            yield dict(ph='M',name='thread_name',pid=pid,tid=core,args=dict(name=f'{group} {core:02d}'))
            yield dict(ph='M',name='thread_sort_index',pid=pid,tid=core,args=dict(sort_index=core))


def convert_rank(source, info, names, rank, binary, trace):
    assert source.is_file() and digest(source)==info['sha256']
    if binary.exists():
        assert digest(binary)==info['sha256'], 'DESTINATION_BIN_DIFFERS'
    else:
        shutil.copy2(source, binary)
    assert digest(binary)==info['sha256']
    # 逐条保留原始 rank-local 时间戳和字段，不添加推算出来的区间。
    temporary = trace.with_suffix('.json.part')
    records = 0
    metadata=list(metadata_events(rank,info['shape'][0]))
    with temporary.open('w', encoding='utf-8') as stream:
        stream.write('{"traceEvents":[')
        for index,event in enumerate(metadata):
            if index:stream.write(',')
            json.dump(event,stream,separators=(',',':'))
        decoded=sorted(native_trace.lanes(binary,info),key=lambda item:(lane_identity(item[0])[2],lane_identity(item[0])[1]))
        for lane, _, _, rows in decoded:
            group,core,group_index=lane_identity(lane)
            for begin,end,code,task,d0,d1,flags,reserved in rows:
                assert str(code) in names, 'UNKNOWN_PHASE_EVENT'
                event = dict(ph='X', name=names[str(code)], cat=group,pid=2*rank+group_index,tid=core,
                    ts=begin/1000, dur=(end-begin)/1000,
                    args=dict(begin_cycle=begin, end_cycle=end, event=code, task=task,
                        detail0=d0, detail1=d1, flags=flags, reserved=reserved,rank=rank,lane=lane))
                stream.write(',')
                json.dump(event, stream, separators=(',', ':'), allow_nan=False)
                records += 1
        stream.write(']}\n')
    assert records==info['records'] and records>0, 'RAW_RECORD_COUNT_MISMATCH'
    # 每个生成文件都重新读取，检查记录数、单位字段和时间字段。
    parsed = json.loads(temporary.read_text(encoding='utf-8'))
    events=parsed['traceEvents']
    assert set(parsed)=={'traceEvents'} and events[:len(metadata)]==metadata
    raw=events[len(metadata):]
    assert len(raw)==records
    ordering=[]
    for event in raw:
        group,core,group_index=lane_identity(event['args']['lane'])
        assert event['ph']=='X' and event['pid']==2*rank+group_index and event['tid']==core and event['cat']==group
        assert event['args']['rank']==rank and event['ts']==event['args']['begin_cycle']/1000
        assert event['dur']==(event['args']['end_cycle']-event['args']['begin_cycle'])/1000
        ordering.append((group_index,core))
    assert ordering==sorted(ordering),'CORE_ORDER_NOT_NUMERIC'
    assert {core for group,core in ordering if group==0}==set(range(info['shape'][0]//3)), 'MISSING_AIC_RECORDS'
    assert {core for group,core in ordering if group==1}==set(range(2*info['shape'][0]//3)), 'MISSING_AIV_RECORDS'
    temporary.replace(trace)
    return dict(rank=rank, records=records, source=str(source.relative_to(ROOT)),
        bin=binary.name, bin_sha256=info['sha256'], json=trace.name, json_sha256=digest(trace))


def fix_previous_unit_fields(root):
    # 修复旧文件的单个尾部属性，避免再次遇到同一个单位错误。
    changed = 0
    for path in sorted((root/'traces').glob('*.trace.json')):
        with path.open('r+b') as stream:
            stream.seek(0, 2)
            offset=max(0,stream.tell()-65536)
            stream.seek(offset)
            tail=stream.read()
            marker=b',"displayTimeUnit":"us"'
            assert tail.count(marker)<=1
            if marker in tail:
                stream.seek(offset)
                stream.write(tail.replace(marker,b'',1))
                stream.truncate()
                changed += 1
    return changed


def main():
    summary = json.loads((ROOT/'summary.json').read_text(encoding='utf-8'))
    cases = [row for row in summary['results'] if row['kind']=='profiling']
    assert len(cases)==16
    expected={(bs,backend,variant) for bs in (32,64,128,256) for backend in ('mte','urma') for variant in ('sentinel','original')}
    assert {(row['bs'],row['backend'],row['variant']) for row in cases}==expected
    output=OUTPUT
    assert output.is_dir() and not output.is_symlink()
    assert shutil.disk_usage(output).free>256*1024**2, 'INSUFFICIENT_OUTPUT_SPACE'
    result=[]
    for case in cases:
        variant='sentinel' if case['variant']=='sentinel' else 'org'
        folder=output/('bs'+str(case['bs'])+'_'+case['backend']+'_'+variant)
        folder.mkdir(exist_ok=True)
        assert folder.parent==output and not folder.is_symlink()
        names=json.loads((ROOT/'meta'/('phase-names-'+case['variant']+'.json')).read_text(encoding='utf-8'))
        paths=sorted((ROOT/'cases'/case['case']).glob('node[0-3]/rank[0-9][0-9]-phase.bin'))
        assert len(paths)==32
        ranks=set()
        files=[]
        for path in paths:
            rank=int(re.fullmatch(r'rank(\d{2})-phase.bin',path.name).group(1))
            assert 0<=rank<32 and rank not in ranks
            ranks.add(rank)
            info=json.loads(path.with_suffix('.bin.json').read_text(encoding='utf-8'))
            assert info['complete'] and info['dropped']==0 and info['cycles_per_us']==1000
            assert info['shape'][0]==96, 'UNEXPECTED_LANE_LAYOUT'
            files.append(convert_rank(path,info,names,rank,folder/f'rank{rank:02d}.bin',folder/f'rank{rank:02d}.json'))
        assert ranks==set(range(32))
        assert {p.name for p in folder.iterdir()}=={f'rank{rank:02d}.{extension}' for rank in range(32) for extension in ('bin','json')}
        result.append(dict(folder=folder.name,case=case['case'],ranks=32,files=files))
    assert len({row['folder'] for row in result})==16
    assert len(list(output.glob('*/*.bin')))==512 and len(list(output.glob('*/*.json')))==512
    changed=fix_previous_unit_fields(ROOT)
    manifest=dict(cases=result,clock='rank-local',timestamp_unit='us',cycles_per_us=1000,
        synthetic_duration_events=0,displayTimeUnit='omitted',files_verified=512,
        aic_threads=32,aiv_threads=64,group_order=['AIC','AIV'],thread_order='numeric ascending',root=str(output))
    (ROOT/'rank-bin-json-manifest.json').write_text(json.dumps(manifest,indent=2)+'\n',encoding='utf-8')
    shutil.copy2(Path(__file__),ROOT/'convert-rank-bins.py')
    shutil.copy2(Path(native_trace.__file__),ROOT/'native_trace.py')
    shutil.copy2(Path(native_trace.__file__),ROOT/'convert-traces.py')
    edge=next((p for p in (Path('C:/Program Files (x86)/Microsoft/Edge/Application/msedge.exe'),
        Path('C:/Program Files/Microsoft/Edge/Application/msedge.exe')) if p.is_file()),None)
    print(json.dumps(dict(stage='RANK_BIN_JSON_READY',root=str(output),case_folders=sorted(row['folder'] for row in result),
        folders=16,bin_files=512,json_files=512,raw_record_mapping='one-to-one',clock='rank-local',synthetic_duration_events=0,
        aic_threads=32,aiv_threads=64,group_order=['AIC','AIV'],thread_order='numeric ascending',bin_sha256_verified=512,
        previous_unit_fields_fixed=changed,edge_available=edge is not None,
        sample=str(output/'bs32_mte_sentinel/rank00.json'))),flush=True)
    return 0


if __name__=='__main__':
    raise SystemExit(main())

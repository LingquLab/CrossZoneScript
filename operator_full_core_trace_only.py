"""Keep one clock-aligned .trace; remove only known local intermediates after verification."""
import argparse
import json
from pathlib import Path
import re

DIRECTORY=Path(r'D:\ChenBohao\09-Tackle\01-BUX-disp-comb\result-trace\server79\operator-full-bs512-rdma13-assist-detail-coretracks-clock-a2fbcfc-retry10\trial51202')
SOURCE='operator-full-bs512.trace.json'
TARGET='operator-full-bs512-rdma13-cores-only.trace'


def filter_trace(data, provenance=None):
    events=data['traceEvents'];tracks={};removed_tracks=0;removed_cq_intervals=0;kept=[]
    for event in events:
        rank,core=event.get('pid'),event.get('tid')
        assert isinstance(rank,int) and 0<=rank<16
        assert isinstance(core,int)
        if not 0<=core<56:
            assert core>=128 and (event.get('ph')!='M' or event.get('name') in ('thread_name','thread_sort_index'))
            removed_tracks+=1;continue
        if event.get('ph')=='M' and event.get('name')=='thread_name':
            assert 'CQ' not in event['args']['name'];tracks.setdefault(rank,set()).add(core)
        # CQ原始单点仍属于本核；移除合成的传输/CQ时长及CQ轮询slice，避免生成重叠层级。
        name=event.get('name','')
        if event.get('ph')=='X' and (name=='transfer_until_cq' or name.startswith('cq_')):
            removed_cq_intervals+=1;continue
        kept.append(event)
    assert tracks=={r:set(range(56)) for r in range(16)},'core track coverage mismatch'
    models=data['otherData']['clock_models']
    assert len(models)==16 and {m['rank'] for m in models}==set(range(16))
    assert {(m['round'],m['clock_target']) for m in models}=={(60,models[0]['clock_target'])}
    assert all(m.get('bs',512)==512 and m.get('receiver_quiet_us',0)==0 for m in models)
    result=dict(data,traceEvents=kept,otherData=dict(data['otherData']))
    result['otherData']['note']=('Only56 physical core tracks per rank; calibrated rank0 timebase retained. '
        'Standalone CQ tracks and CQ/transfer duration slices removed; CQ raw instant marks and all other core stages retained. '+
        (provenance or 'Source: a2fbcfc164c8517e9a18055ce1c77af4f424df1f, trial51202, BS512, RDMA13%, quiet0. ')+
        'No device rerun; original server evidence retained.')
    return result,{'events_before':len(events),'events_after':len(kept),
                   'removed_standalone_track_events':removed_tracks,'removed_cq_duration_events':removed_cq_intervals}


def finalize(directory, target_name=TARGET, provenance=None):
    assert re.fullmatch(r'operator-full-bs512-[a-z0-9-]+\.trace',target_name)
    assert directory.is_dir() and not directory.is_symlink()
    source=directory/SOURCE;target=directory/target_name;temporary=directory/(target_name+'.partial')
    assert source.is_file() and not source.is_symlink() and not target.exists() and not temporary.exists()
    files=list(directory.iterdir())
    for path in files:
        assert path.is_file() and not path.is_symlink(),'unexpected directory or symlink; no cleanup'
        allowed=(path.name in (SOURCE,'README.txt') or
                 re.fullmatch(r'rank(?:[0-9]|1[0-5])(?:\.jsonl\.trace\.jsonl|\.jsonl\.clock\.json|\.trace\.json)',path.name))
        assert allowed,'unexpected file; no cleanup: '+path.name
    result,counts=filter_trace(json.loads(source.read_text(encoding='utf-8')),provenance)
    with temporary.open('x',encoding='utf-8') as out:
        json.dump(result,out,ensure_ascii=False,separators=(',',':'));out.write('\n')
    saved=json.loads(temporary.read_text(encoding='utf-8'))
    assert len(saved['traceEvents'])==counts['events_after']
    assert saved['otherData']['clock_models']==result['otherData']['clock_models']
    assert all(0<=e['tid']<56 for e in saved['traceEvents'])
    assert not any(e.get('ph')=='X' and (e.get('name')=='transfer_until_cq' or e.get('name','').startswith('cq_')) for e in saved['traceEvents'])
    temporary.replace(target)
    # 新trace落盘且可解析后，才逐个删除本目录内已识别的JSON/JSONL/README中间文件。
    for path in files:path.unlink()
    assert {p.name for p in directory.iterdir()}=={target_name}
    return {'completed':True,'trace':str(target),'bytes':target.stat().st_size,'ranks':16,
            'core_tracks_per_rank':56,'standalone_cq_tracks':0,'cq_duration_slices':0,
            'clock_aligned':True,'raw_json_files_retained':0,'deleted_intermediate_files':len(files),
            'device_run':False,'server_evidence_changed':False,**counts}


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
    args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
    assert Path(args['directory'])==DIRECTORY
    print(json.dumps(finalize(DIRECTORY),separators=(',',':')))


if __name__=='__main__':main()

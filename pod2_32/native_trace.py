"""把 NPU phase 数组转为有校验信息的 BIN，并从 BIN 生成 Chrome Trace JSON。"""
import argparse
import ast
import csv
import hashlib
import json
import math
from pathlib import Path
import statistics
import struct

MAGIC = 0x44474D4D54524333


def npy_payload(path):
    with path.open('rb') as stream:
        assert stream.read(6)==b'\x93NUMPY', 'NOT_NPY'
        version=tuple(stream.read(2))
        assert version in ((1,0),(2,0),(3,0))
        width=2 if version==(1,0) else 4
        size=int.from_bytes(stream.read(width),'little')
        assert 0<size<65536
        header=ast.literal_eval(stream.read(size).decode('utf-8' if version==(3,0) else 'latin1'))
        shape=header['shape']
        assert header['descr']=='<i8' and not header['fortran_order'] and len(shape)==3
        assert 0<shape[0]<=768 and 2<shape[1]<=65538 and shape[2]==8
        data=stream.read()
        assert len(data)==math.prod(shape)*8
    return shape,data


def binary(path, meta):
    shape,data=npy_payload(path)
    output=path.with_suffix('.bin')
    checksum=hashlib.sha256(data).hexdigest()
    if output.exists():
        assert hashlib.sha256(output.read_bytes()).hexdigest()==checksum
    else:
        output.write_bytes(data)
    info=dict(meta, shape=shape, dtype='<i8', byte_offset=0, cycles_per_us=1000,
              sha256=checksum, file=output.name, format='DeepGEMM native phase array, C-order int64')
    output.with_suffix('.bin.json').write_text(json.dumps(info,indent=2)+'\n',encoding='utf-8')
    return output,info


def lanes(path, info):
    data=path.read_bytes()
    assert hashlib.sha256(data).hexdigest()==info['sha256']
    count,rows,words=info['shape']
    assert len(data)==count*rows*words*8
    for lane in range(count):
        offset=lane*rows*64
        records,lost,start,stop,ll,magic=struct.unpack_from('<6q',data,offset)
        assert magic==MAGIC and lost==0 and 0<=records<=rows-2 and stop>=start and ll==1
        events=list(struct.iter_unpack('<8q',data[offset+64:offset+64*(records+1)]))
        assert all(event[1]>=event[0] for event in events)
        yield lane,start,stop,events


def percentile(values, p):
    values=sorted(values)
    location=(len(values)-1)*p
    lower=int(location)
    upper=min(lower+1,len(values)-1)
    return values[lower]+(values[upper]-values[lower])*(location-lower)


def case_info(directory, world_size=32):
    assert world_size in (16,32)
    paths=sorted(directory.glob('node*/rank[0-9][0-9].json'))
    by_rank={}
    for path in paths:
        rows=json.loads(path.read_text(encoding='utf-8'))
        rank=rows[-1]['rank']
        assert path.name==f'rank{rank:02d}.json' and rank not in by_rank
        assert all(row['rank']==rank and row['world_size']==world_size and math.isfinite(row['duration_us']) and row['duration_us']>0 for row in rows)
        assert all(not row['urma'] or row['urma_rows']==row['expected_urma_rows'] for row in rows)
        by_rank[rank]=(path,rows)
    assert set(by_rank)==set(range(world_size)), 'INCOMPLETE_RANK_SET'
    settings={(rows[-1]['tokens'],rows[-1]['sentinel'],rows[-1]['urma']) for _,rows in by_rank.values()}
    assert len(settings)==1
    bs,sentinel,urma=settings.pop()
    assert bs in (32,64,128,256,512,1024)
    return by_rank,dict(case=directory.name,bs=bs,variant='sentinel' if sentinel else 'original',backend='urma' if urma else 'mte',ranks=world_size)


def convert_case(directory, output, names, world_size=32):
    ranks,result=case_info(directory,world_size)
    profiled=any(row['profiled'] for _,rows in ranks.values() for row in rows)
    if not profiled:
        measured={rank:[row for row in rows if row['measured']] for rank,(_,rows) in ranks.items()}
        assert all(len(rows)==40 and sum(row['measured'] for row in rows)==30 and not any(row['profiled'] for row in rows) for _,rows in ranks.values())
        assert {tuple(row['round'] for row in rows) for rows in measured.values()}=={tuple(range(10,40))}
        maxima=[max(measured[rank][index]['duration_us'] for rank in ranks) for index in range(30)]
        return dict(result,kind='performance',samples=30,metric='maximum rank latency in each round',
                    p50_us=statistics.median(maxima),p95_us=percentile(maxima,.95),mean_us=statistics.mean(maxima),
                    stddev_us=statistics.pstdev(maxima),round_max_us=maxima)
    prepared=[]
    for rank,(path,rows) in sorted(ranks.items()):
        last=rows[-1]
        assert last['measured'] and last['profiled'] and last['mismatch']==last['nan']==last['tail_mismatch']==0
        phase=path.with_name(f'rank{rank:02d}-phase.npy')
        metadata=json.loads(phase.with_suffix('.json').read_text(encoding='utf-8'))
        assert metadata['complete'] and metadata['records']>0 and metadata['dropped']==0 and metadata['clock_alignment']==last['alignment']
        bin_path,info=binary(phase,metadata)
        prepared.append((rank,bin_path,info))
    references={info['clock_alignment']['reference_cycle'] for _,_,info in prepared}
    assert len(references)==1,'UNALIGNED_CAPTURE_ROUNDS'
    starts=[start+info['clock_alignment']['offset_cycles'] for _,path,info in prepared for _,start,stop,_ in lanes(path,info) if stop>start]
    origin=min(starts)
    trace=output/(directory.name+'.trace.json')
    events=records=0
    with trace.open('w',encoding='utf-8') as stream:
        stream.write('{"traceEvents":[')
        first=True
        def write(event):
            nonlocal first,events
            if not first:stream.write(',')
            json.dump(event,stream,separators=(',',':'),allow_nan=False)
            first=False;events+=1
        for rank,path,info in prepared:
            offset=info['clock_alignment']['offset_cycles']
            write(dict(ph='M',name='process_name',pid=rank,tid=0,args=dict(name=f'{result["variant"]} {result["backend"]} rank {rank:02d}')))
            rank_records=0
            for lane,start,stop,rows in lanes(path,info):
                core,sub=divmod(lane,3)
                label=f'AIC {core}' if sub==0 else f'AIV {2*core+sub-1}'
                write(dict(ph='M',name='thread_name',pid=rank,tid=lane,args=dict(name=label)))
                if stop>start:
                    write(dict(ph='X',name='Kernel lane',cat='native.kernel',pid=rank,tid=lane,
                               ts=(start+offset-origin)/1000,dur=(stop-start)/1000))
                for begin,end,code,task,d0,d1,flags,_ in rows:
                    assert str(code) in names,'UNKNOWN_PHASE_EVENT'
                    write(dict(ph='X',name=names[str(code)],cat='native.phase',pid=rank,tid=lane,
                               ts=(begin+offset-origin)/1000,dur=(end-begin)/1000,
                               args=dict(task=task,detail0=d0,detail1=d1,flags=flags)))
                rank_records+=len(rows)
            assert rank_records==info['records']
            records+=rank_records
        stream.write('],"metadata":')
        json.dump(dict(result,source='DeepGEMM native phase BIN',clock='rank0-calibrated',origin_cycle=origin,
            cycles_per_us=1000,records=records,dropped=0,output_check='PASS',
            semantics='Software issue and wait intervals; profiling launches are excluded from performance statistics',
            max_clock_error_bound_us=max(info['clock_alignment']['error_bound_cycles'] for _,_,info in prepared)/1000),stream)
        stream.write('}\n')
    return dict(result,kind='profiling',binary_files=world_size,records=records,trace_events=events,dropped=0,
                output_check='PASS',trace_json=str(trace))


def process(root):
    output=root/'traces';output.mkdir(exist_ok=True)
    results=[]
    for directory in sorted((root/'cases').iterdir()):
        if not directory.is_dir():continue
        variant='sentinel' if directory.name.startswith('sentinel-') else 'original'
        names=json.loads((root/'meta'/('phase-names-'+variant+'.json')).read_text(encoding='utf-8'))
        results.append(convert_case(directory,output,names))
    performance=[r for r in results if r['kind']=='performance']
    fields=['variant','backend','bs','ranks','samples','p50_us','p95_us','mean_us','stddev_us','metric']
    with (root/'performance.csv').open('w',newline='',encoding='utf-8-sig') as stream:
        writer=csv.DictWriter(stream,fieldnames=fields,extrasaction='ignore');writer.writeheader();writer.writerows(performance)
    pairs=[]
    keyed={(r['variant'],r['backend'],r['bs']):r for r in performance}
    for bs in (32,64,128,256):
        for backend in ('mte','urma'):
            if ('sentinel',backend,bs) in keyed and ('original',backend,bs) in keyed:
                a,b=keyed['sentinel',backend,bs],keyed['original',backend,bs]
                pairs.append(dict(bs=bs,backend=backend,sentinel_p50_us=a['p50_us'],original_p50_us=b['p50_us'],
                                  speedup=b['p50_us']/a['p50_us'],latency_reduction_percent=100*(1-a['p50_us']/b['p50_us'])))
    with (root/'comparison.csv').open('w',newline='',encoding='utf-8-sig') as stream:
        writer=csv.DictWriter(stream,fieldnames=['bs','backend','sentinel_p50_us','original_p50_us','speedup','latency_reduction_percent'])
        writer.writeheader();writer.writerows(pairs)
    summary=dict(results=results,comparison=pairs,performance_cases=len(performance),profiling_cases=sum(r['kind']=='profiling' for r in results))
    (root/'summary.json').write_text(json.dumps(summary,indent=2)+'\n',encoding='utf-8')
    return summary


if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('root',type=Path)
    args=parser.parse_args();summary=process(args.root)
    print(json.dumps(dict(performance_cases=summary['performance_cases'],profiling_cases=summary['profiling_cases'],comparison_rows=len(summary['comparison']))))

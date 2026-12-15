"""读取 BS256 MTE 原始 BIN，返回时序统计与少量 lane 摘要。"""
import collections
import json
from pathlib import Path
import statistics

import native_trace

ROOT=Path('D:/1-code/261209_mega/sentinel32-compare/reports/matrix01-export05')
OUTPUT=Path('D:/1-code/261209_mega/combine32-bin-json')


def stats(values):
    return dict(min=round(min(values),3),median=round(statistics.median(values),3),max=round(max(values),3))


def main():
    manifest=json.loads((ROOT/'rank-bin-json-manifest.json').read_text(encoding='utf-8'))
    result=[]
    selected=(0,1,2,3,4,5,16,17,32,33,48,49,60,61,62,63)
    for variant,folder in (('sentinel','bs256_mte_sentinel'),('original','bs256_mte_org')):
        case=next(row for row in manifest['cases'] if row['folder']==folder)
        names=json.loads((ROOT/'meta'/('phase-names-'+variant+'.json')).read_text(encoding='utf-8'))
        firsts=collections.defaultdict(list)
        gaps=collections.defaultdict(list)
        sample=[]
        counts=collections.Counter()
        for entry in case['files']:
            rank=entry['rank']
            source=ROOT/entry['source']
            info=json.loads(source.with_suffix('.bin.json').read_text(encoding='utf-8'))
            decoded=list(native_trace.lanes(OUTPUT/folder/entry['bin'],info))
            origin=min(start for _,start,stop,_ in decoded if stop>start)
            for lane,start,stop,rows in decoded:
                core,sub=divmod(lane,3)
                if sub==0:continue
                aiv=2*core+sub-1
                grouped=collections.defaultdict(list)
                for row in rows:
                    grouped[names[str(row[2])]].append(row)
                    counts[names[str(row[2])]]+=1
                reductions=grouped['ReduceTail']
                assert len(reductions)==4 and {row[3] for row in reductions}=={aiv+64*k for k in range(4)}
                first=min(reductions,key=lambda row:row[0])
                firsts[aiv].append((first[0]-origin)/1000)
                pushes=grouped['CombineIssue']
                if pushes:
                    gap=(first[0]-max(row[1] for row in pushes))/1000
                    gaps[aiv].append(gap)
                if rank==0 and aiv in selected:
                    sample.append(dict(aiv=aiv,lane_start_us=round((start-origin)/1000,3),
                        reduce=[dict(token=row[3],begin_us=round((row[0]-origin)/1000,3),duration_us=round((row[1]-row[0])/1000,3)) for row in reductions],
                        last_push_end_us=round((max(row[1] for row in pushes)-origin)/1000,3) if pushes else None,
                        issue_to_reduce_us=round(gap,3) if pushes else None,
                        pushes=len(pushes),push_experts=sorted({row[4] for row in pushes}),
                        comm_drain=[dict(begin_us=round((row[0]-origin)/1000,3),duration_us=round((row[1]-row[0])/1000,3)) for row in grouped['CommDrain']]))
        result.append(dict(variant=variant,ranks=32,events=dict(counts),rank0_aivs=sample,
            across_rank_first_reduce_us={str(aiv):stats(firsts[aiv]) for aiv in selected},
            across_rank_push_to_reduce_us={str(aiv):stats(gaps[aiv]) for aiv in selected if gaps[aiv]}))
    (ROOT/'bs256-mte-trace-analysis.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(dict(stage='BS256_MTE_TRACE_ANALYSIS',variants=result),separators=(',',':')))
    return 0


if __name__=='__main__':
    raise SystemExit(main())

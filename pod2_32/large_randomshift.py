"""补测 BS512/1024，保留 BS256 数据和相同 seed 规则。"""
import csv
import json
from pathlib import Path
import sys

import collect
import randomshift
import rank_bins
import reparse_core_tracks
from route_permutation import balanced_routes,shuffled_routes

BATCHES=(512,1024)
RUN='randomshift1215large'
OUTPUT=randomshift.OUTPUT


def main():
    OUTPUT.mkdir(parents=True,exist_ok=True)
    routing={}
    for bs in BATCHES:
        _,metadata=shuffled_routes(balanced_routes(bs))
        routing[bs]=metadata['routes_sha256']
        path=OUTPUT/f'routing-plan-bs{bs}.json'
        if path.exists():assert json.loads(path.read_text(encoding='utf-8'))==metadata
        else:path.write_text(json.dumps(metadata,indent=2)+'\n',encoding='utf-8')
    status,completed=randomshift.execute(RUN,BATCHES)
    assert all(row['bs'] in BATCHES and row['routes_sha256']==routing[row['bs']] for row in completed)
    summary=None
    if completed:
        raw=None
        for folder in sorted((OUTPUT/'raw').glob('large-export[0-9][0-9]')) if (OUTPUT/'raw').is_dir() else []:
            manifest=folder/'archive-manifest.json'
            if manifest.is_file() and set(json.loads(manifest.read_text(encoding='utf-8'))[0]['cases'])=={row['case'] for row in completed}:raw=folder
        if raw is None:
            for number in range(1,100):
                raw=OUTPUT/'raw'/('large-export'+str(number).zfill(2))
                if not raw.exists():break
            else:raise RuntimeError('LARGE_EXPORT_LIMIT')
            args=OUTPUT/'large-export-args.json'
            args.write_text(json.dumps(dict(export_id=RUN+'-export'+str(number).zfill(2),cases=[row['case'] for row in completed],
                output_dir=str(raw),recipe_subdir=RUN+'/recipe',include_routing=True,convert=False)),encoding='utf-8')
            sys.argv=[str(Path(collect.__file__)),'--args-file',str(args)]
            assert collect.main()==0
        summary=randomshift.convert(raw,completed,suffix='-bs512-1024')
        print(json.dumps(dict(stage='LARGE_RANDOM_RESULTS',root=str(OUTPUT),executions=len(completed),
            performance=[{key:row[key] for key in ('bs','variant','p50_us','p95_us')} for row in summary['performance']],
            comparison=summary['comparison'],profiling_cases=len(summary['profiling']),bin_files=32*len(summary['profiling']),json_files=32*len(summary['profiling']))),flush=True)
    if status==3:
        print(json.dumps(dict(stage='LARGE_RANDOM_WAITING_FOR_IDLE',root=str(OUTPUT),completed_runs=len(completed))),flush=True)
        return 0
    if status:return status
    assert len(completed)==8 and len(summary['performance'])==len(summary['profiling'])==4 and len(summary['comparison'])==2
    rank_bins.ROOT=OUTPUT;rank_bins.OUTPUT=OUTPUT
    reparse_core_tracks.check_edge(expected_cases=6)
    old=json.loads((OUTPUT/'summary.json').read_text(encoding='utf-8'))
    rows=old['performance']+summary['performance']
    assert {(row['bs'],row['variant']) for row in rows}=={(bs,variant) for bs in (256,512,1024) for variant in ('original','sentinel')}
    fields=['bs','variant','backend','p50_us','p95_us','mean_us','stddev_us','ranks','samples','metric']
    with (OUTPUT/'performance-all.csv').open('w',newline='',encoding='utf-8-sig') as stream:
        writer=csv.DictWriter(stream,fieldnames=fields,extrasaction='ignore');writer.writeheader();writer.writerows(sorted(rows,key=lambda row:(row['bs'],row['variant'])))
    lines=['# BS512 / BS1024 MTE 固定 seed 随机置换补测','',
        '32p、LL1、Combine-only；H5120、I2304、E384、TopK6、Shared1、BF16。seed=20261215+rank，org/sentinel 每个 BS 使用相同路由。', '',
        'BS512 每专家 256 行，1 个 256 行 block；BS1024 每专家 512 行，2 个 block。测试预填实际 routed block 总数、shared block 偏移和 shared 就绪计数，并检查工作区 ring 足以容纳全部活动 block。两版内核源码保持不变。', '',
        'BS1024 工作区超过默认 2 GiB 注册范围，两版均使用隔离的 TileXR Host 库，data 容量 2432 MiB，加 4 MiB flag 区；保留 shared QP 和原有工作区范围检查。BS512 使用原有库及 2 GiB 注册。', '',
        '性能预热 10 轮、测量 30 轮，取每轮 32 rank 最大延迟后统计 p50/p95。profiling 独立预热 2 轮、采集 1 轮，检查输出、NaN、Sentinel 恢复和 trace 无丢失。', '',
        '| BS/rank | 版本 | p50 / μs | p95 / μs |','|---:|---|---:|---:|']
    for row in summary['performance']:lines.append('| '+str(row['bs'])+' | '+row['variant']+' | '+format(row['p50_us'],'.3f')+' | '+format(row['p95_us'],'.3f')+' |')
    lines+=['', 'bs512_mte_org/、bs512_mte_sentinel/、bs1024_mte_org/、bs1024_mte_sentinel/ 各含 32 对 BIN/JSON，按 AIC 0–31、AIV 0–63 分组及数值排序。共新增 128 对 BIN/JSON。', '',
        'performance-bs512-1024.csv、comparison-bs512-1024.csv、summary-bs512-1024.json 保存本次补测；performance-all.csv 汇总 BS256/512/1024。raw/large-export*/ 保留原始数据，routing-plan-bs*.json 保存置换表。']
    (OUTPUT/'REPORT-bs512-1024.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print(json.dumps(dict(stage='LARGE_RANDOMSHIFT_COMPLETE',root=str(OUTPUT),performance_cases=4,profiling_cases=4,bin_files=128,json_files=128,
        comparison=summary['comparison'],routes_sha256=routing)),flush=True)
    return 0


if __name__=='__main__':
    raise SystemExit(main())

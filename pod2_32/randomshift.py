"""在绿区部署固定置换测试，收集性能及逐 rank BIN/JSON。"""
import contextlib
import csv
import io
import json
from pathlib import Path,PurePosixPath
import shlex
import shutil
import subprocess as sp
import sys
import tarfile

import collect
import native_trace
import rank_bins
import reparse_core_tracks
from route_permutation import balanced_routes,shuffled_routes

OUTPUT=Path('D:/1-code/261209_mega/profiling/1215_randomshift')
REMOTE=PurePosixPath('/home/cyj/combine32-compare/randomshift1215/recipe')
FILES=('node_random.py','node_case.py','make_bench.py','route_permutation.py','controller.py','random_controller.py')
OPTS=['-o','BatchMode=yes','-o','StrictHostKeyChecking=yes','-o','UpdateHostKeys=no','-o','ForwardAgent=no','-o','ConnectTimeout=8']


def execute(run_name="randomshift1215",batches=(256,)):
    remote=PurePosixPath("/home/cyj/combine32-compare")/run_name/"recipe"
    bundle=OUTPUT/(run_name+"-recipe.tar")
    with tarfile.open(bundle,'w') as tar:
        for name in FILES:tar.add(Path(__file__).with_name(name),arcname=name)
    ssh=shutil.which('ssh.exe') or shutil.which('ssh')
    base=[ssh,'-i','C:/Users/c00838614/.ssh/codex_tilexr_ep_demo_ed25519','-p','8120',*OPTS,'root@7.221.134.132']
    extract="import pathlib,sys,tarfile,shutil; root=pathlib.Path('__REMOTE__'); root.mkdir(parents=True,exist_ok=True)\nwith tarfile.open(fileobj=sys.stdin.buffer,mode='r|') as tar:\n for member in tar:\n  assert member.isfile() and member.name in "+repr(FILES)+"\n  with tar.extractfile(member) as source,(root/member.name).open('wb') as dest:shutil.copyfileobj(source,dest)\n"
    extract=extract.replace('__REMOTE__',str(remote))
    with bundle.open('rb') as stream:
        result=sp.run([*base,'python3 -c '+shlex.quote(extract)],stdin=stream,capture_output=True,timeout=60)
    assert result.returncode==0,'RANDOM_BASTION_RECIPE_FAILED'
    with bundle.open('rb') as stream:
        result=sp.run([*base,'cat > '+str(remote/'bundle.tar')],stdin=stream,capture_output=True,timeout=60)
    assert result.returncode==0,'RANDOM_BUNDLE_TRANSFER_FAILED'
    log=OUTPUT/(run_name+'-relay.log')
    if log.exists():
        for number in range(1,100):
            backup=OUTPUT/f'run-relay.previous{number}.log'
            if not backup.exists():shutil.copy2(log,backup);break
        else:raise RuntimeError('RELAY_BACKUP_LIMIT')
    result=sp.run([*base,'python3 '+str(remote/'random_controller.py')+' --run-name '+run_name+' --batches '+' '.join(map(str,batches))],stdin=sp.DEVNULL,capture_output=True,text=True,timeout=35000)
    log.write_text(result.stdout+'\n'+result.stderr,encoding='utf-8')
    rows=[json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
    for row in rows:
        if row.get('ranks')==32 or row.get('stage') in ('WAITING_FOR_IDLE','RANDOM_SETUP','RANDOM_TESTS_COMPLETE'):
            print(json.dumps(row,separators=(',',':')),flush=True)
    if result.returncode not in (0,3):
        for row in rows:
            if row.get('stage') in ('CASE_FAILED','RANDOM_CONTROLLER_ERROR'):
                print(json.dumps(row,separators=(',',':')),flush=True)
                print('RANDOM_TEST_FAILED',row.get('case'),'; '.join('; '.join(r.get('diagnostics',[])[:2]) for r in row.get('nodes',[]))[:1800],file=sys.stderr)
    completed=[row for row in rows if row.get('ranks')==32]
    assert len({row['case'] for row in completed})==len(completed)
    return result.returncode,completed


def convert(raw,completed,suffix=""):
    performance=[];profiles=[]
    for case in completed:
        folder=raw/'cases'/case['case']
        names=json.loads((raw/'meta'/('phase-names-'+case['variant']+'.json')).read_text(encoding='utf-8'))
        if case['phase']=='perf':
            performance.append(native_trace.convert_case(folder,raw,names))
            continue
        target=OUTPUT/('bs'+str(case['bs'])+'_mte_'+('org' if case['variant']=='original' else 'sentinel'))
        target.mkdir(exist_ok=True)
        ranks,_=native_trace.case_info(folder)
        rank_bins.ROOT=raw
        files=[]
        for rank,(measurement,records) in sorted(ranks.items()):
            last=records[-1]
            assert last['profiled'] and last['mismatch']==last['nan']==last['tail_mismatch']==0
            npy=measurement.with_name(f'rank{rank:02d}-phase.npy')
            metadata=json.loads(npy.with_suffix('.json').read_text(encoding='utf-8'))
            assert metadata['complete'] and metadata['dropped']==0 and metadata['clock_alignment']==last['alignment']
            binary,info=native_trace.binary(npy,metadata)
            assert info['shape'][0]==96
            files.append(rank_bins.convert_rank(binary,info,names,rank,target/f'rank{rank:02d}.bin',target/f'rank{rank:02d}.json'))
        assert len(files)==32
        assert {path.name for path in target.iterdir()}=={f'rank{rank:02d}.{ext}' for rank in range(32) for ext in ('bin','json')}
        profiles.append(dict(case=case['case'],variant=case['variant'],bs=case['bs'],folder=target.name,ranks=32,files=files,output_check='PASS'))
    fields=['variant','backend','bs','ranks','samples','p50_us','p95_us','mean_us','stddev_us','metric']
    with (OUTPUT/('performance'+suffix+'.csv')).open('w',newline='',encoding='utf-8-sig') as stream:
        writer=csv.DictWriter(stream,fieldnames=fields,extrasaction='ignore');writer.writeheader();writer.writerows(performance)
    comparison=[]
    for bs in sorted({row['bs'] for row in performance}):
        rows=[row for row in performance if row['bs']==bs]
        if len(rows)!=2:continue
        org=next(row for row in rows if row['variant']=='original')
        sentinel=next(row for row in rows if row['variant']=='sentinel')
        comparison.append(dict(bs=bs,backend='mte',original_p50_us=org['p50_us'],sentinel_p50_us=sentinel['p50_us'],
            speedup=org['p50_us']/sentinel['p50_us'],latency_reduction_percent=100*(1-sentinel['p50_us']/org['p50_us'])))
    if comparison:
        with (OUTPUT/('comparison'+suffix+'.csv')).open('w',newline='',encoding='utf-8-sig') as stream:
            writer=csv.DictWriter(stream,fieldnames=list(comparison[0]));writer.writeheader();writer.writerows(comparison)
    summary=dict(performance=performance,profiling=profiles,comparison=comparison,raw=str(raw))
    (OUTPUT/('summary'+suffix+'.json')).write_text(json.dumps(summary,indent=2)+'\n',encoding='utf-8')
    return summary


def main():
    OUTPUT.mkdir(parents=True,exist_ok=True)
    _,routing=shuffled_routes(balanced_routes())
    plan=OUTPUT/'routing-plan.json'
    if plan.exists():assert json.loads(plan.read_text(encoding='utf-8'))==routing
    else:plan.write_text(json.dumps(routing,indent=2)+'\n',encoding='utf-8')
    status,completed=execute()
    assert all(row['routes_sha256']==routing['routes_sha256'] for row in completed),'GREEN_WINDOWS_ROUTING_DIFFERS'
    summary=None
    if completed:
        raw=None
        for path in sorted((OUTPUT/'raw').glob('export[0-9][0-9]')) if (OUTPUT/'raw').is_dir() else []:
            manifest=path/'archive-manifest.json'
            if manifest.is_file() and set(json.loads(manifest.read_text(encoding='utf-8'))[0]['cases'])=={row['case'] for row in completed}:raw=path
        if raw is None:
            for number in range(1,100):
                export_id='randomshift1215-export'+str(number).zfill(2)
                raw=OUTPUT/'raw'/('export'+str(number).zfill(2))
                if not raw.exists():break
            else:raise RuntimeError('RAW_EXPORT_LIMIT')
            args=OUTPUT/'export-args.json'
            args.write_text(json.dumps(dict(export_id=export_id,cases=[row['case'] for row in completed],output_dir=str(raw),
                recipe_subdir='randomshift1215/recipe',include_routing=True,convert=False)),encoding='utf-8')
            sys.argv=[str(Path(collect.__file__)),'--args-file',str(args)]
            assert collect.main()==0
        summary=convert(raw,completed)
        print(json.dumps(dict(stage='RANDOM_RESULTS',root=str(OUTPUT),executions=len(completed),
            performance=[{key:row[key] for key in ('variant','p50_us','p95_us')} for row in summary['performance']],
            comparison=summary['comparison'],profiling_cases=len(summary['profiling']),bin_files=len(summary['profiling'])*32,json_files=len(summary['profiling'])*32)),flush=True)
    if status==3:
        print(json.dumps(dict(stage='RANDOM_WAITING_FOR_IDLE',root=str(OUTPUT),completed_runs=len(completed))),flush=True)
        return 0
    if status:return status
    assert len(completed)==4 and len(summary['performance'])==len(summary['profiling'])==2 and len(summary['comparison'])==1
    rank_bins.ROOT=OUTPUT;rank_bins.OUTPUT=OUTPUT
    reparse_core_tracks.check_edge(expected_cases=2)
    p=summary['comparison'][0]
    lines=['# BS256 MTE 固定 seed 随机置换对比','',
        '32p、LL1、Combine-only；H5120、I2304、E384、TopK6、Shared1、BF16。', '',
        '每个 rank 用 Python random.Random(20261215 + rank).shuffle 对 token 路由表整行置换。每个专家仍有 128 行，逐 rank 的路由行集合和跨机数据量保持不变。org 与 sentinel 的路由 SHA256 完全相同，详见 routing-plan.json。', '',
        '预热 10 轮、测量 30 轮，性能轮关闭 phase trace。每轮取 32 rank 最大延迟后计算 p50/p95。profiling 独立预热 2 轮、测量 1 轮，并校验输出、NaN，Sentinel 额外校验哨兵恢复。', '',
        '| 版本 | p50 / μs | p95 / μs |','|---|---:|---:|']
    for row in summary['performance']:lines.append('| '+row['variant']+' | '+format(row['p50_us'],'.3f')+' | '+format(row['p95_us'],'.3f')+' |')
    lines+=['', 'Sentinel p50 延迟变化（降低为正）：'+format(p['latency_reduction_percent'],'.2f')+'%。','',
        'bs256_mte_org/、bs256_mte_sentinel/ 各含 32 对 rankXX.bin 与 rankXX.json。JSON 直接解析原始记录，按 AIC 0–31、AIV 0–63 分组及数值排序；保留 rank-local 时间戳。raw/ 保留原始 NPY、测量记录、置换表和构建来源。','',
        '复用此前相同的两版编译产物；EP32 和 CANN9.2.1 主机侧兼容适配保持一致，各自内核源码不变。']
    (OUTPUT/'REPORT.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    print(json.dumps(dict(stage='RANDOMSHIFT_COMPLETE',root=str(OUTPUT),routes_sha256=routing['routes_sha256'],performance_cases=2,profiling_cases=2,bin_files=64,json_files=64,comparison=summary['comparison'])),flush=True)
    return 0


if __name__=='__main__':
    raise SystemExit(main())

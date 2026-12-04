#!/usr/bin/env python3
# Copyright (c) 2026 TileXR Project.
"""启动本机八个 rank 的单个原始脚本用例，保留结果并有界清理本次子进程。"""
import hashlib
import importlib.util
import json
import os
from pathlib import Path
import shlex
import signal
import subprocess
import sys


def main():
    root, node, host, index = Path(sys.argv[1]), int(sys.argv[2]), sys.argv[3], int(sys.argv[4])
    transport = sys.argv[5] if len(sys.argv)>5 else 'rdma'
    assert transport in ('rdma','mte')
    suffix = '-mte' if transport=='mte' else ''
    report = {'node':node,'case_index':index+1,'passed':False,'clock_transport':transport}
    stage = 'identity'
    try:
        manifest = json.loads((root/'runtime-manifest.json').read_text())
        for name, digest in manifest['files'].items():
            assert hashlib.sha256((root/name).read_bytes()).hexdigest()==digest
        run = root/'source/tools/urma_coalesce_bench/run.py'
        spec = importlib.util.spec_from_file_location('bench_run',run)
        module = importlib.util.module_from_spec(spec)
        sys.modules[spec.name] = module
        spec.loader.exec_module(module)
        from types import SimpleNamespace
        args = SimpleNamespace(scenarios=['clos_fullmesh'],bs=[256,512,1024],directions=['read','write'],
            builders=['simt','single'],packs=[1,2,3,4],batches=[16],qps=[(16,8)],clos_controls=False,sq_depth=0)
        matrix = list(module.cases(args))
        assert len(matrix)==48 and 0<=index<48 and 0<=node<8
        case = matrix[index]
        output = root/('results'+suffix)
        output.mkdir(exist_ok=True)
        stage = 'claim'
        with (output/f'case{index+1:02}-node{node}-attempt.json').open('x') as stream:
            json.dump({'case':module.asdict(case),'node':node},stream)
        argv = ['python3',str(run),'--build',str(root/'bench-build'),'--output',str(output),
            '--nodes','8','--node-index',str(node),'--comm-ip',host,'--port',str((30700 if transport=='mte' else 29700)+4*index),
            '--timeout','300','--scenarios','clos_fullmesh','--qps','16:8','--batches','16',
            '--bs',str(case.bs),'--directions',case.direction,'--builders',case.builder,'--packs',str(case.pack)]
        prefix = ('set -eo pipefail; source /usr/local/Ascend/ascend-toolkit/set_env.sh; '
            'export LD_LIBRARY_PATH='+shlex.quote(str(root/'install/lib'))+
            ':/usr/local/Ascend/driver/lib64/driver:/usr/local/Ascend/driver/lib64/common:${LD_LIBRARY_PATH:-}; '
            'export TILEXR_CLOCK_TRANSPORT='+transport+' TILEXR_ENABLE_RDMA=1 TILEXR_RDMA_MODE=aiv '
            'TILEXR_UDMA_ATTACH_EXISTING_RA=1; exec ')
        stage = 'execute'
        with (output/f'case{index+1:02}-node{node}-launcher.log').open('wb') as log:
            proc = subprocess.Popen(['bash','-c',prefix+shlex.join(argv)],stdout=log,stderr=subprocess.STDOUT,
                                    start_new_session=True)
            try:
                rc = proc.wait(timeout=340)
            finally:
                # 进程组只包含本次 launcher 及其 rank；不查找或终止外部任务。
                try:
                    os.killpg(proc.pid,signal.SIGKILL)
                except ProcessLookupError:
                    pass
                proc.wait()
        report['exit_code'] = rc
        stage = 'validate'
        directory = output/case.name
        node_result = json.loads((directory/f'node{node}.json').read_text())
        assert rc==0 and node_result['passed'] and node_result['exit']==[0]*8
        for rank in range(node*8,(node+1)*8):
            assert f'PASS rank={rank} warmup=10 samples=25' in (directory/f'rank{rank}.log').read_text(errors='replace')
        if node==0:
            result = json.loads((directory/'result.json').read_text())
            assert result['case']==module.asdict(case)
            assert result['world']==64 and result['samples']==25 and result['warmup']==10
            assert result['alignment']=='sleep_at_same_stream' and result['completion']=='every_wqe'
            report['measurement'] = {key:result[key] for key in ('case','payload_bytes','slowest_rank_us',
                'bandwidth_gb_s_per_rank','pack_histogram','full_packet_fraction','doorbells',
                'max_sq_bb_per_qp','max_cqes_per_qp','read_source_window_bytes_min_rank',
                'read_source_touched_bytes_min_rank')}
        report.update(passed=True,pass_ranks=8)
    except Exception as exc:
        report.update(stage=stage,error_type=type(exc).__name__)
    (root/f'case{index+1:02}-node{node}{suffix}-summary.json').write_text(json.dumps(report))
    print(json.dumps(report),flush=True)
    return 0 if report['passed'] else 2


if __name__=='__main__':
    raise SystemExit(main())

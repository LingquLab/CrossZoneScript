"""核对完整导出并生成报告；服务器端只读，不启动 NPU 工作负载。"""
import datetime
import json
import math
from pathlib import Path
import shutil
import subprocess as sp

ROOT = Path('D:/1-code/261209_mega/sentinel32-compare/reports/matrix01-export05')
PINS = dict(sentinel='6d2993886ed248f7c0425550a989406ffdb8d777', original='2e382568da63fe28f45f4397949465a0d20980e1')
TILEXR = '365cb557d05ffa9d94e5d04b41596d08a3df0385'
OPTS = ['-o', 'BatchMode=yes', '-o', 'StrictHostKeyChecking=yes', '-o', 'UpdateHostKeys=no', '-o', 'ForwardAgent=no', '-o', 'ConnectTimeout=8']
NODE = r'''import hashlib,json,os,pathlib
root=pathlib.Path('/home/cyj/combine32-compare')
pins={'sentinel':'6d2993886ed248f7c0425550a989406ffdb8d777','original':'2e382568da63fe28f45f4397949465a0d20980e1'}
verified={}
for variant,pin in pins.items():
 folder=root/variant
 metadata=json.loads((folder/'ep32-build-source.json').read_text())
 assert metadata['original_revision']==pin and metadata['tilexr']=='365cb557d05ffa9d94e5d04b41596d08a3df0385'
 assert metadata['kernel_sha256']
 for name,expected in metadata['kernel_sha256'].items():
  path=folder/name
  assert name.startswith('deep_gemm/include/') and path.resolve().is_relative_to(folder)
  with path.open('rb') as stream:assert hashlib.file_digest(stream,'sha256').hexdigest()==expected
 assert (folder/'deep_gemm/_C.cpython-312-aarch64-linux-gnu.so').stat().st_size>0
 verified[variant]=dict(revision=pin,kernel_sources_verified=len(metadata['kernel_sha256']),host_changes=metadata['local_host_changes'])
assert (root/'install/lib64/libtile-comm.so').stat().st_size>0
mounts=sum('/home/cyj/verified32-sentinel/.image-run.' in line for line in pathlib.Path('/proc/self/mountinfo').read_text().splitlines())
processes=[]
for proc in pathlib.Path('/proc').iterdir():
 if not proc.name.isdigit():continue
 try:target=os.readlink(proc/'root')
 except OSError:continue
 if target.startswith('/home/cyj/verified32-sentinel/.image-run.'):processes.append(int(proc.name))
assert mounts==0 and not processes,'TASK_RUNTIME_STILL_ACTIVE'
print(json.dumps(dict(node=node,temporary_mounts=mounts,task_image_processes=len(processes),variants=verified)))
'''


def server_checks():
    compile(NODE, '<final-read-only-node-check>', 'exec')
    remote = 'import concurrent.futures as cf,json,subprocess as sp\nprogram='+repr(NODE)+'\nopts='+repr(OPTS)+'\n'
    remote += '''def one(node):
 code='node='+str(node)+'\\n'+program
 r=sp.run(['ssh',*opts,'root@7.248.102.'+str(node),'python3 -c "import sys;exec(sys.stdin.read())"'],input=code,capture_output=True,text=True,timeout=60)
 return dict(node=node,exit_code=r.returncode,evidence=json.loads(r.stdout) if r.returncode==0 else {'error':r.stderr[-250:]})
with cf.ThreadPoolExecutor(max_workers=4) as pool:
 for row in pool.map(one,[65,66,67,68]):print(json.dumps(row),flush=True)
'''
    compile(remote, '<final-read-only-bastion-check>', 'exec')
    ssh = shutil.which('ssh.exe') or shutil.which('ssh')
    result = sp.run([ssh, '-i', 'C:/Users/c00838614/.ssh/codex_tilexr_ep_demo_ed25519', '-p', '8120', *OPTS, 'root@7.221.134.132', 'python3 -c "import sys;exec(sys.stdin.read())"'], input=remote, capture_output=True, text=True, timeout=85)
    (ROOT/'final-server-check.log').write_text(result.stdout+'\n'+result.stderr, encoding='utf-8')
    rows = [json.loads(line) for line in result.stdout.splitlines() if line.startswith('{')]
    assert result.returncode == 0 and len(rows) == 4 and all(row['exit_code'] == 0 for row in rows), 'FINAL_SERVER_CHECK_FAILED'
    return rows


def main():
    summary = json.loads((ROOT/'summary.json').read_text(encoding='utf-8'))
    performance = [row for row in summary['results'] if row['kind']=='performance']
    profiles = [row for row in summary['results'] if row['kind']=='profiling']
    expected = {(variant, backend, bs) for variant in PINS for backend in ('mte','urma') for bs in (32,64,128,256)}
    assert len(performance)==len(profiles)==16 and len(summary['comparison'])==8
    for group in (performance, profiles):
        assert {(row['variant'],row['backend'],row['bs']) for row in group}==expected
        assert all(row['ranks']==32 for row in group)
    assert all(row['samples']==30 and all(math.isfinite(row[key]) and row[key]>0 for key in ('p50_us','p95_us')) for row in performance)
    assert all(row['binary_files']==32 and row['dropped']==0 and row['output_check']=='PASS' for row in profiles)
    binaries = list((ROOT/'cases').rglob('*.bin'))
    assert len(binaries)==512 and len(list((ROOT/'cases').rglob('*-phase.npy')))==512
    traces = []
    for row in profiles:
        path=Path(row['trace_json'])
        assert path.is_file() and path.resolve().is_relative_to(ROOT.resolve())
        with path.open('rb') as stream:
            assert stream.read(16).startswith(b'{"traceEvents":[')
            stream.seek(max(0,path.stat().st_size-65536))
            tail=stream.read().decode('utf-8')
        metadata=json.loads(tail.rsplit('"metadata":',1)[1].strip()[:-1])
        assert metadata['records']==row['records'] and metadata['dropped']==0 and metadata['output_check']=='PASS'
        traces.append(path.name)
    assert len(set(traces))==16
    for variant,pin in PINS.items():
        metadata=json.loads((ROOT/'meta'/(variant+'-build-source.json')).read_text(encoding='utf-8'))
        assert metadata['original_revision']==pin and metadata['tilexr']==TILEXR
    checks=server_checks()
    now=datetime.datetime.now(datetime.timezone.utc).isoformat()
    lines=['# Pod2 四机 32p Combine 对比结果','',
        '完成时间：'+now+'。节点：7.248.102.65–68，每机 8 卡。16 组配置均完成独立性能测量和 profiling。','',
        '## 延迟对比','', '| BS / rank | 后端 | Sentinel p50 / μs | 原版 p50 / μs | Sentinel 延迟变化 |',
        '|---:|---|---:|---:|---:|']
    for row in summary['comparison']:
        reduction=row['latency_reduction_percent']
        change=('降低 ' if reduction>=0 else '增加 ')+format(abs(reduction),'.2f')+'%'
        lines.append('| '+str(row['bs'])+' | '+row['backend'].upper()+' | '+format(row['sentinel_p50_us'],'.3f')+' | '+format(row['original_p50_us'],'.3f')+' | '+change+' |')
    lines+=['', '性能口径：每组预热 10 轮、测量 30 轮；每轮先取 32 rank 的最大延迟，再统计 p50/p95。性能测量关闭 phase trace。完整 p50、p95、均值与标准差见 performance.csv。',
        '', 'BS 为每 rank 的 token 数。其余参数固定：hidden=5120、intermediate=2304、experts=384、topk=6、shared=1，采用确定性均衡路由数据。仅执行 Combine，不发起 Dispatch 流量或 GEMM 计算。',
        '', '这些是各配置一次运行中的 30 个采样；较小的延迟差异仍需要独立复跑确认。',
        '', '## Profiling 与正确性','',
        '16 组 profiling 均通过最终轮的输出数值和 NaN 检查；Sentinel 额外通过 packet tail 检查。URMA 各轮实际跨机行数与预期一致。性能轮与 profiling 轮分别执行。',
        '', '共 512 个原始 NPY、512 个 BIN 和 16 个 Trace JSON。每个 JSON 合并同一配置的 32 rank，带 rank0 时钟对齐信息，可加载到 Edge Trace / Chrome Trace。记录的是软件阶段的发起与等待区间。',
        '', 'traces/：Trace JSON；cases/：各 rank 测量、NPY、BIN 和元数据；archives/：原始归档；archive-manifest.json：归档 SHA256；convert-traces.py：转换脚本。',
        '', '## 来源与构建','',
        'Sentinel DeepGEMM：`'+PINS['sentinel']+'`。', '',
        '原版 DeepGEMM：`'+PINS['original']+'`，为 Sentinel 接入前的基线。', '',
        '两版联合使用 TileXR：`'+TILEXR+'`。', '',
        '镜像 deepep-tilexr-pr3:VERIFIED-32P-MTE-CLOS-URMA-20261212；CANN 9.2.1。两版均包含 EP32 TileXR 桥接与时钟 mailbox 的主机侧适配，并对该 CANN 缺失的 batched_syrk 接口返回不支持；各自 Combine 内核源文件的 SHA256 已在四机复核。',
        '', '## 结束状态','',
        '四机本任务镜像进程为 0，可见临时挂载为 0。早前被 SIGTERM 中断的记录保留在服务器各 case 的 node*.interrupted-iteration* 目录。延迟回收目录保留。',
        '', '服务器代码、测试和结果位于 /home/cyj/combine32-compare，运行环境脚本位于 /home/cyj/verified32-sentinel。']
    (ROOT/'REPORT.md').write_text('\n'.join(lines)+'\n',encoding='utf-8')
    (ROOT/'STATUS.md').write_text('# 已全部完成\n\n16/16 组配置，32 次执行，512 个 BIN，16 个 Trace JSON。\n\n详细数据见 [REPORT.md](REPORT.md)、performance.csv 和 comparison.csv。\n',encoding='utf-8')
    print(json.dumps(dict(stage='FINAL_RESULTS_VERIFIED',root=str(ROOT),report=str(ROOT/'REPORT.md'),performance_cases=16,profiling_cases=16,binary_files=len(binaries),trace_json=len(traces),
        performance=[{key:row[key] for key in ('variant','backend','bs','p50_us','p95_us')} for row in performance],comparison=summary['comparison'],
        cleanup=[dict(node=row['node'],temporary_mounts=row['evidence']['temporary_mounts'],task_image_processes=row['evidence']['task_image_processes']) for row in checks])),flush=True)
    return 0


if __name__=='__main__':
    raise SystemExit(main())

"""复用已验证的 61ae32c 构建，执行四档正式性能采样。"""
import concurrent.futures
import hashlib
import json
import re
import subprocess
import tempfile
from pathlib import Path

BASE = Path('/root/ubx-mem-packet-smoke79-4MSIub')
REVISION = '61ae32c56fdafd8d3cb442e4cf7a4da8b1114d1c'
EXPECTED = {'kernel/mem_local.cpp': '9bbc486aef0e5587209cf2637f081416ad2bf833339691d1244d1cc7548ad9f1', 'include/ubx/mem_benchmark.h': 'd8689866b168095623b7cc2578d30cc64e752dd7689b2ac7b9125599ff70a0c9', 'tests/hardware/mem/remote.cpp': 'ab7e2b714877b819a18f9291c5b2412cebc9cc3e23eaf7ca2580e3b0037ff808', 'tests/hardware/mem/plan.cpp': '037b32878835aca530284a3c4e8b0afb0f1c67e0c3b753fe2686d013ff05c4a8', 'tests/hardware/mem/plan.h': 'fd8eb9d8197c161e22ee39f5966bd99bed3ae1333f7b28d536b399bad90ee076', 'tests/hardware/mem/measurement.cpp': '56bfd8fe1d616a554aae8f4eb8c58c1fc57db7bf1633b664a3c28ce4dfe32a88', 'tests/hardware/mem/measurement.h': '32d402ff6473d28c83da5d525cf0ab752821315fa1ac2f92354b95cda0293d32', 'tests/hardware/mem/sender.h': '6e981fc910ea6c8585cb6c46d2f16b314f60aea3381d51a5087435b30a95ac7f', 'tests/hardware/mem/local_runtime.h': 'ca413e9d94a43d23061fc0a2e23b6eb8b2e27f562b4ebe3d298399299a328361', 'tests/hardware/mem/run_clos_ports.py': 'de4af31d3105da3d0b50f92c5c8ed4666d564c6fde9cd47651462619a05efced', 'tests/hardware/mem/run_remote.py': '9bd07ca3b980bb65848a8be9288afd7b44971f5b3c6756cadb646e95b8e5a4aa', 'tests/hardware/mem/run_local.py': '15ac587f99742ebf864c16d8d33b207dbaa19e28e16a011054a141778e8e572a', 'tests/hardware/mem/remote_results.py': '5b28df8358c834fb994eec61b9876c1ee9dde289cdde8f9db6374baf77a18821', 'tests/hardware/mem/run_smoke.py': '80a07fe0181b15f0f7d4a51b5dc59785aaa9fe854b71b7fd32d43e707aedec26', 'docs/plans/ep16-mem-clos-packet-cases.csv': '805c9966ff07a6978b4a308ac9100009ac630d98543de58b72a9b3a7085367f3', 'docs/plans/ep16-mem-local-cases.csv': '3b321453cd63f3b73c1276f1760bb62f2aa5d336d63a1d471d126c00fb621c67', 'docs/plans/ep16-mem-remote-cases.csv': 'cbd5a5fbecd55b98638ed19016fab2255830f6300bf0a53084f43935502bb013', 'docs/plans/ep16-mem-e5-multicard-cases.csv': '6551274dcd51b6384c1931d955e83f648122e48a982cdeb4a6504c38ee7bbf2d'}
BINARY = {'mem_remote':'16ea2a0fe18edb91802f8881fec63bbb3084d048c347ef69e7d4b238221655ba',
          'mem_plan':'8001038b19d919dcd17316a0160cfb4863653e077affcfae9a6b2412e226afde',
          'ubx_mem_local.o':'5dc99ba76918e454da141c19cedfbf09ef1ced11fcfead0f1ba4bb4efda797c7'}
# CSV 在 Windows Git archive 中可能改变行尾。只允许 CRLF/LF 等价，其他源文件继续按原字节核验。
NORMALIZED_CSV = {'docs/plans/ep16-mem-clos-packet-cases.csv': '805c9966ff07a6978b4a308ac9100009ac630d98543de58b72a9b3a7085367f3', 'docs/plans/ep16-mem-local-cases.csv': '3b321453cd63f3b73c1276f1760bb62f2aa5d336d63a1d471d126c00fb621c67', 'docs/plans/ep16-mem-remote-cases.csv': 'cbd5a5fbecd55b98638ed19016fab2255830f6300bf0a53084f43935502bb013', 'docs/plans/ep16-mem-e5-multicard-cases.csv': '6551274dcd51b6384c1931d955e83f648122e48a982cdeb4a6504c38ee7bbf2d'}

def verify_sources():
    raw_csv={}
    changed=[]
    for path,digest in EXPECTED.items():
        data=(source/path).read_bytes()
        raw=hashlib.sha256(data).hexdigest()
        if path in NORMALIZED_CSV:
            raw_csv[path]=raw
        if raw!=digest:
            assert path in NORMALIZED_CSV and hashlib.sha256(data.replace(bytes([13,10]),bytes([10]))).hexdigest()==NORMALIZED_CSV[path], 'source mismatch '+path
            changed.append(path)
    report['csv_comparison']='CRLF normalized to LF only'
    report['csv_eol_differences']=changed
    report['raw_csv_hashes']=raw_csv
    return len(EXPECTED)

def occupancy():
    def probe(card):
        try:
            p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(card)],capture_output=True,text=True,timeout=8)
            if p.returncode:return card,'unknown'
            if re.search(r'Process id\s*:',p.stdout):return card,'busy'
            if re.search(r'NPU ID\s*:\s*'+str(card)+r'(?:\s|$)',p.stdout):return card,'idle'
        except Exception:pass
        return card,'unknown'
    with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
        return dict(pool.map(probe,[0,4,8,12]))

root=Path(tempfile.mkdtemp(prefix='formal-',dir=BASE))
source=BASE/'source/dispatch/dispatch-release'
build=BASE/'build'
report={'passed':False,'host':'90.90.93.79','revision':REVISION,'directory':str(root),
        'npu_workload_launched':False,'results':{}}
phase='hash-check'
try:
    verify_sources()
    for path,digest in BINARY.items():
        assert hashlib.sha256((build/path).read_bytes()).hexdigest()==digest,'binary mismatch '+path
    report['source_hashes_verified']=len(EXPECTED)
    report['binaries']=BINARY
    calibrator=Path('/root/ubx-mem-stage2-c56-d06c3896-wait-20261221/build/ubx_clock_calibrate')
    assert hashlib.sha256(calibrator.read_bytes()).hexdigest()=='5f65968d4fa9f7b11ac727ee7e58b7254283383a8eaad99d27beba18eaa74990'
    ldd=subprocess.run(['ldd',str(calibrator)],capture_output=True,text=True,timeout=20)
    assert ldd.returncode==0
    match=re.search(r'libtilexr-diagnostics[^\s]*\s+=>\s+(\S+)',ldd.stdout)
    assert match,'clock runtime not resolved'
    phase='occupancy'
    report['occupancy']=occupancy()
    if set(report['occupancy'].values())=={'idle'}:
        phase='formal'
        report['npu_workload_launched']=True
        # 仅四档各 10 次预热与 50 次正式，首次失败停止，不自动重试。
        p=subprocess.run(['python3',str(source/'tests/hardware/mem/run_clos_ports.py'),'--packet-sizes',
                          '--build-dir',str(build),'--calibrator',str(calibrator),
                          '--clock-lib',str(Path(match[1]).parent),'--worker-timeout','180',
                          '--output',str(root/'results')],capture_output=True,timeout=1000)
        (root/'run.log').write_bytes(p.stdout+p.stderr)
        report['run_exit']=p.returncode
        path=root/'results/manifest.json'
        if path.exists():
            m=json.loads(path.read_text())
            report['passed']=p.returncode==0 and m.get('passed',False) and len(m.get('results',{}))==4 and all(
                v.get('passed') and v.get('valid')==50 and v.get('warmup')==10 and
                v.get('payload_bytes_per_round')==11796480 for v in m.get('results',{}).values())
            report['backend']=m.get('backend')
            for key,v in m.get('results',{}).items():
                report['results'][key]={
                    'passed':v.get('passed',False),'valid':v.get('valid'),'warmup':v.get('warmup'),
                    'packet_bytes':int(v['case']['packet_bytes']),
                    'packets_per_core':int(v['case']['packets_per_core']),
                    'payload_bytes_per_round':v.get('payload_bytes_per_round'),
                    'metrics':{k:v['metrics'][k] for k in ['duration_ns','payload_gbs','issue_ns','drain_ns','skew_ns','core_ns','per_packet_ns'] if k in v.get('metrics',{})},
                    'outgoing':v.get('layers',{}).get('outgoing',{}),
                    'incoming':v.get('layers',{}).get('incoming',{}),
                    'sender_ports':[x for x in v.get('counter_delta',[]) if x['device']==0],
                    'receiver_mem_rx':[{'device':x['device'],'port':x['port'],'mem_rx':x['delta']['ub_mem_pkt_cnt_rx'],
                                        'ambiguous_fields':x['ambiguous_fields']}
                                       for x in v.get('counter_delta',[]) if x['device']!=0],
                    'idle_mem':[{'device':x['device'],'port':x['port'],'tx':x['delta']['ub_mem_pkt_cnt_tx'],'rx':x['delta']['ub_mem_pkt_cnt_rx']}
                                for x in v.get('idle_delta',[]) if x['delta']['ub_mem_pkt_cnt_tx'] or x['delta']['ub_mem_pkt_cnt_rx']],
                    'error':v.get('error')}
            # 保留中位数对照，不将 CPU 数据或失败档纳入比较。
            valid={k:v for k,v in report['results'].items() if v['passed'] and v.get('valid')==50}
            baseline=valid.get('P4-clos-fanout-L4096')
            if baseline:
                b=baseline['metrics']['duration_ns']['median']
                for key,v in valid.items():
                    v['speedup_vs_4k']=b/v['metrics']['duration_ns']['median']
        if p.returncode:
            report['failure_tail']=[x[:300] for x in p.stderr.decode(errors='replace').splitlines()[-6:]]
        report['occupancy_after']=occupancy()
    verify_sources()
except Exception as exc:
    report['passed']=False
    report['error']=type(exc).__name__+': '+str(exc)
report['phase']=phase
(root/'receipt.json').write_text(json.dumps(report,indent=2))
print(json.dumps(report))

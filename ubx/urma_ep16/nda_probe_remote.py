"""Collect clock-aligned NDA length comparisons with fresh workers and QPs per case.

Only child PIDs created here may be terminated. Raw SQ, CQ and payload bytes stay
on the target; stdout reports checks and bounded numeric examples.
"""
from contextlib import ExitStack
import hashlib
import json
import os
from pathlib import Path
import re
import socket
import subprocess
import sys
import threading
import time
from types import SimpleNamespace


def occupants(device):
    result=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=12)
    assert result.returncode==0 and re.search(rf'NPU ID\s*:\s*{device}\b',result.stdout)
    pids={int(p) for p in re.findall(r'Process id\s*:\s*(\d+)',result.stdout,re.I)}
    assert pids or 'No process in device' in result.stdout
    return pids


def assert_idle(settle_seconds=0):
    from concurrent.futures import ThreadPoolExecutor
    deadline=time.monotonic()+settle_seconds;empty=0
    while empty<2:
        with ThreadPoolExecutor(max_workers=8) as pool:rows=list(pool.map(occupants,range(16)))
        if any(rows):
            empty=0
            assert time.monotonic()<deadline,'probe requires idle devices; no unrelated process was stopped'
            time.sleep(1)
        else:
            empty+=1;time.sleep(.5)


def nic_counters(nics):
    result={}
    for name in sorted(set(nics)):
        nic=Path('/sys/class/infiniband')/name
        values={};unreadable=[]
        for group in ('counters','hw_counters'):
            for field in sorted((nic/'ports/1'/group).glob('*')):
                if not field.is_file():continue
                try:
                    content=field.read_text().strip()
                    if re.fullmatch(r'[0-9]+',content):values[group+'/'+field.name]=int(content)
                except OSError:unreadable.append(group+'/'+field.name)
        result[nic.name]={'values':values,'unreadable':unreadable}
    return result


def port_set():
    for port in range(19000,44000,359):
        held=[]
        try:
            for offset in (0,208):
                probe=socket.socket();held.append(probe);probe.bind(('127.0.0.1',port+offset))
            return port
        except OSError:pass
        finally:
            for probe in held:probe.close()
    raise RuntimeError('no coordination port pair')


def main():
    root=Path(sys.argv[1]);revision=sys.argv[2];attempt=int(sys.argv[3]);config=json.loads(sys.argv[4])
    assert (root/'build-revision').read_text().strip()==revision
    assert (root/'build-status.txt').read_text().strip()=='complete 0'
    build=root/'dispatch-build';binary=build/'ubx_nda_length_probe';elf=build/'ubx_nda_length_probe.o'
    assert binary.is_file() and elf.is_file()
    out=root/f'nda-length-probe-{attempt}';out.mkdir()
    # The retained eight-card HCCL timeout does not establish this 16-card path.
    qualification=Path(config['qualification']);record=json.loads(qualification.read_bytes())
    host=config['host'];assert host in ('root@90.90.93.79','root@90.90.93.188')
    if host.endswith('.79'):
        assert record['identity']['host']=='90.90.93.79' and record['timed_out'] and record['success_rows']==0
        qualification_status='not_covered_retained_8card_timeout'
    else:
        # Coverage is supplied explicitly after reviewing the retained host record.
        assert config['qualification_status']=='not_established_retained_record'
        qualification_status=config['qualification_status']
    assert_idle(settle_seconds=20)
    hardware=root/'source/dispatch/dispatch-release/tests/hardware';sys.path.insert(0,str(hardware))
    from clock_calibration import calibrate_local
    from control_plane import Gate,Handler,Server
    pci_order=['0000:05:00.0','0000:35:00.0','0000:a5:00.0','0000:d5:00.0',
               '0001:05:00.0','0001:35:00.0','0001:a5:00.0','0001:d5:00.0']
    by_pci={}
    for nic in Path('/sys/class/infiniband').iterdir():
        pci=(nic/'device').resolve().name.lower()
        assert pci not in by_pci,'ambiguous NIC PCI mapping'
        by_pci[pci]=nic.name
    nics=[by_pci[pci_order[rank//2]] for rank in range(16)]
    assert all((Path('/sys/class/infiniband')/nic).exists() for nic in set(nics))
    env=os.environ.copy();env.update(TILEXR_RDMA_MODE='aiv',TILEXR_RDMA_DMA_MODE='indep_ub',TILEXR_RDMA_DB_MODE='hard')
    env.update(TILEXR_ENABLE_IPC='1',TILEXR_ENABLE_UDMA='0',TILEXR_UDMA_USE_PEER_MEM='0')
    env.pop('ASCEND_VISIBLE_DEVICES',None);env.pop('ASCEND_RT_VISIBLE_DEVICES',None)
    # Clock calibration uses the retained diagnostics library and RootInfo only.
    os.environ['TILEXR_UDMA_ROOTINFO_PATH']=config['rootinfo']
    os.environ['TILEXR_UDMA_QP_ROUTE_SPEC']=','.join(['port_count:4','port_count:4','local_peer_xor:1','local_peer_xor:2','local_peer_xor:3']*4)
    calibration=SimpleNamespace(output=out,build=build,clock_install=Path(config['clock_install']),devices=list(range(16)),port=port_set())
    calibrate_local(calibration,nics)
    assert_idle(settle_seconds=20)
    cases=config.get('cases',[[0,3776,1],[0,3808,1],[0,4064,1],[0,4096,1],[1,3776,1],[2,3808,1]])
    assert 1<=len(cases)<=8
    reports=[]
    for case_index,case_spec in enumerate(cases):
        assert len(case_spec) in (3,4,5)
        mode,length,count=case_spec[:3]
        capture_before=case_spec[3] if len(case_spec)>=4 else 1
        late_observe=case_spec[4] if len(case_spec)==5 else 0
        assert late_observe in (0,1)
        assert capture_before in (0,1)
        assert (mode,length) in ((0,3776),(0,3808),(0,4064),(0,4096),(1,3776),(2,3808)) and 1<=count<=64
        case=out/f'case{case_index}-mode{mode}-bytes{length}-count{count}-capture{capture_before}';case.mkdir();port=port_set()
        counters_before=nic_counters(nics);(case/'nic-before.json').write_text(json.dumps(counters_before))
        with Server(('127.0.0.1',port),Handler) as server,ExitStack() as files:
            server.gate=Gate(str(port),nodes=16)
            thread=threading.Thread(target=server.serve_forever,daemon=True);thread.start();workers=[]
            try:
                for rank in range(16):
                    directory=case/f'rank{rank}';directory.mkdir();log=files.enter_context((directory/'worker.log').open('wb'))
                    worker_env=env.copy();worker_env['TILEXR_RDMA_DEVICE']=nics[rank]
                    command=[binary,rank,rank,port,elf,mode,length,count,directory,
                             calibration.clock_models/f'local{rank}.model',calibration.clock_kernel,1000000000,capture_before]
                    if len(case_spec)==5:command.append(late_observe)
                    workers.append(subprocess.Popen(list(map(str,command)),stdout=log,stderr=subprocess.STDOUT,env=worker_env))
                deadline=time.monotonic()+85
                while any(w.poll() is None for w in workers):
                    if any(w.poll() not in (None,0,10) for w in workers):raise RuntimeError('probe worker setup or collection failed')
                    if time.monotonic()>deadline:raise TimeoutError('probe worker deadline')
                    time.sleep(.2)
                statuses=[w.returncode for w in workers];assert all(s in (0,10) for s in statuses)
                rows=[json.loads((case/f'rank{rank}/result.json').read_text()) for rank in range(16)]
                assert all(r['clock_aligned'] and len(r['queues'])==24 for r in rows)
                summary=dict(mode=mode,bytes=length,count=count,capture_before=bool(capture_before),passed=all(r['passed'] for r in rows),
                             cq_ok=sum(q['post']==q['wait']==q['state_error']==0 for r in rows for q in r['queues']),queues=384,
                             **{key:sum(r[key] for r in rows) for key in ('wire_bad','data_bad','guard_bad','source_bad')})
                bad=[dict(rank=r['rank'],**q) for r in rows for q in r['queues'] if q['post'] or q['wait'] or q['wire_bad'] or q['data_bad'] or q['guard_bad']]
                timings=[q['wait_us'] for r in rows for q in r['queues'] if 'wait_us' in q]
                if timings:summary['original_wait_us_range']=[min(timings),max(timings)]
                late=[r.get('late_observations',[]) for r in rows]
                assert len({len(samples) for samples in late})==1
                if late[0]:
                    summary['late_observations']=[]
                    for sample in range(len(late[0])):
                        values=[samples[sample] for samples in late]
                        assert len({v['requested_after_ms'] for v in values})==1
                        summary['late_observations'].append(dict(requested_after_ms=values[0]['requested_after_ms'],
                            elapsed_ms_range=[min(v['elapsed_ms'] for v in values),max(v['elapsed_ms'] for v in values)],
                            **{key:sum(v[key] for v in values) for key in ('cq_ready','cq_error','received_full','received_untouched','received_partial')}))
                counters_after=nic_counters(nics);(case/'nic-after.json').write_text(json.dumps(counters_after))
                deltas={}
                for nic,after in counters_after.items():
                    before=counters_before.get(nic,{}).get('values',{})
                    for name,value in after['values'].items():
                        if name in before and value!=before[name]:deltas[nic+'/'+name]=value-before[name]
                (case/'nic-deltas.json').write_text(json.dumps(deltas))
                relevant={name:value for name,value in deltas.items() if re.search(r'err|retry|retrans|drop|discard|nak|timeout|cnp|pause|ecn|seq|rnr',name,re.I)}
                summary['nic_changed_counter_count']=len(deltas)
                summary['nic_relevant_deltas']=dict(list(relevant.items())[:24])
                summary['nic_relevant_delta_count']=len(relevant)
                summary['nic_readable_counter_count']=sum(len(row['values']) for row in counters_before.values())
                summary['examples']=bad[:3];reports.append(summary)
                (case/'summary.json').write_text(json.dumps(summary))
            finally:
                server.gate.abort('probe case ended')
                for worker in workers:
                    if worker.poll() is None:worker.terminate()
                for worker in workers:
                    try:worker.wait(timeout=5)
                    except subprocess.TimeoutExpired:worker.kill();worker.wait(timeout=5)
                server.shutdown();thread.join(timeout=5)
        # Never reuse a failed QP. Its process exited before the next case starts.
        assert_idle(settle_seconds=20)
    result=dict(collection_complete=True,passed=all(r['passed'] for r in reports),revision=revision,host=host,
                clock_aligned=True,qualification_status=qualification_status,cases=reports,evidence=str(out),
                executable_sha256=hashlib.sha256(binary.read_bytes()).hexdigest(),kernel_sha256=hashlib.sha256(elf.read_bytes()).hexdigest())
    (out/'summary.json').write_text(json.dumps(result));print(json.dumps(result,separators=(',',':')))


if __name__=='__main__':main()

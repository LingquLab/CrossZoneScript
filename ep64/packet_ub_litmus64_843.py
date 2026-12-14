"""Distinguish inbox, receive UB and output residues; diagnostic only."""
import argparse
import base64
import concurrent.futures
import hashlib
import json
from pathlib import Path
import subprocess
import sys
import time

sys.dont_write_bytecode = True
import smoke64_843 as driver

KERNEL_SOURCE = r'''
#include <cstdint>
#include <c_api/asc_simd.h>
#include <acl/acl.h>

__aicore__ inline void load_bytes(__ubuf__ uint8_t* dst, __gm__ uint8_t* src, uint32_t bytes) {
    asc_copy_gm2ub_align(dst, src, 1, bytes, 0, 0, false,
                        asc_load_l2_cache_mode::NOTALLOC_KEEP, bytes, bytes);
}
__aicore__ inline void store_bytes(__gm__ uint8_t* dst, __ubuf__ uint8_t* src, uint32_t bytes) {
    asc_copy_ub2gm_align(dst, src, 1, bytes,
                        static_cast<asc_store_l2_cache_mode>(12), bytes, bytes);
}
__aicore__ inline void loads_done() {
    asc_sync_notify(PIPE_MTE2, PIPE_S, EVENT_ID2);
    asc_sync_wait(PIPE_MTE2, PIPE_S, EVENT_ID2);
}
__aicore__ inline void stores_done() {
    asc_sync_notify(PIPE_MTE3, PIPE_S, EVENT_ID3);
    asc_sync_wait(PIPE_MTE3, PIPE_S, EVENT_ID3);
}
__aicore__ inline void flush_out() {
    asc_dcci_entire_out();
    asc_sync_data_barrier(DSB_DDR);
}

__global__ __vector__ void packet_transfer_litmus(
    __gm__ uint8_t* buffer, __gm__ int64_t* offsets,
    __gm__ uint8_t* input_x, __gm__ uint8_t* input_sf,
    uint32_t rank, uint32_t mode, uint64_t output_offset, uint64_t status_offset) {
    asc_init();
    const uint32_t core = static_cast<uint32_t>(block_idx);
    if (core >= 32) return;
    asc_atomic_add(reinterpret_cast<__gm__ uint32_t*>(buffer + status_offset + 256) + core, uint32_t{1});
    const uint32_t header = 32;
    const uint32_t sf_stride = 160;
    const uint32_t commit_offset = header + 16 * (5120 + sf_stride);
    const uint32_t packet_bytes = 84544;
    auto token_ub = reinterpret_cast<__ubuf__ uint8_t*>(uint64_t{0});
    auto sf_ub = reinterpret_cast<__ubuf__ uint8_t*>(uint64_t{81920});
    auto descriptor_ub = reinterpret_cast<__ubuf__ uint64_t*>(uint64_t{86016});
    auto epoch_ub = reinterpret_cast<__ubuf__ uint64_t*>(uint64_t{86144});
    auto receive_x = reinterpret_cast<__ubuf__ uint8_t*>(uint64_t{86272});
    auto receive_sf = reinterpret_cast<__ubuf__ uint8_t*>(uint64_t{91392});
    auto peer_offsets = reinterpret_cast<__ubuf__ int64_t*>(uint64_t{92160});
    load_bytes(reinterpret_cast<__ubuf__ uint8_t*>(peer_offsets),
               reinterpret_cast<__gm__ uint8_t*>(offsets), 64 * sizeof(int64_t));
    loads_done();

    for (uint32_t step = 0; step < 4; ++step) {
        const uint32_t index = core + 32 * step;
        const uint32_t distance = index / 2;
        const uint32_t expert = index % 2;
        const uint32_t destination = (rank + distance) % 64;
        if (destination / 8 != rank / 8) {
            auto remote = reinterpret_cast<__gm__ uint8_t*>(
                reinterpret_cast<uint64_t>(buffer) + peer_offsets[destination]);
            auto packet = remote + uint64_t{rank * 2 + expert} * packet_bytes;
            for (uint32_t i = 0; i < 16; ++i) {
                descriptor_ub[i] = i == 0 ? uint64_t{expert} | (uint64_t{16} << 16) : 0;
                epoch_ub[i] = i == 0 ? 1 : 0;
            }
            asc_sync_data_barrier(DSB_UB);
            store_bytes(packet, reinterpret_cast<__ubuf__ uint8_t*>(descriptor_ub), header);
            for (uint32_t row = 0; row < 16; ++row) {
                load_bytes(token_ub + row * 5120, input_x + (expert * 16 + row) * 5120, 5120);
                load_bytes(sf_ub + row * 256, input_sf + (expert * 16 + row) * sf_stride, sf_stride);
                loads_done();
                store_bytes(packet + header + row * 5120, token_ub + row * 5120, 5120);
                store_bytes(packet + header + 16 * 5120 + row * sf_stride, sf_ub + row * 256, sf_stride);
            }
            asc_sync_pipe(PIPE_MTE3);
            stores_done();
            store_bytes(packet + commit_offset, reinterpret_cast<__ubuf__ uint8_t*>(epoch_ub), 32);
            stores_done();
        }

        const uint32_t receive_expert = core / 16;
        const uint32_t row = core % 16;
        for (uint32_t d = step * 16; d < (step + 1) * 16; ++d) {
            const uint32_t source = (rank + 64 - d) % 64;
            if (source / 8 == rank / 8) continue;
            auto packet = buffer + uint64_t{source * 2 + receive_expert} * packet_bytes;
            auto commit = reinterpret_cast<__gm__ uint64_t*>(packet + commit_offset);
            const uint64_t start = asc_get_system_cycle();
            while (asc_load_dev(commit) != 1) {
                if (asc_get_system_cycle() - start > 1000000000ull) {
                    asc_store_dev(reinterpret_cast<__gm__ uint64_t*>(buffer + status_offset) + core,
                                  (uint64_t{source} << 32) | (uint64_t{step} << 16) | 1ull);
                    flush_out();
                    return;
                }
            }
            asc_sync_data_barrier(DSB_DDR);
            // Distinct UB sentinel; clean scalar UB writes before MTE overwrites them.
            auto x_words = reinterpret_cast<__ubuf__ uint64_t*>(receive_x);
            auto sf_words = reinterpret_cast<__ubuf__ uint64_t*>(receive_sf);
            for (uint32_t i = 0; i < 640; ++i) x_words[i] = 0xe7e7e7e7e7e7e7e7ull;
            for (uint32_t i = 0; i < 20; ++i) sf_words[i] = 0xe7e7e7e7e7e7e7e7ull;
            asc_sync_data_barrier(DSB_UB);
            asc_dcci_entire_ub();
            asc_sync_data_barrier(DSB_UB);
            asc_sync_notify(PIPE_S, PIPE_MTE2, EVENT_ID0);
            asc_sync_wait(PIPE_S, PIPE_MTE2, EVENT_ID0);
            auto x_source = packet + header + row * 5120;
            auto sf_source = packet + header + 16 * 5120 + row * sf_stride;
            const uint32_t x_load = mode == 1 ? 32 : 5120;
            const uint32_t sf_load = mode == 1 ? 32 : 160;
            for (uint32_t offset = 0; offset < 5120; offset += x_load)
                asc_copy_gm2ub_align(receive_x + offset, x_source + offset,
                                    1, x_load, 0, 0, false, asc_load_l2_cache_mode::NOTALLOC_DROP, x_load, x_load);
            for (uint32_t offset = 0; offset < 160; offset += sf_load)
                asc_copy_gm2ub_align(receive_sf + offset, sf_source + offset,
                                    1, sf_load, 0, 0, false, asc_load_l2_cache_mode::NOTALLOC_DROP, sf_load, sf_load);
            asc_sync_notify(PIPE_MTE2, PIPE_MTE3, EVENT_ID1);
            asc_sync_wait(PIPE_MTE2, PIPE_MTE3, EVENT_ID1);
            auto output = buffer + output_offset + uint64_t{(source * 2 + receive_expert) * 16 + row} * 5280;
            const uint32_t x_store = mode == 2 ? 32 : 5120;
            const uint32_t sf_store = mode == 2 ? 32 : 160;
            for (uint32_t offset = 0; offset < 5120; offset += x_store)
                store_bytes(output + offset, receive_x + offset, x_store);
            for (uint32_t offset = 0; offset < 160; offset += sf_store)
                store_bytes(output + 5120 + offset, receive_sf + offset, sf_store);
            stores_done();
        }
    }
}

extern "C" void launch_packet_litmus(
    uint8_t* buffer, int64_t* offsets, uint8_t* input_x, uint8_t* input_sf,
    uint32_t rank, uint32_t mode, uint64_t output_offset, uint64_t status_offset, void* stream) {
    packet_transfer_litmus<<<32, nullptr, reinterpret_cast<aclrtStream>(stream)>>>(
        buffer, offsets, input_x, input_sf, rank, mode, output_offset, status_offset);
}
'''

WORKER_SOURCE = r'''
import ctypes, hashlib, json, os
from pathlib import Path
from datetime import timedelta
import numpy as np
import torch, torch_npu
import torch.distributed as dist

root=Path(os.environ['MEGAMOE_RUN_ROOT'])
fixture=json.loads((root/'fixture.json').read_text())
assert hashlib.sha256(Path(__file__).read_bytes()).hexdigest()==fixture['worker_sha256']
assert hashlib.sha256((root/'libpacket_litmus.so').read_bytes()).hexdigest()==fixture['library_sha256']
rank=int(os.environ['RANK']);local=int(os.environ['LOCAL_RANK'])
torch.npu.set_device(local)
dist.init_process_group('hccl',timeout=timedelta(seconds=180),device_id=torch.device(f'npu:{local}'))
assert dist.get_world_size()==64
t=torch.ones((1,),device=f'npu:{local}');dist.all_reduce(t);torch.npu.synchronize();assert t.item()==64
import deep_gemm as dg
assert hashlib.sha256(Path(dg._C.__file__).read_bytes()).hexdigest()==fixture['extension_sha256']
library=ctypes.CDLL(str(root/'libpacket_litmus.so'))
launch=library.launch_packet_litmus
launch.argtypes=[ctypes.c_void_p]*4+[ctypes.c_uint32]*2+[ctypes.c_uint64]*2+[ctypes.c_void_p]
launch.restype=None
results=[];owners=[];inputs=[]
xcol=np.arange(5120,dtype=np.uint32);sfcol=np.arange(160,dtype=np.uint32)
def expected(source,expert,row):
 return ((source*3+expert*17+row*5+xcol*7)%128).astype(np.uint8), ((source*11+expert*19+row*3+sfcol*5)%128).astype(np.uint8)
for mode,name in enumerate(('original_ub_e7','mte2_32b_ub_e7','mte3_32b_ub_e7')):
 header=32;sf_stride=160
 packet_bytes=84544;commit_offset=header+16*(5120+sf_stride)
 output_offset=packet_bytes*128;status_offset=((output_offset+2048*5280+511)//512)*512
 handle=dg._C.SymmBuffer(rank,64,dist.group.WORLD._get_backend(torch.device('npu')).get_hccl_comm_name(rank),status_offset+512,False)
 owners.append(handle);raw=handle.buffer.view(torch.uint8)
 packets=raw[:output_offset].view(128,packet_bytes)
 packets.fill_(165);packets[:,:header].zero_();packets[:,commit_offset:commit_offset+32].zero_()
 raw[output_offset:status_offset].fill_(211);raw[status_offset:].zero_()
 xa=np.empty((32,5120),dtype=np.uint8);sa=np.zeros((32,sf_stride),dtype=np.uint8)
 for expert in range(2):
  for row in range(16):xa[expert*16+row],sa[expert*16+row,:160]=expected(rank,expert,row)
 x=torch.from_numpy(xa).to(f'npu:{local}');sf=torch.from_numpy(sa).to(f'npu:{local}')
 offsets=torch.tensor([int(p)-int(handle.buffer_ptrs[rank]) for p in handle.buffer_ptrs],dtype=torch.int64,device=f'npu:{local}')
 inputs.append((x,sf,offsets));torch.npu.synchronize();dist.barrier()
 print(json.dumps(dict(rank=rank,stage='case_begin',case=name)),flush=True)
 launch(raw.data_ptr(),offsets.data_ptr(),x.data_ptr(),sf.data_ptr(),rank,mode,output_offset,status_offset,torch.npu.current_stream().npu_stream)
 torch.npu.synchronize();dist.barrier()
 actual_packets=packets.cpu().numpy();consumed=raw[output_offset:output_offset+2048*5280].cpu().numpy().reshape(128,16,5280)
 status=raw[status_offset:status_offset+32*8].view(torch.int64).cpu().tolist()
 participation=raw[status_offset+256:status_offset+384].view(torch.int32).cpu().tolist()
 result=dict(case=name,mode=mode,rank=rank,header_bytes=header,sf_stride_bytes=sf_stride,packet_bytes=packet_bytes,
             expected_epoch=1,timeout_cores=[i for i,v in enumerate(status) if v],timeout_codes=[v for v in status if v],
             block_errors=[dict(block=i,entries=v) for i,v in enumerate(participation) if v!=1],
             packet_mismatch_bytes=0,packet_control_errors=0,consumed_mismatch_bytes=0,consumed_poison_bytes=0,consumed_ub_sentinel_bytes=0,consumed_output_sentinel_bytes=0,consumed_other_bytes=0,bad_rows=0,examples=[])
 for source in range(64):
  if source//8==rank//8:continue
  for expert in range(2):
   index=source*2+expert;p=actual_packets[index]
   descriptor=int.from_bytes(p[:8].tobytes(),'little');epoch=int.from_bytes(p[commit_offset:commit_offset+8].tobytes(),'little')
   result['packet_control_errors']+=int(descriptor!=(expert | 16<<16) or epoch!=1)
   for row in range(16):
    ex,es=expected(source,expert,row)
    result['packet_mismatch_bytes']+=int(np.count_nonzero(p[header+row*5120:header+(row+1)*5120]!=ex))
    result['packet_mismatch_bytes']+=int(np.count_nonzero(p[header+16*5120+row*sf_stride:header+16*5120+row*sf_stride+160]!=es))
    ax=consumed[index,row,:5120];ss=consumed[index,row,5120:]
    xd=np.flatnonzero(ax!=ex);sd=np.flatnonzero(ss!=es)
    if len(xd) or len(sd):
     result['bad_rows']+=1;result['consumed_mismatch_bytes']+=len(xd)+len(sd)
     poison=int(np.count_nonzero(ax[xd]==165))+int(np.count_nonzero(ss[sd]==165));result['consumed_poison_bytes']+=poison
     ub=int(np.count_nonzero(ax[xd]==231))+int(np.count_nonzero(ss[sd]==231));result['consumed_ub_sentinel_bytes']+=ub
     output=int(np.count_nonzero(ax[xd]==211))+int(np.count_nonzero(ss[sd]==211));result['consumed_output_sentinel_bytes']+=output
     result['consumed_other_bytes']+=len(xd)+len(sd)-poison-ub-output
     if len(result['examples'])<4:result['examples'].append(dict(source=source,expert=expert,row=row,x_bad_bytes=len(xd),sf_bad_bytes=len(sd),poison_bytes=poison,ub_sentinel_bytes=ub,output_sentinel_bytes=output,x_first_bad=int(xd[0]) if len(xd) else None,sf_first_bad=int(sd[0]) if len(sd) else None))
 result['status']='FAIL' if any(result[k] for k in ('timeout_cores','block_errors','packet_mismatch_bytes','packet_control_errors','consumed_mismatch_bytes')) else 'PASS'
 results.append(result)
 # Every rank completes each diagnostic case, including observed byte mismatches.
 dist.barrier();print(json.dumps(dict(rank=rank,stage='case_end',case=name,status=result['status'],bad_rows=result['bad_rows'])),flush=True)
directory=root/'results'/f'rank{rank:04d}';directory.mkdir(parents=True,exist_ok=True)
report=dict(rank=rank,cases=results,fixture=fixture,diagnostic_only=True,performance_measurement=False)
(directory/'litmus.json').write_text(json.dumps(report,indent=2))
dist.barrier();dist.destroy_process_group()
if any(r['status']=='FAIL' for r in results):raise SystemExit(1)
'''

BUILD_REMOTE = r'''
import hashlib,json,os,subprocess,sys
from pathlib import Path
p=json.load(sys.stdin);r=Path(REMOTE);sdk=Path('/usr/local/Ascend/cann-9.3.0.P257')
assert not (os.statvfs('/dev/shm').f_flag & os.ST_NOEXEC)
opts=['-O2','--npu-arch=dav-3510','--cce-disable-vf-stack-reserved-ubuf','-mllvm','-cce-aicore-dcpreload-args=false','-std=c++17','-fPIC','-shared',
      '-I'+str(sdk/'include'),'-I'+str(sdk/'compiler/asc/include'),
      '-L'+str(sdk/'lib64'),'-lascendcl','-Wl,-rpath,'+str(sdk/'lib64')]
signature=hashlib.sha256((p['source']+json.dumps(opts)).encode()).hexdigest()
b=r/('build-'+signature[:12]);b.mkdir(parents=True,exist_ok=True);receipt=b/'result.json'
if receipt.exists():
 result=json.loads(receipt.read_text())
 if result['status']=='PASS':assert hashlib.sha256((b/'libpacket_litmus.so').read_bytes()).hexdigest()==result['library_sha256']
else:
 assert not (b/'attempted.json').exists(),'Inspect interrupted offline compiler first'
 (b/'packet_litmus.asc').write_bytes(p['source'].encode())
 command=[str(sdk/'bin/bisheng'),*opts,str(b/'packet_litmus.asc'),'-o',str(b/'libpacket_litmus.so')]
 (b/'attempted.json').write_text(json.dumps(dict(command=command,source_sha256=hashlib.sha256(p['source'].encode()).hexdigest())))
 q=subprocess.run(command,capture_output=True,timeout=180)
 (b/'compile.stdout').write_bytes(q.stdout);(b/'compile.stderr').write_bytes(q.stderr)
 result=dict(status='PASS' if q.returncode==0 else 'FAIL',compile_exit=q.returncode,build_root=str(b),
             source_sha256=hashlib.sha256(p['source'].encode()).hexdigest(),npu_workload_started=False)
 if q.returncode==0:
  lib=b/'libpacket_litmus.so';binary=lib.read_bytes()
  result.update(library=str(lib),library_bytes=len(binary),library_sha256=hashlib.sha256(binary).hexdigest(),elf_machine=int.from_bytes(binary[18:20],'little'))
  symbols=subprocess.run([str(sdk/'tools/ccec_compiler/bin/llvm-objdump'),'-T',str(lib)],capture_output=True,timeout=20)
  (b/'symbols.stdout').write_bytes(symbols.stdout);(b/'symbols.stderr').write_bytes(symbols.stderr)
  result['launch_exported']=symbols.returncode==0 and b'launch_packet_litmus' in symbols.stdout
  if result['elf_machine']!=183 or not result['launch_exported']:
   result['status']='FAIL';result['compiler_error']='Offline shared-library architecture/export verification failed'
 else:result['compiler_error']=q.stderr.decode(errors='replace')[-2200:]
 receipt.write_text(json.dumps(result,indent=2))
print(json.dumps(result))
'''

SETUP_REMOTE = r'''
import base64,hashlib,json,os,shutil,sys
from pathlib import Path
p=json.load(sys.stdin);r=Path(REMOTE);run=Path(RUN)
assert not any((run/n).exists() for n in ('started.json','node-result.json','results')),'Inspect prior workload before setup'
assert not (os.statvfs('/dev/shm').f_flag & os.ST_NOEXEC) and shutil.disk_usage('/dev/shm').free>256*1024**2
old=Path('/home/codex-megamoe-ep64-843-20261214');ready=json.loads((old/'runtime-ready.json').read_text())
assert ready['revision']==REV and ready['extension_sha256']==EXTENSION_SHA
assert hashlib.sha256(Path(ready['extension']).read_bytes()).hexdigest()==EXTENSION_SHA
run.mkdir(parents=True,exist_ok=True);library=base64.b64decode(p['library'])
assert hashlib.sha256(library).hexdigest()==p['fixture']['library_sha256']
files={'worker.py':p['worker'].encode(),'run-node.sh':p['runner'].encode(),'libpacket_litmus.so':library,'fixture.json':json.dumps(p['fixture'],sort_keys=True).encode()}
for name,data in files.items():
 path=run/name
 if path.exists():assert path.read_bytes()==data,'Prepared file mismatch: '+name
 else:path.write_bytes(data)
print(json.dumps(dict(prepared=True,library_sha256=p['fixture']['library_sha256'],source_sha256=p['fixture']['source_sha256'],npu_workload_started=False)))
'''


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--phase',choices=('build','run'),required=True);args=parser.parse_args()
    base=driver.ROOT;control=base/'packet-litmus64-02-control';control.mkdir(exist_ok=True)
    driver.ROOT=control;driver.REMOTE='/dev/shm/codex-megamoe-ep64-ub-provenance-20261214';driver.RUN=driver.REMOTE+'/litmus64-02'
    runner=(driver.RUNNER.replace('export MEGAMOE_RUN_ROOT="$r/smoke64-01"','export MEGAMOE_RUN_ROOT="'+driver.RUN+'"')
            .replace('192.168.0.50','7.248.102.57').replace('data0.505','bond0.700').replace('49830','49850').replace('/smoke.py','/worker.py'))
    source_sha=hashlib.sha256(KERNEL_SOURCE.encode()).hexdigest()
    if args.phase=='build':
        assert not (control/'launched.json').exists(),'Inspect prior workload first'
        build=driver.remote('ep64-57',driver.bind(BUILD_REMOTE),'ep64-57-offline-build',210,payload=json.dumps(dict(source=KERNEL_SOURCE)).encode())
        assert build['status']=='PASS',json.dumps(build)
        q=subprocess.run(driver.command('ep64-57','docker exec deepep_test cat '+build['library']),capture_output=True,timeout=30)
        assert q.returncode==0 and hashlib.sha256(q.stdout).hexdigest()==build['library_sha256']
        fixture=dict(source_sha256=source_sha,worker_sha256=hashlib.sha256(WORKER_SOURCE.encode()).hexdigest(),
                     library_sha256=build['library_sha256'],extension_sha256=driver.EXTENSION_SHA,host_revision=driver.REV,
                     world_size=64,blocks=32,kind='standalone_mte_receive_ub_provenance',inbox_sentinel=165,receive_ub_sentinel=231,output_sentinel=211,kernel_calls_per_rank=3,
                     expected_cross_host_packets_per_rank_per_case=112,poll_timeout_cycles=1000000000,
                     diagnostic_only=True,performance_measurement=False)
        payload=json.dumps(dict(library=base64.b64encode(q.stdout).decode(),worker=WORKER_SOURCE,runner=runner,fixture=fixture)).encode()
        with concurrent.futures.ThreadPoolExecutor(max_workers=4) as pool:
            setup=list(pool.map(lambda alias:dict(alias=alias,**driver.remote(alias,driver.bind(SETUP_REMOTE),alias+'-litmus-setup',90,payload=payload)),driver.HOSTS))
        report=dict(status='PASS',phase='offline_build',build=build,setup=setup,fixture=fixture,npu_workload_started=False)
        (control/'build-result.json').write_text(json.dumps(report,indent=2));print(json.dumps(report));return
    built=json.loads((control/'build-result.json').read_text());assert built['status']=='PASS' and built['fixture']['source_sha256']==source_sha
    assert not any((control/n).exists() for n in ('launched.json','launch-result.json','result.json')),'Inspect previous launch before replay'
    def probe(alias):
        try:return dict(alias=alias,**driver.remote(alias,driver.PROBE,alias+'-occupancy'))
        except (AssertionError,OSError,subprocess.TimeoutExpired) as exc:return dict(alias=alias,all_idle=False,probe_error=type(exc).__name__)
    for attempt in range(11):
        with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:occupancy=list(pool.map(probe,driver.HOSTS))
        (control/'occupancy.json').write_text(json.dumps(occupancy,indent=2))
        if all(row['all_idle'] for row in occupancy):break
        assert attempt<10,'Not all64 cards idle; no workload launched'
        time.sleep(60)
    with (control/'launched.json').open('x') as out:json.dump(dict(fixture=built['fixture'],occupancy=occupancy),out)
    processes=[]
    for node,alias in enumerate(driver.HOSTS):
        log=(control/(alias+'-launcher.log')).open('wb')
        q=subprocess.Popen(driver.command(alias,'docker exec deepep_test bash '+driver.RUN+'/run-node.sh '+str(node)),stdin=subprocess.DEVNULL,stdout=log,stderr=subprocess.STDOUT)
        processes.append((alias,q,log))
    deadline=time.monotonic()+1000
    while any(p.poll() is None for _,p,_ in processes):
        assert time.monotonic()<deadline,'Inspect remote workload state before retry'
        time.sleep(2)
    exits=[dict(alias=a,exit=p.returncode) for a,p,_ in processes]
    for _,_,log in processes:log.close()
    (control/'launch-result.json').write_text(json.dumps(exits,indent=2))
    read=r'''
import json
from pathlib import Path
rows=[];r=Path(RUN)
for rank in range(NODE*8,(NODE+1)*8):
 p=r/'results'/('rank'+str(rank).zfill(4))/'litmus.json'
 rows.append(json.loads(p.read_text()) if p.exists() else dict(rank=rank,error='No completed litmus evidence'))
print(json.dumps(dict(ranks=rows)))
'''
    def collect(node):
        alias=driver.HOSTS[node]
        return driver.remote(alias,'NODE='+str(node)+'\n'+driver.bind(read),alias+'-results',60)['ranks']
    with concurrent.futures.ThreadPoolExecutor(max_workers=8) as pool:ranks=[row for group in pool.map(collect,range(8)) for row in group]
    summaries=[]
    for mode,name in enumerate(('original_ub_e7','mte2_32b_ub_e7','mte3_32b_ub_e7')):
        rows=[row['cases'][mode] for row in ranks if 'cases' in row]
        summaries.append(dict(case=name,completed_ranks=len(rows),bad_ranks=[r['rank'] for r in rows if r['status']=='FAIL'],
                              packet_mismatch_bytes=sum(r['packet_mismatch_bytes'] for r in rows),packet_control_errors=sum(r['packet_control_errors'] for r in rows),
                              consumed_mismatch_bytes=sum(r['consumed_mismatch_bytes'] for r in rows),consumed_poison_bytes=sum(r['consumed_poison_bytes'] for r in rows),consumed_ub_sentinel_bytes=sum(r['consumed_ub_sentinel_bytes'] for r in rows),consumed_output_sentinel_bytes=sum(r['consumed_output_sentinel_bytes'] for r in rows),consumed_other_bytes=sum(r['consumed_other_bytes'] for r in rows),
                              timeout_cores=sum(len(r['timeout_cores']) for r in rows),block_errors=sum(len(r['block_errors']) for r in rows),examples=[dict(rank=r['rank'],**e) for r in rows for e in r['examples']][:4]))
    report=dict(status='PASS' if all(s['completed_ranks']==64 and not s['bad_ranks'] for s in summaries) and all(e['exit']==0 for e in exits) else 'FAIL',
                diagnostic_only=True,performance_measurement=False,fixture=built['fixture'],cases=summaries,launch_exits=exits,npu_workload_started=True)
    (control/'rank-results.json').write_text(json.dumps(ranks,indent=2));(control/'result.json').write_text(json.dumps(report,indent=2))
    print(json.dumps(report))
    assert report['status']=='PASS','Read saved UB provenance evidence; do not replay'


if __name__=='__main__':main()

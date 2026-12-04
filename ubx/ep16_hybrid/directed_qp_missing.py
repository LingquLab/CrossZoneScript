"""Capture per-AIV progress during a short clock-aligned BS128 diagnostic."""
import argparse
import json
from pathlib import Path
import re

from run import DEPS, HERE, TOOLKIT, ssh

cli = argparse.ArgumentParser()
cli.add_argument('--args-file', type=Path, required=True)
args = json.loads(cli.parse_args().args_file.read_text(encoding='utf-8'))
revision = args['revision']
assert re.fullmatch('[a-f0-9]{40}', revision)
ROOT = '/root/ubx-ep16-hybrid-' + revision[:12]
LOG = 'ep16-directed-qp-missing-green.log'
helpers = (HERE/'run_remote.py').read_text().split('\nroot = Path(sys.argv[1])',1)[0]
probe = r"""
root=Path(sys.argv[1])
deps=Path(sys.argv[2])
probe=root/'directed-qp-missing-bs128-1'
probe.mkdir()
source=root/'source/dispatch/dispatch-release'
release=probe/'source'
import shutil
shutil.copytree(source,release)

def modify(relative, edits):
    file=release/relative
    contents=file.read_text()
    for before,after in edits:
        assert contents.count(before)==1,before
        contents=contents.replace(before,after)
    file.write_text(contents)

modify('kernel/dispatch.cpp',[
 ('    bool relayWatchDetail = true;', '''    bool relayWatchDetail = true;
    uint64_t progressAddress=0U;
    AscendC::LocalTensor<uint8_t> progress;'''),
 ('        events.SetValue(index, packed); events.SetValue(index + 1U, timestamp);', '''        events.SetValue(index, packed); events.SetValue(index + 1U, timestamp);
        if(progressAddress && (event==1U || event==2U || event==12U || event==13U ||
           event==32U || event==33U || event==34U || event==35U ||
           event==38U || event==39U || event==60U || event==61U || event==64U || event==65U ||
           event==109U || event==110U || event==111U || event==1000U || event==1001U ||
           event==1004U || event==1005U || event==1114U || event==1115U ||
           event==1140U || event==1142U || event==1230U || event==1233U ||
           (event>=1540U && event<=1547U) || event==1556U || event==1557U || event==1901U)) {
            const auto words=progress.ReinterpretCast<uint64_t>();
            words.SetValue(0U,event);words.SetValue(1U,uint64_t(token)|(uint64_t(route)<<32U));
            words.SetValue(2U,timestamp);words.SetValue(3U,0x45503136U);
            WriteGm(progressAddress,progress,32U);
        }'''),
 ('    bool relayWatchDetail = true;\n    uint64_t progressAddress=0U;\n    AscendC::LocalTensor<uint8_t> progress;',
  '    bool relayWatchDetail = true;\n    uint64_t progressAddress=0U;\n    AscendC::LocalTensor<uint8_t> progress{};'),
 ('    trace.relayWatchDetail=parameters.Load<uint64_t>(offsetof(ubx::DispatchProfileArgs,relayWatchDetail))!=0U;',
  '''    trace.relayWatchDetail=parameters.Load<uint64_t>(offsetof(ubx::DispatchProfileArgs,relayWatchDetail))!=0U;
    trace.progressAddress=parameters.Load<uint64_t>(offsetof(ubx::DispatchProfileArgs,profiles))+
        uint64_t(AscendC::GetBlockIdx())*sizeof(ubx::SenderProfileRecord);
    trace.capacity-=2U;'''),
 ('    DeviceSenderProfile trace{&record,eventStorage.ReinterpretCast<uint64_t>(),false,capacity};',
  '''    DeviceSenderProfile trace{&record,eventStorage.ReinterpretCast<uint64_t>(),false,capacity};
    trace.progress=eventStorage[eventBytes-32U];''')
])
modify('include/ubx/receiver_engine.h',[
 ('    uint32_t remaining=tasks,issued=0U,groupsIssued=0U;',
  """    uint32_t remaining=tasks,issued=0U,groupsIssued=0U;
    uint32_t checkpoint=UINT32_MAX;"""),
 ('        uint32_t waiting=0U;', '        uint32_t waiting=0U, firstMissing=0U, firstFlags=0U;'),
 ('                else { next.SetValue(waiting++,task); }',
  """                else {
                    if(!waiting) {
                        firstMissing=directory.GetValue(task*kReceiverRecordWords);
                        firstFlags=uint32_t((flags>>(8U*i))&0xffU);
                    }
                    next.SetValue(waiting++,task);
                }"""),
 ('        remaining=waiting;',
  """        if(waiting && waiting!=checkpoint) {
            trace.Mark(1901U,firstMissing,firstFlags);
            checkpoint=waiting;
        }
        remaining=waiting;""')
])
modify('tests/hardware/dispatch_hardware_ep16.cpp',[
 ('            Fill(data.metadata,layout.outputSegmentsBytes,0);',
  '''            Fill(data.metadata,layout.outputSegmentsBytes,0);
            if(full) Fill(data.profiles,ubx::kDispatchCores*sizeof(ubx::SenderProfileRecord),0);'''),
 ('        gate("initialized");', '''        const auto snapshotOnFailure=[&](const Round& round,uint32_t index,int result) {
            if(!result) return;
            aclrtStream snapshot=nullptr;
            void* host=nullptr;
            const size_t size=ubx::kDispatchCores*sizeof(ubx::SenderProfileRecord);
            int snapshotStatus=aclrtCreateStream(&snapshot);
            if(!snapshotStatus) snapshotStatus=aclrtMallocHost(&host,size);
            if(!snapshotStatus) snapshotStatus=aclrtMemcpyAsync(host,size,Pointer(round.profiles),
                size,ACL_MEMCPY_DEVICE_TO_HOST,snapshot);
            if(!snapshotStatus) snapshotStatus=aclrtSynchronizeStreamWithTimeout(snapshot,3000);
            std::cerr<<"SNAPSHOT "<<index<<' '<<snapshotStatus<<std::endl;
            if(!snapshotStatus) {
                const auto* data=static_cast<const uint64_t*>(host);
                const size_t stride=sizeof(ubx::SenderProfileRecord)/sizeof(uint64_t);
                std::cerr<<"EP16FLOW";
                for(uint32_t core=0;core<ubx::kDispatchCores;++core) {
                    const auto* row=data+core*stride;
                    std::cerr<<' '<<core<<','<<(row[3]==0x45503136U?row[0]:0U)<<','<<row[1];
                }
                std::cerr<<std::endl;
            }
        };
        gate("initialized");'''),
 ('                    Check(aclrtSynchronizeStreamWithTimeout(stream,120000),"clock warmup completion");',
  '''                    const int wait=aclrtSynchronizeStreamWithTimeout(stream,15000);
                    snapshotOnFailure(batch[index-1U],index-1U,wait);
                    Check(wait,"clock warmup completion");'''),
 ('        Check(aclrtSynchronizeStreamWithTimeout(stream,120000),"dispatch completion");',
  '''        const int wait=aclrtSynchronizeStreamWithTimeout(stream,15000);
        snapshotOnFailure(batch.back(),rounds-1U,wait);
        Check(wait,"dispatch completion");''')
])
build=probe/'build'
commands=[['cmake','-S',str(release),'-B',str(build),'-DCMAKE_BUILD_TYPE=Release',
           '-DBUILD_TESTING=OFF','-DUBX_EP_SIZE=16','-DUBX_BUILD_HARDWARE_TESTS=ON',
           '-DUBX_EP16_TILEXR_SOURCE='+str(root/'source'),
           '-DUBX_BUILD_CLOCK_CALIBRATOR=ON','-DTILEXR_INSTALL='+str(deps/'runtime-install'),
           '-DUBX_CLOCK_TILEXR_SOURCE='+str(deps/'clock-source'),'-DUBX_CLOCK_TILEXR_INSTALL='+str(deps/'clock-install')],
          ['cmake','--build',str(build),'-j','8']]
log=probe/'build.log'
with log.open('wb') as stream:
    for argv in commands:
        done=subprocess.run(argv,stdout=stream,stderr=subprocess.STDOUT,timeout=380)
        if done.returncode:
            hits=[x.replace(str(root),'<run>')[:170] for x in log.read_text(errors='replace').splitlines() if 'error:' in x]
            print(json.dumps(dict(build=done.returncode,errors=hits[:5])))
            raise SystemExit(0)
cleanup=dict(term_sent=0,kill_sent=0)
for _ in range(6):
    active=occupants()
    if not active:break
    for key,num in clear_occupants(active, follow_original_pids=True).items():cleanup[key]+=num
if occupants():
    print(json.dumps(dict(busy=True,cleanup=cleanup)))
    raise SystemExit(0)
port=51500
with socket.socket() as probePort:probePort.bind(('127.0.0.1',port))
output=probe/'bs128'
env=dict(os.environ)
env['LD_LIBRARY_PATH']=':'.join((str(deps/'runtime-install/lib'),str(deps/'runtime-install/lib64'),str(build),
                                 env.get('LD_LIBRARY_PATH','')))
argv=[sys.executable,str(release/'tests/hardware/run_dispatch_ep16.py'),
      '--build',str(build),'--case-dir',str(root/'fixtures/ep16'),'--output',str(output),
      '--port',str(port),'--bs','128','--profile-mode','full','--warmup','1','--measured','1',
      '--rdma-two-hop-percent','25','--clock-install',str(deps/'clock-install'),
      '--nics',*(f'hrn5_{device//2}' for device in range(16))]
res=subprocess.run(argv,env=env,capture_output=True,text=True,timeout=265)
(probe/'controller.log').write_text(res.stdout+res.stderr)
evidence={}
from collections import Counter
import struct
fixture=(root/'fixtures/ep16/bs128/expert_ids.bin').read_bytes()
experts=struct.unpack('<'+'I'*(len(fixture)//4),fixture)
missing=[]
missing_paths=Counter()
def rdma_selected(source,token):
    p=0
    for worker in range(24):
        n=5+int(worker<8)
        if p<=token<p+n:
            count=0
            for t in range(p,token+1):
                values=experts[(source*128+t)*8:(source*128+t+1)*8]
                eligible=any(e<384 and (e//24)//4!=source//4 and ((e//24)^source)&2 for e in values)
                before=count
                count+=eligible
            return count//4!=before//4
        p+=n
    raise ValueError(token)

for path in sorted(output.glob('rank*/worker.log')):
    lines=path.read_text(errors='replace').splitlines()
    checkpoints=[x for x in lines if x.startswith('EP16FLOW ')]
    if checkpoints:
        rows=[list(map(int,part.split(','))) for part in checkpoints[-1].split()[1:]]
        roles=dict(send=Counter(event for core,event,_ in rows if core<24),
                   recv=Counter(event for core,event,_ in rows if core>=24))
        evidence[path.parent.name]=roles
        dest=int(path.parent.name[4:])
        for core,event,info in rows:
            if core<24 or event!=1901:
                continue
            slot,flags=info&0xffffffff,info>>32
            dexp,remainder=divmod(slot,16*128)
            source,token=divmod(remainder,128)
            route=experts[(source*128+token)*8:(source*128+token+1)*8]
            expected=dest*24+dexp in route and source==(core-24)%16
            two_hop=source//4!=dest//4 and (source^dest)&2
            transport='rdma' if two_hop and rdma_selected(source,token) else ('mem-relay' if two_hop else 'mem-direct')
            missing_paths[f'{transport}/{flags:02x}/route={expected}']+=1
            if len(missing)<20:
                missing.append(dict(dst=dest,core=core,source=source,token=token,expert=dexp,
                                    flags=flags,path=transport,expected=expected))
    else:
        hits=[x for x in lines if x.startswith('SNAPSHOT ') or '507046' in x or re.search(r'failed|Error',x)]
        if hits:evidence[path.parent.name]=[line[:100] for line in hits[-2:]]
summary=dict(exit=res.returncode,cleanup=cleanup,clock=len(list(output.glob('clock-calibration/local*.model'))),
             controller=res.stderr.splitlines()[-1:],
             roles={key:evidence[key] for key in sorted(evidence)[:5]},reported_ranks=len(evidence),summary=(output/'summary.json').is_file(),
             missing_paths=missing_paths,missing=missing)
print(json.dumps(summary,separators=(',',':')))
"""
shell='source "$1" >/dev/null 2>&1 && exec python3 - "$2" "$3"'
result=ssh(['bash','-c',shell,'bash',TOOLKIT,ROOT,DEPS],LOG,timeout=950,data=(helpers+'\n'+probe).encode())
if result.returncode:
    print(json.dumps(dict(ssh_exit=result.returncode),separators=(',',':')))
else:
    print(json.dumps(json.loads(result.stdout),separators=(',',':')))

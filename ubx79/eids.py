import pathlib
import shlex
import subprocess
import sys

REMOTE = '/root/ubx79-74a12b6-KT2oHFa3'
CPP = r'''
#include <acl/acl.h>
#include "udma/tilexr_hccp_loader.h"
#include "udma/tilexr_udma_root_info.h"
#include <cstring>
#include <iostream>
#include <vector>
int main(int argc, char** argv) {
    if (argc != 3) return 2;
    using namespace TileXR;
    unsigned device=std::stoul(argv[1]);
    UDMARootInfo root; std::string error;
    if (!LoadUDMARootInfoFromPath(argv[2], root, &error)) {
        std::cerr << "RootInfo parse failed: " << error; return 3;
    }
    uint32_t local=0;
    if (!ResolveUDMALocalId(root,device,local)) return 4;
    if (aclInit(nullptr)!=0 || aclrtSetDevice(device)!=0) return 5;
    TileXRHccpLoader loader;
    if (loader.Load()!=0) return 6;
    pid_t subpid=0;
    char parameters[]="--hdcType=18";
    ProcExtParam ext{}; ext.paramInfo=parameters; ext.paramLen=sizeof(parameters);
    ProcOpenArgs open{}; open.procType=TSD_SUB_PROC_HCCP;
    open.extParamList=&ext; open.extParamCnt=1; open.subPid=&subpid;
    int code=loader.TsdProcessOpen(device,&open);
    std::cout << "{\"device\":" << device << ",\"tsd_open\":" << code;
    bool opened=code==0, initialized=false;
    RaInitConfig init{}; init.phyId=device+root.deviceIdOffset;
    init.nicPosition=NETWORK_OFFLINE; init.hdcType=HDC_SERVICE_TYPE_RDMA_V2; init.enableHdcAsync=true;
    if (!code) {code=loader.RaInit(&init); initialized=code==0;}
    std::cout << ",\"ra_init\":" << code;
    unsigned count=0; RaInfo info{}; info.mode=NETWORK_OFFLINE; info.phyId=init.phyId;
    if (!code) code=loader.RaGetDevEidInfoNum(info,&count);
    std::vector<DevEidInfo> entries(count);
    if (!code && count) code=loader.RaGetDevEidInfoList(info,entries.data(),&count);
    std::cout << ",\"discovery_exit\":" << code << ",\"hardware_eid_count\":" << count;
    std::cout << ",\"root_eid_matches\":[";
    bool first=true;
    for (auto& item:root.eidByLocalId.at(local)) {
        if (!first) std::cout << ','; first=false;
        int found=-1;
        for(unsigned i=0;i<count;++i) if(!std::memcmp(item.second.raw,entries[i].eid.raw,16)) found=entries[i].eidIndex;
        std::cout << "{\"root_index\":" << item.first << ",\"port_count\":"
                  << root.portCountByEidByLocalId.at(local).at(item.first)
                  << ",\"hardware_index\":" << found << '}';
    }
    std::cout << ']';
    int deinit=initialized?loader.RaDeinit(&init):0;
    unsigned close=opened?loader.TsdProcessClose(device,subpid):0;
    loader.Unload();
    int reset=aclrtResetDevice(device),finalize=aclFinalize();
    std::cout << ",\"cleanup\":[" << deinit << ',' << close << ',' << reset << ',' << finalize << "]}" << std::endl;
    return code || deinit || close || reset || finalize ? 7 : 0;
}
'''
REMOTE_SCRIPT = r'''
import pathlib,json,subprocess,os
r=pathlib.Path('/root/ubx79-74a12b6-KT2oHFa3')
p=subprocess.run(['bash','-c','source /usr/local/Ascend/ascend-toolkit/set_env.sh >/dev/null && env -0'],capture_output=True,timeout=20)
assert p.returncode==0
env=dict(v.split('=',1) for v in p.stdout.decode().split(chr(0)) if '=' in v)
env['LD_LIBRARY_PATH']=':'.join([str(r/'urma-install/lib'),'/root/selfgz182118911890/run_package/hcomm/x86_64-linux/lib64',env.get('LD_LIBRARY_PATH','')])
cann=pathlib.Path(env['ASCEND_HOME_PATH'])
command=['g++','-std=c++14','-O0','-I'+str(cann/'include'),'-I'+str(r/'TileXR-urma/src/comm'),'-I'+str(r/'TileXR-urma/include'),str(r/'eid-probe.cpp'),'-L'+str(r/'urma-install/lib'),'-L'+str(cann/'lib64'),'-ltile-comm','-lascendcl','-ldl','-pthread','-o',str(r/'eid-probe')]
p=subprocess.run(command,env=env,capture_output=True,text=True,timeout=90)
assert p.returncode==0,'EID probe compile failed: '+p.stderr[-1800:]
latest=json.loads((r/'test-latest.json').read_text())
rootinfo=str(pathlib.Path(latest['output'])/'rootinfo.json')
all_results=[]
for device in [0,4,8,12]:
 p=subprocess.run([str(r/'eid-probe'),str(device),rootinfo],env=env,capture_output=True,text=True,timeout=40)
 print(json.dumps({'device':device,'probe_exit':p.returncode,'evidence':p.stdout[-2600:],'error':p.stderr[-400:]}),flush=True)
 all_results.append({'device':device,'exit':p.returncode,'output':p.stdout})
(r/'eid-probe-results.json').write_text(json.dumps(all_results,indent=2))
assert all(v['exit']==0 for v in all_results),'One or more EID inspection/cleanup calls failed'
'''


def main():
    stage = pathlib.Path(r'C:\Users\c00987234\AppData\Local\Temp\ubx79-74a12b6-nco1vi48')
    (stage / 'eid-probe.cpp').write_bytes(CPP.encode())
    (stage / 'eid-probe.py').write_bytes(REMOTE_SCRIPT.encode())
    upload = subprocess.run(['scp', '-q', '-o', 'BatchMode=yes', 'eid-probe.cpp', 'eid-probe.py',
                             'root@90.90.93.79:' + REMOTE + '/'], cwd=stage,
                            capture_output=True, text=True, timeout=30)
    assert upload.returncode == 0, upload.stderr[-1000:]
    result = subprocess.run(['ssh', '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=10',
                             'root@90.90.93.79', 'python3 -u ' + shlex.quote(REMOTE + '/eid-probe.py')],
                            capture_output=True, text=True, timeout=280)
    print(result.stdout[-16000:])
    if result.returncode:
        sys.stderr.write(result.stderr[-2200:])
    raise SystemExit(result.returncode)


if __name__ == '__main__':
    main()

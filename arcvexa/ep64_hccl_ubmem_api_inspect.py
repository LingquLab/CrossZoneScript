"""只读核对选定SDK的HCCL公开UB_MEM资源接口及描述符头文件。"""
import ep64_ubmem_contract_inspect as inspector


inspector.REMOTE = r'''
import hashlib,json,re,subprocess
from pathlib import Path
root=Path('/home/Ascend/cann-9.2.0')
required={'HcclGetRootInfo','HcclCommInitRootInfo','HcclCommDestroy','HcclCommMemReg',
          'HcclChannelAcquire','HcclChannelDestroy','HcclChannelGetRemoteMems','HcommChannelGetStatus'}
libraries=[]
all_names=set()
for name in ('libhccl.so','libhcomm.so'):
    lib=root/'lib64'/name
    if not lib.is_file():
        libraries.append(dict(name=name,exists=False));continue
    p=subprocess.run(['nm','-D','--defined-only',str(lib)],stdout=subprocess.PIPE,stderr=subprocess.PIPE,timeout=30)
    assert p.returncode==0
    names={line.rsplit(None,1)[-1].split('@')[0] for line in p.stdout.decode().splitlines() if line.strip()}
    all_names.update(names)
    with lib.open('rb') as f: digest=hashlib.file_digest(f,'sha256').hexdigest()
    libraries.append(dict(name=name,realpath=str(lib.resolve()),sha256=digest,required_exports=sorted(required&names)))
headers=[]
for name in ('hccl_comm.h','hccl_res.h','hccl_channel.h'):
    path=root/'include/hccl'/name
    item=dict(name=name,exists=path.is_file())
    if path.is_file():
        text=path.read_text(errors='replace')
        item['declared_apis']=sorted(s for s in required if re.search(r'\b'+s+r'\s*\(',text))
        if name=='hccl_channel.h':
            item['descriptor_fields']={s:bool(re.search(r'\b'+s+r'\b',text)) for s in ('HcclChannelDesc','HcclChannelDescInit','remoteRank','channelProtocol','memHandles','memHandleNum')}
    headers.append(item)
print(json.dumps(dict(inspection_complete=True,read_only=True,sdk_root=str(root),libraries=libraries,
    missing_symbols=sorted(required-all_names),headers=headers,device_workload_started=False)))
'''


if __name__ == '__main__':
    inspector.main(prefix='ep64-hccl-ubmem-api-inspect', remote_timeout=100)

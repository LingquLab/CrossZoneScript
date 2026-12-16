# Copyright (c) 2026 TileXR Project.
# 用候选固定解析实现读取四机原始系统配置，严格验证九个EID和端口索引。
from remote_preflight import ns,root
from pathlib import Path
import json,shlex,base64,hashlib,concurrent.futures
base='/cache/grouped-validation-d6ed91a6';src=base+'/candidate-fixed/source';evidence=root/'real-rootinfo-check';evidence.mkdir(exist_ok=True)
def call(i,cmd,data=None,label='query'):
 p=ns['cloud'](i,'set -e; '+cmd,input=data,capture_output=True,timeout=90)
 (evidence/(label+'-node'+str(i)+'.out')).write_bytes(p.stdout);(evidence/(label+'-node'+str(i)+'.err')).write_bytes(p.stderr)
 assert p.returncode==0,(label,i,p.returncode,p.stderr.decode(errors='replace')[-800:])
 return p.stdout
call(0,'cat > '+base+'/rootinfo_probe.cpp',(Path(__file__).parent/'rootinfo_probe.cpp').read_bytes(),label='source')
call(0,'g++ -O2 -std=c++14 -I'+src+'/src/comm '+base+'/rootinfo_probe.cpp '+src+'/src/comm/udma/tilexr_udma_root_info.cpp -o '+base+'/rootinfo_probe',label='compile')
raw=call(0,'echo RPBEGIN; base64 -w0 '+base+'/rootinfo_probe; echo; echo RPEND',label='fetch')
binary=base64.b64decode(raw.split(b'RPBEGIN')[-1].split(b'RPEND')[0]);assert binary[:4]==b'\x7fELF'
expected={'0/0':0,'0/3':1,'0/4':2,'0/5':3,'0/6':4,'0/7':5,'0/8':6,'0/1':7,'0/2':7,'1/0':8,'1/1':8,'1/2':8,'1/3':8,'1/5':8,'1/6':8}
def verify(i):
 if i:call(i,'cat > '+base+'/rootinfo_probe; chmod 700 '+base+'/rootinfo_probe',binary,label='deploy')
 out=call(i,'echo RPBEGIN; '+base+'/rootinfo_probe /etc/hccl_rootinfo.json; echo RPEND; sha256sum /etc/hccl_rootinfo.json',label='verify').decode(errors='replace')
 lines=out.split('RPBEGIN')[-1].split('RPEND')[0].strip().splitlines()
 assert lines[0]=='1 9 8',lines[0]
 maps={}
 for line in lines[1:]:
  local,port,index=line.split();maps.setdefault(local,{})[port]=int(index)
 reference_code="import json; j=json.load(open('/etc/hccl_rootinfo.json')); result={};\nfor d in j['rank_list']:\n addresses=[a for level in d['level_list'] for a in level['rank_addr_list'] if a.get('addr_type')=='EID']; assert len(addresses)==9; result[str(d['local_id'])]={port:index for index,a in enumerate(addresses) for port in a['ports']}\nprint(json.dumps(result))"
 reference=call(i,'python3 -c '+shlex.quote(reference_code),label='reference').decode(errors='replace')
 expected_maps=json.loads(reference.splitlines()[-1])
 assert len(maps)==8 and maps==expected_maps
 assert all('d2h' not in m for m in maps.values())
 route_counts={local:{str(index):sum(value==index for value in ports.values()) for index in range(9)} for local,ports in maps.items()}
 return {'node':i,'cards':8,'eids_per_card':9,'port_counts_by_local_eid':route_counts,'host_ip_indexed':False,'original_file_sha256':out.split('RPEND')[-1].strip().split()[0]}
with concurrent.futures.ThreadPoolExecutor(max_workers=4) as p:rows=list(p.map(verify,range(4)))
(evidence/'summary.json').write_text(json.dumps(rows,indent=2));print(json.dumps(rows))

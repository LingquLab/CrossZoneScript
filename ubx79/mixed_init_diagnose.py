"""只读导出初始化阶段的关键事件，排除通用 runtime 析构与无关 warning。"""
import json,subprocess,sys
from pathlib import Path
from shared_jetty48_abcabc_wqe16_run import SSH,STAGE
script=r'''
import json,re,subprocess
from pathlib import Path
root=Path('/root/ubx79-mixed-prefill48-166fd61-ge1d8kvZ')
attempt=root/'prefill-attempt-20261223T160041'
out={'read_only':True,'workspace':str(root),'rank_init':[],'occupancy':[]}
for rank in range(16):
 p=attempt/'output'/f'rank{rank}.log'
 lines=p.read_text(errors='replace').splitlines()
 domains=[s for s in lines if any(t in s for t in ('comm_wrap.cpp','TileXRCommInit','InitUDMA success','creating traffic domain'))]
 ra=[s for s in lines if any(t in s for t in ('RaInit failed','RaInitHdc','attaching to existing','TsdProcessOpen failed','create traffic domain:','tilexr init failed','ownership mismatch','route unavailable'))]
 errors=[s for s in lines if '[ERROR]' in s and not any(t in s for t in ('profiling','Profiling'))]
 out['rank_init'].append({'rank':rank,'domains':domains[-4:],'ra':ra[-5:],'first_errors':errors[:2]})
for device in range(16):
 p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=6)
 assert p.returncode==0
 pids=re.findall(r'Process id\s*:\s*(\d+)',p.stdout)
 if pids:out['occupancy'].append({'device':device,'pids':[int(x) for x in pids]})
out['timing_file_count']=len(list((attempt/'output').glob('*.timings.jsonl')))
out['verified_result_exists']=(root/'verified-result.json').exists()
txt=json.dumps(out,separators=(',',':'))
# 最关键的域和 RA 事件始终返回，避免同一错误重复十六次挤占返回空间。
if len(txt.encode())>19000:
 for rank in out['rank_init']:rank.pop('first_errors')
 txt=json.dumps(out,separators=(',',':'))
assert len(txt.encode())<19000
print(txt)
'''
p=subprocess.run(SSH+['root@90.90.93.79','python3 -B -'],input=script.encode(),capture_output=True,timeout=135)
(STAGE/'mixed-init-diagnose.log').write_bytes(p.stdout+p.stderr)
if p.returncode:
 sys.stderr.write(p.stderr[-1200:].decode(errors='replace'));raise SystemExit(p.returncode)
v=json.loads(p.stdout);assert v['read_only'] and len(p.stdout)<19000
print(p.stdout.decode(),end='')

# 只读取本机端口链路、解码失败和重试计数，不修改设备状态。
from job447a_port_measure import ssh,subprocess,json
def health():
    code=r'''import socket,subprocess,re,json,concurrent.futures
from pathlib import Path
assert socket.gethostname()=='hyperinstance-q5fbm-00004'
assert Path('/proc/sys/kernel/random/boot_id').read_text().strip()=='bc07163e-8f78-4e9f-98cc-e064de5c2183'
ports=[]
for dev in range(8):
 u=dev//4
 ports.extend((dev,u,i) for i in range(9))
 ports.extend((dev,1-u,i) for i in ([0,1,2,3,5,6] if not u else range(6)))
def check(t):
 d,u,p=t
 try:
  r=subprocess.run(['/usr/local/Ascend/driver/tools/hccn_tool','-g','-port_info','-i',str(d),'-u',str(u),'-p',str(p)],capture_output=True,text=True,timeout=8)
  v=dict(re.findall(r'^\s*(port_link|decoded_fail_block_num|retry_cnt|lstm_state):\s*(\w+)',r.stdout,re.M))
  if r.returncode==0 and len(v)==4:return ('%d/%d/%d'%t,[v['port_link'],v['lstm_state'],int(v['decoded_fail_block_num'],0),int(v['retry_cnt'],0)])
 except (OSError,ValueError,subprocess.TimeoutExpired):pass
with concurrent.futures.ThreadPoolExecutor(8) as pool:
 rows=dict(x for x in pool.map(check,ports) if x)
for t in ports:
 if '%d/%d/%d'%t not in rows:
  v=check(t)
  if v:rows[v[0]]=v[1]
print(json.dumps(rows))
'''
    r=subprocess.run(ssh+['python3 -'],input=code,capture_output=True,text=True,timeout=155)
    assert not r.returncode,r.stderr[-350:]
    rows=json.loads(r.stdout.splitlines()[-1])
    print(json.dumps(dict(stage='health',count=len(rows),inactive=[k for k,v in rows.items() if v[:2]!=['link','LINK_ACTIVE']])),flush=True)
    return rows

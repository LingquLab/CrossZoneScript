import json,pathlib,subprocess,sys,time
stage=pathlib.Path(r'C:\Users\c00987234\AppData\Local\Temp\ubx79-74a12b6-nco1vi48')
base=pathlib.Path(__file__).with_name('shared_jetty48_each32_wqe8_retest_server.py')
remote='/root/ubx79-shared48-each16-7efede6-ELOToMbJ'
upload=subprocess.run(['scp','-q','-o','BatchMode=yes',str(base),'root@90.90.93.79:'+remote+'/'],capture_output=True,timeout=40)
assert upload.returncode==0,upload.stderr.decode(errors='replace')[-1200:]
script=pathlib.Path(__file__).with_name('shared48_each32_wqe8_retest_server.py').read_bytes()
p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=10','-o','ServerAliveInterval=5','-o','ServerAliveCountMax=6','root@90.90.93.79','python3 -u -'],input=script,capture_output=True,timeout=350)
stamp=time.strftime('%Y%m%dT%H%M%S');log=stage/('shared48-each32-wqe8-retest-'+stamp+'.log');log.write_bytes(p.stdout+p.stderr)
print(json.dumps(dict(ssh_exit=p.returncode,saved_green_log=str(log))),flush=True)
if p.returncode:
 sys.stderr.write((p.stderr+p.stdout[-1700:]).decode(errors='replace')[-2300:]);raise SystemExit(p.returncode)
values=[]
for line in p.stdout.decode().splitlines():
 try:v=json.loads(line)
 except json.JSONDecodeError:continue
 if v.get('requested_case_passed'):values.append(v)
assert len(values)==1
encoded=json.dumps(values[0]);assert len(encoded.encode())<14000
print(encoded)

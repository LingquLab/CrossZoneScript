import json,pathlib,shlex,subprocess,sys,time
stage=pathlib.Path(r'C:\Users\c00987234\AppData\Local\Temp\ubx79-74a12b6-nco1vi48')
script=pathlib.Path(__file__).with_name('shared48_each48_cleanup_resume_server.py').read_bytes()
# stdin 脚本在本次 SSH 中前台执行，避免改写原有构建或测试样本。
p=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=10','-o','ServerAliveInterval=5','-o','ServerAliveCountMax=6','root@90.90.93.79','python3 -u -'],input=script,capture_output=True,timeout=350)
stamp=time.strftime('%Y%m%dT%H%M%S');log=stage/('shared48-each48-cleanup-resume-'+stamp+'.log');log.write_bytes(p.stdout+p.stderr)
print(json.dumps(dict(ssh_exit=p.returncode,saved_green_log=str(log))),flush=True)
if p.returncode:
 sys.stderr.write((p.stderr+p.stdout[-1700:]).decode(errors='replace')[-2200:]);raise SystemExit(p.returncode)
# 复用冻结 run 包装器的最终结果验证/小摘要；成功结果已存在时不会重复启动测试。
import shared_jetty48_each48_wqe16_run
shared_jetty48_each48_wqe16_run.main()

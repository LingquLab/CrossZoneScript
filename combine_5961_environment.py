"""Read-only prerequisite check on the two newly selected benchmark nodes."""
from pathlib import Path
import combine_ep16_correctness as runner
import combine_ep16_readiness as readiness

HOSTS = ('7.248.102.59', '7.248.102.61')

EXTRA = r'''
report.pop('ready', None)
report['arch'] = os.uname().machine
report['free_bytes'] = shutil.disk_usage('/home/cyj').free
info = subprocess.run(['npu-smi','info'],capture_output=True,text=True,timeout=10)
report['device_models'] = sorted(set(re.findall(r'\bAscend950[A-Za-z0-9_-]*\b',info.stdout)))
profiler = cann/'tools/profiler/bin/msprof'
report['msprof'] = str(profiler) if profiler.is_file() else None
options = {}
if profiler.is_file():
    import shlex
    setup = next((path for path in (cann/'set_env.sh',cann.parent/'set_env.sh') if path.is_file()),None)
    if setup:
        command = 'source '+shlex.quote(str(setup))+' >/dev/null 2>&1\n'+shlex.join([str(profiler),'--help'])
        help_result = subprocess.run(['bash','-lc',command],capture_output=True,text=True,timeout=25)
        help_text = help_result.stdout+help_result.stderr
        options = {flag:flag in help_text for flag in
                   ('--task-time','--ai-core','--aic-metrics','--export','--output')}
report['profiler_options'] = options
ports = {}
for port in (29852,29853,29854):
    try:
        with socket.socket() as check:
            check.bind(('0.0.0.0',port))
        ports[str(port)] = True
    except OSError:
        ports[str(port)] = False
report['ports_free'] = ports
healthy = all(item['query_ok'] and item['health'] and
              all(value.upper() in ('OK','0','0X0') for value in item['health'])
              for item in report['health'])
report['environment_ready'] = bool(
    report['arch'] == 'aarch64' and report['device_models'] == ['Ascend950DT'] and
    report['sdk']['headers'] and report['sdk']['library'] and report['cann']['compiler'] and
    report['rootinfo']['valid'] and healthy and report['msprof'] and
    options and all(options.values()) and all(ports.values()) and report['free_bytes'] > 512*1024**2)
print('CZD_5961_ENVIRONMENT '+json.dumps(report,sort_keys=True))
'''


def probe(host):
    checker = Path(__file__).with_name('combine_npu_status.py').read_text(encoding='utf-8')
    code = ('host='+repr(host)+'\nchecker='+repr(checker)+'\n'+
            readiness.PROBE.replace('29819','29852')+'\n'+EXTRA)
    return runner.remote_program(host,code,'CZD_5961_ENVIRONMENT ',110)

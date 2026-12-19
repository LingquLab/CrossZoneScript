"""Bounded profiler/artifact preflight; no NPU workload launch."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import sys
import combine_ep16_correctness as runner
import combine_deploy_ep16 as deploy

PROBE = r'''from pathlib import Path
import hashlib, json, os, re, shlex, shutil, socket, subprocess
root = Path('/home/cyj/DeepGEMM-Ascend-combine-30734fba0783')
report = {'host': host, 'tested_commit': '30734fba0783ca100ed870a3d8d99407ce8a6bc3', 'npu_launched': False}
expected = {'combine.o': '440106ccff57711592faa0db9c2fc829673a89fae6f112fbf271194bae80c313',
            'combine_distributed_host': 'c5e7a7aeb452dc52a3c8384ac5973e4da6479398bae3a069945b5df1ca578dd0'}
manifest = json.loads((root/'.combine-deployment.json').read_text())
report['source_verified'] = manifest['commit'] == report['tested_commit'] and all(
    (root/name).is_file() and not (root/name).is_symlink() and hashlib.sha256((root/name).read_bytes()).hexdigest() == digest
    for name,digest in manifest['files'].items())
report['binaries_verified'] = all((root/'.build/pooled_combine'/name).is_file()
    and hashlib.sha256((root/'.build/pooled_combine'/name).read_bytes()).hexdigest() == digest for name,digest in expected.items())
cann = next(p for p in [Path('/usr/local/Ascend/ascend-toolkit/latest'), Path('/usr/local/Ascend/cann')] if (p/'bin/bisheng').is_file())
setup = next(p for p in [cann/'set_env.sh',cann.parent/'set_env.sh'] if p.is_file())
probe = subprocess.run(['bash','-lc','source '+shlex.quote(str(setup))+' >/dev/null 2>&1\ncommand -v msprof'],
                       capture_output=True,text=True,timeout=15)
paths = [Path(p) for p in probe.stdout.splitlines() if p.startswith('/')]
paths += [cann/'tools/profiler/bin/msprof',cann/'bin/msprof']
profiler = next((p for p in paths if p.is_file()),None)
report['msprof'] = str(profiler.resolve()) if profiler else None
if profiler:
    script = 'source '+shlex.quote(str(setup))+' >/dev/null 2>&1\n'+shlex.join([str(profiler),'--help'])
    p = subprocess.run(['bash','-lc',script],capture_output=True,text=True,timeout=25)
    help_text = p.stdout+p.stderr
    report['profiler_options'] = {flag: flag in help_text for flag in ['--application','--task-time','--ai-core','--export','--output']}
    Path('/home/cyj/.combine-ep16-msprof-help.txt').write_text(help_text)
report['cann_root'] = str(cann.resolve())
versions = {}
for label,path in [('cann',cann/'version.info'),('driver',Path('/usr/local/Ascend/driver/version.info'))]:
    if path.is_file():
        versions[label] = [line.strip()[:100] for line in path.read_text(errors='replace').splitlines()
                           if re.match(r'(?i)^(?:version|package_version|driver_version)\s*[:=]',line.strip())][:3]
report['versions'] = versions
try:
    with socket.socket() as sock:
        sock.bind(('0.0.0.0',29823))
    report['port_free'] = True
except OSError:
    report['port_free'] = False
report['ready'] = report['source_verified'] and report['binaries_verified'] and bool(profiler) and report['port_free']
print('CZD_EP16_PERF_PREFLIGHT '+json.dumps(report,sort_keys=True))
'''

def main():
    def probe(host):
        return runner.remote_program(host,'host='+repr(host)+'\n'+PROBE,'CZD_EP16_PERF_PREFLIGHT ',80)
    with ThreadPoolExecutor(max_workers=2) as pool:
        hosts = list(pool.map(probe,deploy.HOSTS))
    result = {'hosts':hosts,'ready':all(x.get('ready') for x in hosts),'npu_launched':False}
    Path('combine-ep16-perf-preflight.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result,sort_keys=True),file=sys.stdout if result['ready'] else sys.stderr)
    return 0 if result['ready'] else 1

if __name__ == '__main__':
    sys.exit(main())

"""Deploy and compile the opt-in tracing candidate; never launch an NPU."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import argparse
import contextlib
import io
import json
import re
import sys
import combine_deploy_ep16 as deploy
import combine_ep16_correctness as runner

HOSTS=('7.248.102.63','7.248.102.64')
BUILD=r'''from pathlib import Path
import hashlib,json,os,re,shlex,signal,subprocess
root=Path(destination)
assert b'\r\n' not in (root/'tests/megamoe_pooled/run_combine_distributed.sh').read_bytes(), 'BUILD_SCRIPT_NOT_LF'
build=root/'.build/pooled_combine_trace'
build.mkdir(parents=True,exist_ok=True)
cann=Path('/usr/local/Ascend/ascend-toolkit/latest')
if not (cann/'bin/bisheng').is_file():
    cann=Path('/usr/local/Ascend/cann')
setup=next(p for p in [cann/'set_env.sh',cann.parent/'set_env.sh'] if p.is_file())
command=['set -e','source '+shlex.quote(str(setup)),
         'export TILEXR_PREFIX=/home/cyj/combine32-compare/install',
         'export COMBINE_TRACE=1',
         shlex.join(['bash',str(root/'tests/megamoe_pooled/run_combine_distributed.sh'),'build',str(build)])]
report={'host':host,'revision':revision,'source':str(root),'build_dir':str(build),'npu_launched':False}
library=Path('/home/cyj/combine32-compare/install/lib64/libtile-comm.so')
report['tilexr_library_sha256']=hashlib.sha256(library.read_bytes()).hexdigest()
report['cann_root']=str(cann.resolve())
with (build/'trace-build.log').open('wb') as capture:
    process=subprocess.Popen(['bash','-lc','\n'.join(command)],stdin=subprocess.DEVNULL,
                             stdout=capture,stderr=subprocess.STDOUT,start_new_session=True)
    try:
        code=process.wait(timeout=420)
    except subprocess.TimeoutExpired:
        os.killpg(process.pid,signal.SIGTERM)
        try:
            code=process.wait(timeout=5)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid,signal.SIGKILL)
            code=process.wait(timeout=5)
        report['timeout']=True
report.update(status='PASS' if code==0 else 'FAIL',exit_code=code)
if code:
    text=(build/'trace-build.log').read_bytes()[-65536:].decode('utf-8',errors='replace')
    report['errors']=[line[:220] for line in text.splitlines() if re.search(r'error:|undefined reference|cannot find|No such file',line,re.I)][:3]
for name in ['combine.o','combine_distributed_host']:
    path=build/name
    if path.is_file():
        report[name]={'bytes':path.stat().st_size,'sha256':hashlib.sha256(path.read_bytes()).hexdigest()}
headers=[]
for path in cann.rglob('sys_var.h'):
    if len(headers)>=8:
        break
    text=path.read_text(errors='replace')
    if 'asc_get_system_clock' in text:
        start=text.index('asc_get_system_clock')
        section=text[max(0,start-200):start+1600]
        headers.append({'path':str(path),'clock_conversion_constants':sorted(set(re.findall(r'\b(?:1000|50)\b',section)))})
report['timer_headers']=headers
(build/'trace-build-summary.json').write_text(json.dumps(report,indent=2))
print('CZD_6364_TRACE_BUILD '+json.dumps(report,sort_keys=True))
'''

def main():
    parser=argparse.ArgumentParser()
    parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    revision=args['revision']
    assert re.fullmatch('[0-9a-f]{40}',revision)
    deploy.HOSTS=HOSTS
    deploy.REVISION=revision
    deploy.DESTINATION='/home/cyj/DeepGEMM-Ascend-combine-'+revision[:12]+'-lf'
    def old_eol(host):
        code="from pathlib import Path\nimport json\np=Path('/home/cyj/DeepGEMM-Ascend-combine-79e43c38a706/tests/megamoe_pooled/run_combine_distributed.sh')\nraw=p.read_bytes() if p.is_file() else b''\nprint('CZD_TRACE_EOL '+json.dumps({'host':host,'exists':p.is_file(),'crlf_lines':raw.count(bytes([13,10]))}))"
        return runner.remote_program(host,'host='+repr(host)+'\n'+code,'CZD_TRACE_EOL ',35)
    with ThreadPoolExecutor(max_workers=2) as pool:
        old=list(pool.map(old_eol,HOSTS))
    with contextlib.redirect_stdout(io.StringIO()):
        deployed=deploy.main()
    if deployed:
        raise RuntimeError('TRACE_SOURCE_DEPLOYMENT_FAILED')
    def build(host):
        program=('host='+repr(host)+'\nrevision='+repr(revision)+'\ndestination='+repr(deploy.DESTINATION)+'\n'+BUILD)
        return runner.remote_program(host,program,'CZD_6364_TRACE_BUILD ',500)
    with ThreadPoolExecutor(max_workers=2) as pool:
        builds=list(pool.map(build,HOSTS))
    ok=all(item.get('status')=='PASS' for item in builds)
    if ok:
        ok=all(builds[0][name]['sha256']==builds[1][name]['sha256'] for name in ['combine.o','combine_distributed_host'])
    report={'status':'PASS' if ok else 'FAIL','revision':revision,'destination':deploy.DESTINATION,'builds':builds,
            'prior_eol_evidence':old,'archive_eol':'LF','npu_launched':False}
    Path('combine-6364-trace-prepared.json').write_text(json.dumps(report,indent=2),encoding='utf-8')
    print(json.dumps(report,sort_keys=True),file=sys.stdout if ok else sys.stderr)
    return 0 if ok else 1

if __name__=='__main__':
    try:
        sys.exit(main())
    except Exception as error:
        report={'status':'BLOCKED','category':type(error).__name__}
        if isinstance(error,deploy.StepFailure):
            report['reason']=str(error)
        print(json.dumps(report),file=sys.stderr)
        sys.exit(1)

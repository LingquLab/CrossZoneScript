"""Remove only enumerated failed task snapshots, then check .61 trace records."""
from pathlib import Path
import contextlib
import io
import json
import sys
import combine_ep16_correctness as runner
import combine_63_trace_probe as single

CLEAN=r'''from pathlib import Path
import hashlib,json,os,shutil,time
root=Path('/home/cyj')
names=['DeepGEMM-Ascend-combine-79e43c38a706','DeepGEMM-Ascend-combine-79e43c38a706-lf',
       'DeepGEMM-Ascend-combine-8dba15f0ce95-lf','DeepGEMM-Ascend-combine-e51868ada6c3-lf']
paths=[root/name for name in names]
active=[]
for process in Path('/proc').glob('[0-9]*/cmdline'):
    try:
        command=process.read_bytes()
        if any(str(path).encode() in command for path in paths):active.append(int(process.parent.name))
    except OSError:pass
assert not active,'CANDIDATE_STILL_REFERENCED_BY_PROCESS'
archive=root/('combine-cleanup-evidence-20261220-'+str(int(time.time())))
archive.mkdir()
before=shutil.disk_usage(root).free
removed=[]
skipped=[]
for path in paths:
    if not path.exists():continue
    assert path.parent==root and path.resolve()==path and not path.is_symlink()
    manifest=json.loads((path/'.combine-deployment.json').read_text())
    assert manifest['branch']=='codex/megamoe-pooled-combine'
    assert manifest['commit'][:12] in path.name
    allowed={'.combine-deployment.json'}|set(manifest['files'])|{
        '.build/pooled_combine_trace/'+name for name in ['combine.o','combine.rel.o','combine_distributed_host',
                                                        'trace-build.log','trace-build-summary.json']}
    actual={file.relative_to(path).as_posix() for file in path.rglob('*') if file.is_file()}
    pristine=True
    for name,wanted in manifest['files'].items():
        relative=Path(name)
        source=path/relative
        if relative.is_absolute() or '..' in relative.parts or source.is_symlink() or not source.is_file() or not source.resolve().is_relative_to(path):
            pristine=False;break
        if hashlib.sha256(source.read_bytes()).hexdigest()!=wanted:
            pristine=False;break
    if not pristine or actual-allowed:
        skipped.append({'path':str(path),'reason':'MODIFIED_SOURCE_OR_UNRECOGNIZED_FILES'})
        continue
    relative_files=['.combine-deployment.json','.build/pooled_combine_trace/trace-build.log',
                    '.build/pooled_combine_trace/trace-build-summary.json']
    for name in relative_files:
        source=path/name
        if source.is_file():
            destination=archive/path.name/name
            destination.parent.mkdir(parents=True,exist_ok=True)
            shutil.copy2(source,destination)
    size=sum(file.stat().st_blocks*512 for file in path.rglob('*') if file.is_file() and not file.is_symlink())
    shutil.rmtree(path)
    removed.append({'path':str(path),'allocated_bytes':size,'commit':manifest['commit']})
after=shutil.disk_usage(root).free
report={'host':'7.248.102.63','removed':removed,'archived_evidence':str(archive),'free_before':before,
        'free_after':after,'free_delta':after-before,'active_references':active,'skipped':skipped}
(archive/'cleanup-manifest.json').write_text(json.dumps(report,indent=2))
print('CZD_CLEANUP_DONE '+json.dumps(report,sort_keys=True))
'''

cleanup=runner.remote_program('7.248.102.63',CLEAN,'CZD_CLEANUP_DONE ',70)
Path('combine-63-cleanup-20261220.json').write_text(json.dumps(cleanup,indent=2),encoding='utf-8')
output=io.StringIO()
errors=io.StringIO()
with contextlib.redirect_stdout(output),contextlib.redirect_stderr(errors):
    code=single.main('e62965095c58f77f7922f2ac360677d163002999',profiling=False,host='7.248.102.61')
lines=(output.getvalue()+errors.getvalue()).splitlines()
local=json.loads(lines[-1]) if lines else {'status':'NO_LOCAL_RESULT'}
print(json.dumps({'cleanup':cleanup,'local_verify':local},sort_keys=True),file=sys.stdout if code==0 else sys.stderr)
sys.exit(code)

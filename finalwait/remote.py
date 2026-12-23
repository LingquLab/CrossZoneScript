#!/usr/bin/env python3
"""Deploy/build/run an isolated final-wait experiment; preserve old archives."""
import base64
import hashlib
import json
import os
import pathlib
import re
import shutil
import socket
import subprocess
import sys
import time

ROOT=pathlib.Path('/home/ma-user/work/h30059441/runs/a5-sdma-smallpacket-20261221')
BASE=ROOT/'issue32-31537-13407b46'
SOURCE=pathlib.Path('/home/ma-user/work/h30059441/code/a5-sdma-3e5db351')
PINNED={'host':'8aba60d575bff03f2ce0303de2e0e2daf1c150368391acb641c897f1c10ac338',
    'kernel.bin':'c42b65411306962fb212652b62e4be683c9ec1406552a3859e099e764c7775f2',
    'warm.bin':'3b7bd0e079a1b6f410e1a8bb2dd3f3964da0a25332094019c066255082b15bb7'}

def sha(p): return hashlib.sha256(p.read_bytes()).hexdigest()
def save(p,a): p.write_text(json.dumps(a,indent=2,ensure_ascii=True)+'\n')

def live(p):
    rows=[]
    for proc in pathlib.Path('/proc').iterdir():
        if not proc.name.isdigit(): continue
        try:
            if (proc/'cwd').resolve()!=p: continue
            cmd=(proc/'cmdline').read_bytes().decode(errors='replace').replace('\0',' ')
            if '/host ' in cmd or '/final-host ' in cmd or 'runner.py' in cmd:
                rows.append(dict(pid=int(proc.name),command=cmd[:250]))
        except OSError: pass
    return rows

def command(p,label,argv,timeout=170,env=None):
    log=p/(label+'.log');assert not log.exists(),'Existing command evidence: inspect before replay'
    with log.open('w') as f:
        r=subprocess.run(argv,cwd=p,env=env,stdout=f,stderr=subprocess.STDOUT,timeout=timeout)
    save(p/(label+'.exit.json'),dict(exit_code=r.returncode))
    print(json.dumps(dict(step=label,exit_code=r.returncode)),flush=True)
    if r.returncode:
        lines=log.read_text(errors='replace').splitlines()
        errors=[x for x in lines if any(s in x.lower() for s in ('error:','fatal','undefined reference','assertion','runtime error','addresssanitizer'))]
        print(json.dumps(dict(bounded_errors=(errors or lines[-6:])[:6])),flush=True)
        raise RuntimeError('Failed step: '+label)

def build(p):
    old=ROOT/'batch-sweep-200k'
    original=dict((label,[x.replace(str(old),str(p)) for x in argv])
        for label,argv in json.loads((old/'BUILD_COMMANDS.json').read_text()))
    cxx=original['host-build'][0]
    model=[cxx,'-std=c++14','-O0','-g','-D_GLIBCXX_ASSERTIONS',
        '-I'+str(p/'model_stubs'),'-I'+str(p/'include'),'-I'+str(SOURCE/'include'),
        '-I'+str(p/'issue32'),str(p/'issue32/test.cpp'),'-o',str(p/'finalwait-model')]
    command(p,'model-build-plain',model)
    command(p,'model-test-plain',[str(p/'finalwait-model')],timeout=60)
    optimized=[('-O2' if x=='-O0' else (str(p/'finalwait-model-o2') if x==str(p/'finalwait-model') else x)) for x in model]
    command(p,'model-build-o2',optimized)
    command(p,'model-test-o2',[str(p/'finalwait-model-o2')],timeout=60)
    save(p/'MODEL_VALIDATION.json',dict(cxx_standard=14,debug_assertion_model=True,
        optimized_assertion_model=True,asan_covered=False,
        asan_unavailable_log_sha256=sha(p/'model-build.log') if (p/'model-build.log').exists() else None))
    flags=[original['kernel-build'][0],'-xcce','--cce-aicore-only','--cce-aicore-arch=dav-c310-vec',
        '-DCATLASS_ARCH=3510','-O2','-std=gnu++17','-mllvm','-cce-aicore-stack-size=0x8000',
        '-mllvm','-cce-aicore-function-stack-size=0x8000','-mllvm','-cce-aicore-dcci-insert-for-scalar=false',
        '-DTILEXR_HAVE_PTO_SDMA=1',*[x for x in original['kernel-build'] if x.startswith('-I')]]
    commands=[('model-build-plain',model),('model-test-plain',[str(p/'finalwait-model')]),
        ('model-build-o2',optimized),('model-test-o2',[str(p/'finalwait-model-o2')])]
    for stem,src in (('kernel','issue32/kernel.cpp'),('clock','clock.cpp')):
        cmd=flags+['-MMD','-MF',str(p/(stem+'.d')),'-c',str(p/src),'-o',str(p/(stem+'.o'))]
        commands.append((stem+'-build',cmd));command(p,stem+'-build',cmd)
    link=original['kernel-link'];i=link.index(str(p/'kernel.o'));link.insert(i+1,str(p/'clock.o'))
    commands.append(('kernel-link',link));command(p,'kernel-link',link)
    host=[('-std=c++14' if x.startswith('-std=') else (str(p/'final-host') if x==str(p/'host') else x))
        for x in original['host-build']]
    if not any(x.startswith('-std=') for x in host): host.insert(1,'-std=c++14')
    commands.append(('host-build',host));command(p,'host-build',host)
    save(p/'BUILD_COMMANDS.json',commands)
    deps=(p/'kernel.d').read_text()
    assert all(str(p/n) in deps for n in ('issue32/kernel.cpp','issue32/contract.h',
        'include/tilexr/comm/sdma/device/batch.h','include/tilexr/comm/sdma/device/a5.h'))
    syms=subprocess.run(['readelf','-Ws',str(p/'kernel.bin')],capture_output=True,text=True,check=True).stdout
    (p/'kernel-symbols.log').write_text(syms)
    assert all(re.search(r'\b'+n+r'\b',syms) for n in ('issue32_main','issue32_clock'))
    external=[SOURCE/n for n in ('src/comm/sdma/tilexr_sdma_a5_backend.cpp','src/comm/sdma/tilexr_sdma_a5_backend.h',
        'src/comm/sdma/tilexr_sdma_a5_cleanup.h','include/tilexr/comm/args.h','include/tilexr/comm/sdma/a5_types.h')]
    for name in ('host','final-host'):
        r=subprocess.run(['ldd',str(p/name)],capture_output=True,text=True,check=True)
        (p/(name+'-ldd.log')).write_text(r.stdout+r.stderr)
        assert 'not found' not in r.stdout and '/devlib/' not in r.stdout
        assert '/usr/local/Ascend/driver/lib64/driver/libascend_hal.so' in r.stdout
        for line in r.stdout.splitlines():
            if any(line.strip().startswith(x+' ') for x in ('libascendcl.so','libruntime.so','libascend_hal.so')):
                external.append(pathlib.Path(line.split('=>',1)[1].split()[0]).resolve())
    external += [BASE/n for n in ('host','kernel.bin','warm.bin','FINAL_ISSUE32_RESULTS.json','execution-provenance.json')]
    files=set(json.loads((p/'input-manifest.json').read_text()))|{'host','final-host','baseline.bin','kernel.bin',
        'warm.bin','BUILD_COMMANDS.json','PLAN.json','input-manifest.json','BASELINE_PROVENANCE.json',
        'model-test-plain.log','model-test-plain.exit.json','model-test-o2.log','model-test-o2.exit.json','MODEL_VALIDATION.json'}
    files.update(n for n in ('model-build.log','model-build.exit.json','PREPARE_RECOVERY.json',
        'remote.before-model-recovery.py') if (p/n).is_file())
    save(p/'execution-provenance.json',dict(files={n:sha(p/n) for n in sorted(files)},
        external_inputs={str(f):sha(f) for f in sorted(set(external))},hostname=socket.gethostname(),port=31537,device=1))
    print(json.dumps(dict(build_verified=True,model_test_passed=True,no_device_work_launched=True,
        artifacts_sha256={n:sha(p/n) for n in ('host','final-host','baseline.bin','kernel.bin','warm.bin')},
        derived_sources_sha256={n:sha(p/n) for n in ('issue32/kernel.cpp','issue32/contract.h','issue32/validate.h','host.cpp')},
        provenance_sha256=sha(p/'execution-provenance.json'))),flush=True)

def main(config,assets):
    assert socket.gethostname()=='notebook-33892208-cbd5-4420-bc87-7701f7e87bdb'
    p=pathlib.Path(config['directory']);phase=config['phase']
    assert p.parent==ROOT and p.name=='finalwait-31537-20261223' and config['port']==31537
    assert not live(p),'Own workload still running'
    os.environ['LD_LIBRARY_PATH']='/usr/local/Ascend/cann-9.2.T550/aarch64-linux/lib64:/usr/local/Ascend/driver/lib64/driver:'+os.environ.get('LD_LIBRARY_PATH','')
    os.environ['PATH']='/usr/local/Ascend/cann-9.2.T550/bin:/usr/local/Ascend/cann-9.2.T550/tools/bisheng_compiler/bin:'+os.environ.get('PATH','')
    if phase=='inspect':
        logs={}
        if p.is_dir():
            for f in sorted(p.glob('*.log')):
                if f.name.startswith('gate-'): continue
                lines=f.read_text(errors='replace').splitlines()
                errors=[x for x in lines if any(s in x.lower() for s in ('error:','fatal','assertion','failed','runtime error','addresssanitizer'))]
                if errors or f.name.startswith('model-'):
                    logs[f.name]=dict(bytes=f.stat().st_size,sha256=sha(f),
                        bounded_tail=lines[-6:] if f.name.startswith('model-') else (errors or lines[-3:])[:6])
        print(json.dumps(dict(read_only=True,exists=p.is_dir(),own_live_work=live(p),logs=logs,
            completed_cases=len(list(p.glob('*.validated.json'))),
            failure=json.loads((p/'STOP_FAILURE.json').read_text()) if (p/'STOP_FAILURE.json').exists() else None)),flush=True)
        return
    if phase=='prepare':
        assert not p.exists(),'Existing target: inspect, do not replay'
        assert not live(BASE) and sha(BASE/'FINAL_ISSUE32_RESULTS.json')=='6e996f93830ad9b956c10531bb1ac0650fdf74f5962204dff0770d30acfc2239'
        assert all(sha(BASE/n)==h for n,h in PINNED.items())
        oldproof=json.loads((BASE/'execution-provenance.json').read_text())
        for n,h in oldproof['external_inputs'].items(): assert sha(pathlib.Path(n))==h,'Baseline dependency changed: '+n
        p.mkdir()
        for n,item in assets.items():
            rel=pathlib.PurePosixPath(n);assert not rel.is_absolute() and '..' not in rel.parts
            data=base64.b64decode(item['data']);assert hashlib.sha256(data).hexdigest()==item['sha256']
            dest=p/n;dest.parent.mkdir(parents=True,exist_ok=True);dest.write_bytes(data)
        save(p/'input-manifest.json',{n:x['sha256'] for n,x in assets.items()})
        for source,dest in (('host','host'),('kernel.bin','baseline.bin'),('warm.bin','warm.bin')):
            shutil.copy2(BASE/source,p/dest)
        save(p/'BASELINE_PROVENANCE.json',dict(directory=str(BASE),artifacts=PINNED,
            source_kernel_sha256=sha(BASE/'issue32/kernel.cpp'),baseline_not_recompiled=True))
        save(p/'PLAN.json',dict(device=1,port=31537,workers=32,channels=32,count_per_channel=1600,total_packets=51200,
            sizes=[512,1024],sqes_per_batch=128,data_capacity_per_batch=127,rounds_per_channel=13,
            entries_per_channel=1613,expected_sq_depth=2049,total_sqes=51616,total_doorbells=416,
            stride=4096,reverse_destination=True,warm_workers=1,repetitions=3,unique_cases=12,diag=0,
            pair_orders=[['w2','final'],['final','w2'],['w2','final']],
            final_wait_calls_per_channel=1,final_marker_slots_per_channel=13,
            final_scratch_bytes=53248,original_archives_immutable=True,no_production_source_changes=True))
        build(p);return
    if phase=='resume_prepare':
        assert p.is_dir() and not (p/'execution-provenance.json').exists()
        assert not list(p.glob('*.command.json')) and not (p/'kernel-build.log').exists()
        assert json.loads((p/'model-build.exit.json').read_text())['exit_code']==1
        assert 'cannot find -lasan' in (p/'model-build.log').read_text()
        manifest=json.loads((p/'input-manifest.json').read_text())
        assert all(sha(p/n)==h for n,h in manifest.items()), 'Deployed input changed'
        backup=p/'remote.before-model-recovery.py';assert not backup.exists()
        shutil.copy2(p/'remote.py',backup)
        for n in ('remote.py','README.md'):
            data=base64.b64decode(assets[n]['data']);assert hashlib.sha256(data).hexdigest()==assets[n]['sha256']
            (p/n).write_bytes(data);manifest[n]=assets[n]['sha256']
        save(p/'input-manifest.json',manifest)
        save(p/'PREPARE_RECOVERY.json',dict(reason='CPU model linker cannot find libasan',
            retained_log_sha256=sha(p/'model-build.log'),kernel_source_unchanged=True,
            replacement='C++14 O0 and O2 assertion models; no ASan coverage claimed',no_device_work_launched=True))
        build(p);return
    assert p.is_dir() and phase in ('CAL','RUN','status')
    if phase=='status':
        print(json.dumps(dict(live=live(p),completed_cases=len(list(p.glob('*.validated.json'))),
            complete=(p/'FINAL_WAIT_RESULTS.json').is_file())),flush=True);return
    if config.get('wait') and (p/'wait-state.json').exists():
        a=json.loads((p/'wait-state.json').read_text());assert a['stage']==phase
        deadline=a['next_check_epoch'];assert deadline-time.time()<=305
        print(json.dumps(dict(waiting_until=deadline,stage=phase)),flush=True)
        while time.time()<deadline: time.sleep(min(30,max(0,deadline-time.time())))
    r=subprocess.run([sys.executable,str(p/'runner.py'),phase],cwd=p,timeout=900)
    print(json.dumps(dict(runner_rc=r.returncode,phase=phase)),flush=True)
    assert r.returncode==0,'Failed phase: later work stopped'

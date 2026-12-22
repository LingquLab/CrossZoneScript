#!/usr/bin/env python3
"""Independent test directory; immutable delivered probe, no production edits."""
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

ROOT = pathlib.Path('/home/ma-user/work/h30059441/runs/a5-sdma-smallpacket-20261221')
RR = ROOT / 'rr32-51200-5c5de1f2'
FAILED = ROOT / 'issue32-31537-9f1ec8f9'
EXPECTED = {
    'issue32/contract.h':'9f1ec8f9a857d23b772a754e10316c760b1846d19e6ddd5d69003ffb4c958116',
    'issue32/kernel.cpp':'13407b461069a4c1ebca929de60482d9befe7c9dafc5fc47d55360aae1a13796',
    'issue32/validate.h':'4cd2686c3b94539d5453b76588d8941a785478cfe74258b525cec57e2cadc30d',
    'issue32/report.py':'a8ab7577c5854ecd0efc185649b8886b5f2703f6ff20358e77f64a0cfbc42d71',
    'issue32/README.md':'420e5bde2fc52381078d4da4eb25ae77eb5b1f6b3970428d23059f056bdf9b42',
    'issue32/test.cpp':'07c20b291905d5db5581a278d165e013992c1babbb560dc668f0ba4c2a3e6605',
    'issue32/test_report.py':'96ba135f9d768c65cb28a0dce96bc982eced94f7fe528287475667f323a1aa18',
    'rr32/contract.h':'5c5de1f26698a0303174e63a5d6a64b64544feb21a99b5721c48a4b3194079fe',
    'rr32/kernel.cpp':'2c4b21fc508bfd6065fc9456961e3a0a6c047080be717976ed7128dbe453b19a',
    'rr32/round_robin.h':'f2bd0bd37de622db062f2569576decc447f74298faadb83d6e742b28a24313da',
    'rr32/validate.h':'61cdc3e2d86718544e326893a52f8071bfd9f81c52edf521f96935ea32d83bde',
    'include/tilexr/comm/sdma/device/batch.h':'82a265fc065b032d210f1d376d42140feead0d8f130b238067126a193232dc92',
    'include/tilexr/comm/sdma/device/a5.h':'1d7e4530267b162183e940dde9e49943150873a808c4d70556e9b384be21e8e4',
    'include/tilexr/comm/sdma/device/api.h':'ee3801dbb1d5bf39bf900fc11b4f7175de0e28437f58be4f42f92eb5f5cd022a',
}

def sha(p):
    return hashlib.sha256(p.read_bytes()).hexdigest()

def save(p,a):
    p.write_text(json.dumps(a,indent=2,ensure_ascii=True)+'\n')

def live(p):
    rows=[]
    for proc in pathlib.Path('/proc').iterdir():
        if not proc.name.isdigit():
            continue
        try:
            if (proc/'cwd').resolve()!=p:
                continue
            cmd=(proc/'cmdline').read_bytes().decode(errors='replace').replace('\0',' ')
            if '/host ' in cmd or 'runner.py' in cmd:
                rows.append(dict(pid=int(proc.name),command=cmd[:300]))
        except OSError:
            pass
    return rows

def build(p):
    old=ROOT/'batch-sweep-200k'
    baseline=json.loads((old/'BUILD_COMMANDS.json').read_text())
    baseline=[(label,[arg.replace(str(old),str(p)) for arg in cmd]) for label,cmd in baseline]
    original=dict(baseline)
    includes=[x for x in original['kernel-build'] if x.startswith('-I')]
    flags=[original['kernel-build'][0],'-xcce','--cce-aicore-only','--cce-aicore-arch=dav-c310-vec',
           '-DCATLASS_ARCH=3510','-O2','-std=gnu++17','-mllvm','-cce-aicore-stack-size=0x8000',
           '-mllvm','-cce-aicore-function-stack-size=0x8000','-mllvm','-cce-aicore-dcci-insert-for-scalar=false',
           '-DTILEXR_HAVE_PTO_SDMA=1',*includes]
    commands=[]
    for stem,source in [('kernel','issue32/kernel.cpp'),('clock','clock.cpp')]:
        commands.append((stem+'-build',flags+['-MMD','-MF',str(p/(stem+'.d')),'-c',str(p/source),'-o',str(p/(stem+'.o'))]))
    link=original['kernel-link']
    index=link.index(str(p/'kernel.o'))
    link.insert(index+1,str(p/'clock.o'))
    commands.append(('kernel-link',link))
    assert sha(FAILED/'host')=='8aba60d575bff03f2ce0303de2e0e2daf1c150368391acb641c897f1c10ac338'
    assert sha(FAILED/'host.cpp')==sha(p/'host.cpp'), 'Reuse exact original Host source and binary'
    shutil.copy2(FAILED/'host',p/'host')
    save(p/'HOST_PROVENANCE.json',dict(source=str(FAILED/'host'),sha256=sha(p/'host'),
        source_cpp_sha256=sha(p/'host.cpp'),no_recompile=True,abi_bytes=56))
    save(p/'BUILD_COMMANDS.json',commands)
    for label,cmd in commands:
        log=p/(label+'.log')
        assert not log.exists(), 'Build output exists; preserve before rebuild'
        with log.open('w') as f:
            r=subprocess.run(cmd,cwd=p,stdout=f,stderr=subprocess.STDOUT,timeout=170)
        print(json.dumps(dict(build_step=label,exit_code=r.returncode)),flush=True)
        if r.returncode:
            lines=log.read_text(errors='replace').splitlines()
            errors=[x for x in lines if any(s in x.lower() for s in ('error:','fatal','undefined reference','cannot find','unknown argument'))]
            print(json.dumps(dict(bounded_errors=(errors or lines[-6:])[:6])),flush=True)
            raise RuntimeError('Build failed: '+label)
    verify_build(p)

def verify_build(p):
    deps=(p/'kernel.d').read_text()
    for name in ('issue32/contract.h','issue32/kernel.cpp','include/tilexr/comm/sdma/device/batch.h',
                 'include/tilexr/comm/sdma/device/a5.h'):
        assert str(p/name) in deps, 'Missing compiler dependency: '+name
    print(json.dumps(dict(required_compiler_dependencies_verified=True,
        api_header_compiled=str(p/'include/tilexr/comm/sdma/device/api.h') in deps,
        api_header_original_sha256=sha(p/'include/tilexr/comm/sdma/device/api.h'))),flush=True)
    syms=subprocess.run(['readelf','-Ws',str(p/'kernel.bin')],capture_output=True,text=True,check=True).stdout
    (p/'kernel-symbols.log').write_text(syms)
    assert all(re.search(r'\b'+name+r'\b',syms) for name in ('issue32_main','issue32_clock'))
    r=subprocess.run(['ldd',str(p/'host')],capture_output=True,text=True,check=True)
    (p/'build-ldd.log').write_text(r.stdout+r.stderr)
    assert 'not found' not in r.stdout and '/devlib/' not in r.stdout
    assert '/usr/local/Ascend/driver/lib64/driver/libascend_hal.so' in r.stdout
    source=pathlib.Path('/home/ma-user/work/h30059441/code/a5-sdma-3e5db351')
    external=[source/n for n in ('src/comm/sdma/tilexr_sdma_a5_backend.cpp','src/comm/sdma/tilexr_sdma_a5_backend.h',
        'src/comm/sdma/tilexr_sdma_a5_cleanup.h','include/tilexr/comm/args.h','include/tilexr/comm/sdma/a5_types.h')]
    for line in r.stdout.splitlines():
        if any(line.strip().startswith(x+' ') for x in ('libascendcl.so','libruntime.so','libascend_hal.so')):
            external.append(pathlib.Path(line.split('=>',1)[1].split()[0]).resolve())
    external += [RR/n for n in ('kernel.bin','FINAL_RR32_RESULTS.json','FINAL_RR32_PROVENANCE.json')]
    external += [FAILED/n for n in ('host','host.cpp','STOP_FAILURE.json','execution-provenance.json')]
    files=set(json.loads((p/'input-manifest.json').read_text()))|{'warm.bin','kernel.bin','host',
        'BUILD_COMMANDS.json','PLAN.json','input-manifest.json','WARM_PROVENANCE.json','HOST_PROVENANCE.json'}
    files.update(n for n in ('PREPARE_RECOVERY.json','remote.before-finalize.py') if (p/n).is_file())
    save(p/'execution-provenance.json',dict(files={n:sha(p/n) for n in sorted(files)},
        external_inputs={str(f):sha(f) for f in external},hostname=socket.gethostname(),port=31537,device=1))
    print(json.dumps(dict(build_verified=True,no_device_work_launched=True,
        artifact_sha256={n:sha(p/n) for n in ('host','kernel.bin','warm.bin')},
        provenance_sha256=sha(p/'execution-provenance.json'))),flush=True)

def main(config,assets):
    assert socket.gethostname()=='notebook-33892208-cbd5-4420-bc87-7701f7e87bdb'
    p=pathlib.Path(config['directory'])
    assert p.parent==ROOT and p.name.startswith('issue32-') and config['port']==31537
    assert not live(p),'Own process still running'
    os.environ['LD_LIBRARY_PATH']='/usr/local/Ascend/cann-9.2.T550/aarch64-linux/lib64:/usr/local/Ascend/driver/lib64/driver:'+os.environ.get('LD_LIBRARY_PATH','')
    os.environ['PATH']='/usr/local/Ascend/cann-9.2.T550/bin:/usr/local/Ascend/cann-9.2.T550/tools/bisheng_compiler/bin:'+os.environ.get('PATH','')
    phase=config['phase']
    if phase=='finalize':
        data=base64.b64decode(assets['finalize.py']['data'])
        assert hashlib.sha256(data).hexdigest()==assets['finalize.py']['sha256']
        ns={'__name__':'offline_final_audit'}
        exec(compile(data,'finalize.py','exec'),ns)
        ns['finalize'](p,RR,FAILED,live)
        return
    if phase=='analyze_failure':
        data=base64.b64decode(assets['analyze_failure.py']['data'])
        assert hashlib.sha256(data).hexdigest()==assets['analyze_failure.py']['sha256']
        ns={'__name__':'offline_failure_analysis'}
        exec(compile(data,'analyze_failure.py','exec'),ns)
        ns['analyze'](p)
        return
    if phase=='inspect':
        logs={}
        cases=[]
        if p.is_dir():
            for f in sorted(p.glob('*-build.log'))+sorted(p.glob('*-link.log')):
                lines=f.read_text(errors='replace').splitlines()
                errors=[x for x in lines if any(s in x.lower() for s in
                    ('error:','fatal','undefined reference','cannot find','unknown argument'))]
                logs[f.name]=dict(bytes=f.stat().st_size,sha256=sha(f),bounded_errors=(errors or lines[-5:])[:6])
            for f in sorted(p.glob('*.exit.json')):
                receipt=json.loads(f.read_text())
                tag=f.name[:-len('.exit.json')]
                if receipt['exit_code'] or not (p/(tag+'.validated.json')).exists():
                    log=p/(tag+'.log')
                    cases.append(dict(case=tag,receipt=receipt,
                        bounded_log_tail=log.read_text(errors='replace').splitlines()[-8:] if log.exists() else [],
                        retained_files=[x.name for x in sorted(p.glob(tag+'.*'))]))
        print(json.dumps(dict(read_only=True,directory_exists=p.is_dir(),own_live_work=live(p),
            files=[dict(name=f.name,bytes=f.stat().st_size) for f in sorted(p.iterdir()) if f.is_file()] if p.is_dir() else [],
            logs=logs,rr_final_exists=(RR/'FINAL_RR32_RESULTS.json').is_file(),
            rr_verified_records=len(list(RR.glob('*.validated.json'))),
            validated_cases=len(list(p.glob('*.validated.json'))),unvalidated_cases=cases[:8],
            failure=json.loads((p/'STOP_FAILURE.json').read_text()) if (p/'STOP_FAILURE.json').exists() else None),ensure_ascii=True),flush=True)
        return
    if phase=='prepare':
        assert not p.exists(),'Existing directory: do not replay prepare'
        assert not live(RR)
        assert not live(FAILED) and (FAILED/'STOP_FAILURE.json').is_file()
        assert p.name=='issue32-31537-13407b46', 'Revised source requires independent directory'
        assert sha(RR/'FINAL_RR32_RESULTS.json')=='5206b73e1718c7f67cf9a415c5404da67487e49331b4e0da39113357c55a5536'
        assert len(list(RR.glob('*.validated.json')))==16
        assert sha(RR/'kernel.bin')=='3b7bd0e079a1b6f410e1a8bb2dd3f3964da0a25332094019c066255082b15bb7'
        for name,h in EXPECTED.items():
            assert assets[name]['sha256']==h
            assert hashlib.sha256(base64.b64decode(assets[name]['data'])).hexdigest()==h
        p.mkdir()
        for name,item in assets.items():
            rel=pathlib.PurePosixPath(name)
            assert not rel.is_absolute() and '..' not in rel.parts
            data=base64.b64decode(item['data'])
            assert hashlib.sha256(data).hexdigest()==item['sha256']
            dest=p/name; dest.parent.mkdir(parents=True,exist_ok=True); dest.write_bytes(data)
        save(p/'input-manifest.json',{n:a['sha256'] for n,a in assets.items()})
        shutil.copy2(RR/'kernel.bin',p/'warm.bin')
        save(p/'WARM_PROVENANCE.json',dict(source=str(RR/'kernel.bin'),sha256=sha(p/'warm.bin'),
             source_final_results_sha256=sha(RR/'FINAL_RR32_RESULTS.json'),registered_entry='rr32_warm',no_recompile=True))
        save(p/'PLAN.json',dict(device=1,port=31537,channels=32,stride=4096,window=2,
            mode='D2D HBM-to-HBM only',configurations=15,unique_cases=60,repetitions=2,
            diag_pair_order=[[0,1],[1,0]],fresh_process_and_queues_each_case=True,
            warm_workers=1,warm_all_channels=True,source_files=EXPECTED,
            first_packet_retained=True,calibration='six event/SYS_CNT paired observations; fit with intercept',
            S1=dict(workers=[1,4,8,16,32],size=512,sqes_count=[[1,1],[128,1600]]),
            S2=dict(workers=32,size=512,count=1600,sqes=[1,16,32,64,128]),
            S3=dict(workers=32,size=1024,count=1600,sqes=128),
            physical_inflight_not_measured=True,no_production_source_changes=True,sro_dro_unchanged=True))
        build(p)
        return
    assert p.is_dir() and all(sha(p/n)==h for n,h in EXPECTED.items())
    if phase=='finalize_prepare':
        assert not list(p.glob('*.command.json')) and not list(p.glob('*.exit.json')), 'Device work already started'
        assert not (p/'execution-provenance.json').exists(), 'Preparation already finalized'
        manifest=json.loads((p/'input-manifest.json').read_text())
        assert all(sha(p/n)==h for n,h in manifest.items()), 'Deployed asset changed'
        before={n:sha(p/n) for n in ('host','kernel.bin','warm.bin','kernel.o','clock.o')}
        assert (p/'host-build.log').is_file() and (p/'clock-build.log').is_file()
        backup=p/'remote.before-finalize.py'
        assert not backup.exists()
        shutil.copy2(p/'remote.py',backup)
        for name in ('remote.py','README.md'):
            data=base64.b64decode(assets[name]['data'])
            assert hashlib.sha256(data).hexdigest()==assets[name]['sha256']
            (p/name).write_bytes(data)
            manifest[name]=assets[name]['sha256']
        save(p/'input-manifest.json',manifest)
        save(p/'PREPARE_RECOVERY.json',dict(reason='Unused api.h was incorrectly required in main-kernel dependency list',
            before_artifact_sha256=before,previous_remote_sha256=sha(backup),no_recompile=True,no_device_work_launched=True))
        verify_build(p)
        assert all(sha(p/n)==h for n,h in before.items())
        print(json.dumps(dict(prepare_recovered=True,no_recompile=True,artifact_sha256_unchanged=before)),flush=True)
        return
    if phase=='status':
        print(json.dumps(dict(live=live(p),validated_cases=len(list(p.glob('*.validated.json'))),
            wait_state=json.loads((p/'wait-state.json').read_text()) if (p/'wait-state.json').exists() else None,
            failure=json.loads((p/'STOP_FAILURE.json').read_text()) if (p/'STOP_FAILURE.json').exists() else None)),flush=True)
        return
    assert phase in ('CAL','FIRST','S1','S2','S3')
    if config.get('wait') and (p/'wait-state.json').exists():
        a=json.loads((p/'wait-state.json').read_text()); assert a['stage']==phase
        deadline=a['next_check_epoch']; assert deadline-time.time()<=305
        print(json.dumps(dict(waiting_until=deadline,stage=phase)),flush=True)
        while time.time()<deadline:
            time.sleep(min(30,max(0,deadline-time.time())))
    r=subprocess.run([sys.executable,str(p/'runner.py'),phase],cwd=p,timeout=900)
    print(json.dumps(dict(runner_rc=r.returncode,stage=phase)),flush=True)
    assert r.returncode==0,'Stage failed; later work stopped'

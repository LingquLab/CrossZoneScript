"""Independent ablation build, provenance, serialized device execution and recovery."""
import base64
import hashlib
import json
import os
import pathlib
import re
import shlex
import shutil
import socket
import subprocess
import struct
import sys
import time
import traceback
import importlib.util
import statistics

ROOT=pathlib.Path('/home/ma-user/work/h30059441/runs/a5-sdma-smallpacket-20261221')
P=ROOT/'ablation-512b-31537-29efe5e8'
OLD=ROOT/'ablation-512b-31537-6f215dc4'
PROFILE=ROOT/'msprof-512b-20261224/P1-31537'
CANN=pathlib.Path('/usr/local/Ascend/cann-9.2.T550')
MANIFEST='tests/sdma/benchmark/issue32_ablation/SHA256SUMS'
MANIFEST_SHA='e7f521a057ea8ee29dd552f2ff22b040bfec0bbdfc60413cdcfa23b35beb6a9d'


def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def load(p):return json.loads(p.read_text())
def save(p,a):p.write_text(json.dumps(a,indent=2,ensure_ascii=True)+'\n')


def live():
    rows=[]
    for proc in pathlib.Path('/proc').iterdir():
        if not proc.name.isdigit():continue
        try:
            cmd=(proc/'cmdline').read_bytes().decode(errors='replace').replace('\0',' ')
            cwd=(proc/'cwd').resolve()
            owned=any(cwd==d or d in cwd.parents for d in (P,PROFILE,OLD))
            if owned and ('msprof' in cmd or '/host ' in cmd or 'runner.py' in cmd):rows.append(dict(pid=int(proc.name),command=cmd[:200]))
        except OSError:pass
    return rows


def failure(config):
    a=dict(phase=config['phase'],error=traceback.format_exc(limit=4),later_steps_stopped=True)
    if P.exists():save(P/('FAILURE-'+str(time.time_ns())+'.json'),a)
    print(json.dumps(a,ensure_ascii=True),flush=True)


def gate(assets):
    ns={};exec(compile(base64.b64decode(assets['gate.py']['data']),'gate.py','exec'),ns)
    r=subprocess.run(['npu-smi','info'],capture_output=True,timeout=25)
    g=ns['inventory'](r.stdout.decode(errors='replace'),r.returncode)
    # Keep pre-build evidence in a separate sibling file so the build directory
    # is created only after the idle gate succeeds.
    name=ROOT/('ablation-512b-r2-build-gate-%d'%time.time_ns())
    pathlib.Path(str(name)+'.stdout.log').write_bytes(r.stdout)
    pathlib.Path(str(name)+'.stderr.log').write_bytes(r.stderr)
    g.update(stdout_sha256=hashlib.sha256(r.stdout).hexdigest(),stderr_sha256=hashlib.sha256(r.stderr).hexdigest(),
        queried_epoch=time.time(),port=31537,device=1)
    save(pathlib.Path(str(name)+'.json'),g)
    print(json.dumps(dict(gate_snapshot=str(name)+'.json',selected_state=g['selected_state'],
        idle_devices=g['idle_devices'],process_counts=[len(x['processes']) for x in g['cards']])),flush=True)
    if g['selected_state']!='idle':
        wait=ROOT/'ablation-512b-r2-build-wait.json'
        save(wait,dict(next_check_epoch=time.time()+300,no_compile_or_device_work_launched=True))
        return None
    return str(name)+'.json'


def command(label,argv,timeout=180):
    path=P/(label+'.log');assert not path.exists(),'Preserve prior build outputs before recovery'
    with path.open('w') as f:r=subprocess.run(argv,cwd=P,stdout=f,stderr=subprocess.STDOUT,timeout=timeout)
    save(P/(label+'.receipt.json'),dict(argv=argv,exit_code=r.returncode,log_sha256=sha(path)))
    print(json.dumps(dict(build_step=label,exit_code=r.returncode)),flush=True)
    if r.returncode:
        lines=path.read_text(errors='replace').splitlines()
        selected=[s for s in lines if re.search('error:|fatal|undefined reference|cannot find|unknown argument',s,re.I)]
        print(json.dumps(dict(bounded_errors=(selected or lines[-6:])[:6])),flush=True)
        raise RuntimeError('Build step failed: '+label)


def build():
    old=ROOT/'batch-sweep-200k'
    original=dict((label,[v.replace(str(old),str(P)) for v in argv]) for label,argv in load(old/'BUILD_COMMANDS.json'))
    includes=[v for v in original['kernel-build'] if v.startswith('-I')]
    flags=[original['kernel-build'][0],'-xcce','--cce-aicore-only','--cce-aicore-arch=dav-c310-vec',
        '-DCATLASS_ARCH=3510','-O2','-std=gnu++17','-mllvm','-cce-aicore-stack-size=0x8000',
        '-mllvm','-cce-aicore-function-stack-size=0x8000','-mllvm','-cce-aicore-dcci-insert-for-scalar=false',
        '-DTILEXR_HAVE_PTO_SDMA=1','-I'+str(P/'include'),*includes]
    commands=[]
    for stem,source in (('kernel','tests/sdma/benchmark/issue32_ablation/kernel.cpp'),
        ('warm','tests/sdma/benchmark/issue32_ablation/warm.cpp'),('clock','clock.cpp')):
        commands.append((stem+'-build',flags+['-MMD','-MF',str(P/(stem+'.d')),'-c',str(P/source),'-o',str(P/(stem+'.o'))]))
    for stem in ('kernel','warm'):
        argv=[v.replace(str(P/'kernel.o'),str(P/(stem+'.o'))).replace(str(P/'kernel.bin'),str(P/(stem+'.bin')))
              for v in original['kernel-link']]
        if stem=='kernel':argv.insert(argv.index(str(P/'kernel.o'))+1,str(P/'clock.o'))
        commands.append((stem+'-link',argv))
    host=original['host-build']
    host[1:1]=['-I'+str(P/'include'),'-I'+str(P/'tests/sdma/benchmark')]
    # Keep the supported original Host link/backend flags, explicitly use C++14.
    host=[v for v in host if not v.startswith('-std=')];host.insert(1,'-std=c++14')
    commands.append(('host-build',host))
    save(P/'BUILD_COMMANDS.json',commands)
    for label,argv in commands:command(label,argv)
    verify_build()


def verify_build():
    old=ROOT/'batch-sweep-200k';host=dict(load(P/'BUILD_COMMANDS.json'))['host-build']
    checker=P/'tests/sdma/benchmark/issue32_ablation/check_elf.py'
    check_command=[sys.executable,'-B',str(checker),str(P/'kernel.bin')]
    if not (P/'final-elf-check.receipt.json').exists():command('final-elf-check',check_command,60)
    assert load(P/'final-elf-check.receipt.json')['exit_code']==0
    elf=load(P/'final-elf-check.log')
    assert elf['sha256']==sha(P/'kernel.bin') and elf['args']==[32,56,16]
    assert elf['required_launch_dynamic_bytes']==0 and elf['limit']==262144
    assert elf['ub_bytes']['ablation_prepare']==0 and 65536<=elf['ub_bytes']['ablation_main']<=262144
    save(P/'FINAL_ELF_CHECK.json',dict(elf,loaded_binary=str(P/'kernel.bin'),
        checker_sha256=sha(checker),main_mode_offset=52,launch_sm_desc_is_null=True))
    sections=subprocess.run(['readelf','-SW',str(P/'kernel.bin')],capture_output=True,text=True,check=True).stdout
    (P/'kernel-sections.log').write_text(sections)
    if not (P/'old-elf-negative-control.receipt.json').exists():
        assert sha(OLD/'kernel.bin')=='bd909dfd20cff0316670fe7063d2172367259e74bc41ebe7112f2edaa6e8d904'
        r=subprocess.run([sys.executable,'-B',str(checker),str(OLD/'kernel.bin')],capture_output=True,text=True,timeout=60)
        (P/'old-elf-negative-control.log').write_text(r.stdout+r.stderr)
        save(P/'old-elf-negative-control.receipt.json',dict(exit_code=r.returncode,old_binary_sha256=sha(OLD/'kernel.bin')))
    assert load(P/'old-elf-negative-control.receipt.json')['exit_code']!=0
    assert '328256 > 262144' in (P/'old-elf-negative-control.log').read_text()
    for stem,names in (('kernel',('ablation_main','ablation_prepare','issue32_clock')),('warm',('ablation_warm',))):
        r=subprocess.run(['readelf','-Ws',str(P/(stem+'.bin'))],capture_output=True,text=True,check=True)
        (P/(stem+'-symbols.log')).write_text(r.stdout)
        assert all(re.search(r'\b'+name+r'\b',r.stdout) for name in names)
    def dependencies(stem):
        text=(P/(stem+'.d')).read_text().replace('\\\n',' ')
        return {str(pathlib.Path(x).resolve()) for x in shlex.split(text)[1:]}
    deps=dependencies('kernel');warmdeps=dependencies('warm')
    for name in ('tests/sdma/benchmark/issue32_ablation/ablation.h','tests/sdma/benchmark/issue32/contract.h',
        'include/tilexr/comm/sdma/device/batch.h','include/tilexr/comm/sdma/device/a5.h'):
        assert str(P/name) in deps,name
    assert str(P/'include/tilexr/comm/sdma/device/api.h') in warmdeps
    r=subprocess.run(['ldd',str(P/'host')],capture_output=True,text=True,check=True)
    lddtext=r.stdout
    (P/'build-ldd.log').write_text(r.stdout+r.stderr)
    assert 'not found' not in r.stdout and '/devlib/' not in r.stdout
    assert '/usr/local/Ascend/driver/lib64/driver/libascend_hal.so' in r.stdout
    # Preserve complete tool disassembly for comparison of instantiated B0/A2 paths.
    disassembly=None
    for tool in (CANN/'tools/bisheng_compiler/bin/llvm-objdump',CANN/'compiler/ccec_compiler/bin/llvm-objdump'):
        if tool.is_file():
            r=subprocess.run([str(tool),'-d','--demangle',str(P/'kernel.bin')],capture_output=True,text=True,timeout=60)
            (P/'kernel-disassembly.log').write_text(r.stdout+r.stderr)
            if r.returncode==0:disassembly=str(tool);break
    if not disassembly:
        tool=shutil.which('llvm-objdump')
        assert tool,'Required A2/B0 disassembler is unavailable'
        command('kernel-disassembly',[tool,'-d','--demangle',str(P/'kernel.bin')],60);disassembly=tool
    external={str(old/'BUILD_COMMANDS.json'):sha(old/'BUILD_COMMANDS.json')}
    for arg in host:
        candidate=pathlib.Path(arg)
        if candidate.is_absolute() and candidate.is_file() and P not in candidate.parents:external[str(candidate)]=sha(candidate)
    source=pathlib.Path('/home/ma-user/work/h30059441/code/a5-sdma-3e5db351')
    for name in ('src/comm/sdma/tilexr_sdma_a5_backend.h','src/comm/sdma/tilexr_sdma_a5_cleanup.h'):
        external[str(source/name)]=sha(source/name)
    for line in lddtext.splitlines():
        if '=>' in line:
            candidate=pathlib.Path(line.split('=>',1)[1].split()[0])
            if candidate.is_file():external[str(candidate.resolve())]=sha(candidate.resolve())
    files=set(load(P/'input-manifest.json'))|{'host','kernel.bin','warm.bin','BUILD_COMMANDS.json','PLAN.json',
        'FINAL_ELF_CHECK.json','final-elf-check.log','final-elf-check.receipt.json','kernel-sections.log',
        'kernel-symbols.log','warm-symbols.log','old-elf-negative-control.log','old-elf-negative-control.receipt.json'}
    save(P/'execution-provenance.json',dict(files={n:sha(P/n) for n in sorted(files)},external_inputs=external,
        port=31537,device=1,hostname=socket.gethostname(),main_abi_bytes=56,mode_offset=52,prepare_abi_bytes=32,
        disassembler=disassembly,profiling_completed_sha256=sha(PROFILE/'FINAL_PROFILING_RESULTS.json')))
    print(json.dumps(dict(build_complete=True,no_device_work_launched=True,
        final_loaded_elf_check=elf,old_failed_elf_rejected=True,
        artifact_sha256={n:sha(P/n) for n in ('host','kernel.bin','warm.bin')},archive_directory=str(P))),flush=True)


def offline_audit(detail=False):
    proof=load(P/'execution-provenance.json')
    assert all(sha(P/n)==h for n,h in proof['files'].items())
    text=(P/'kernel-disassembly.log').read_text(errors='replace')
    functions=[];current=None
    for line in text.splitlines():
        m=re.match(r'^([0-9a-fA-F]+) <(.+)>:$',line)
        if m:
            current=dict(symbol=m.group(2),address=m.group(1),instructions=0,mnemonics={})
            functions.append(current)
        elif current:
            m=re.match(r'^\s*[0-9a-fA-F]+:\s+(?:(?:[0-9a-fA-F]{8}|[0-9a-fA-F]{2})\s+)+([A-Za-z_][\w.]*)',line)
            if m:
                current['instructions']+=1;k=m.group(1).lower()
                current['mnemonics'][k]=current['mnemonics'].get(k,0)+1
    # Report static paths only when the compiler preserved separately named bodies.
    selected=[f for f in functions if 'issue32::Run<' in f['symbol'] or 'issue32::Post<' in f['symbol']]
    sides={}
    for mode in (0,2):
        matched=[f for f in selected if re.search(r'<false,\s*\(issue32::Mode\)'+str(mode)+r'>',f['symbol'])]
        sides[str(mode)]=matched
    sections=subprocess.run(['readelf','-SW',str(P/'kernel.bin')],capture_output=True,text=True,check=True).stdout
    (P/'kernel-sections.log').write_text(sections)
    metadata_sections=[]
    for line in sections.splitlines():
        m=re.search(r'\]\s+(\S+)',line)
        if m and re.search(r'meta|resource|stack|kernel',m.group(1),re.I):
            name=m.group(1);metadata_sections.append(name)
            r=subprocess.run(['readelf','-x',name,str(P/'kernel.bin')],capture_output=True,text=True,timeout=30)
            (P/('metadata-'+re.sub(r'[^\w.-]','_',name)+'.log')).write_text(r.stdout+r.stderr)
    build_logs={}
    for f in sorted(P.glob('*-build.log')):
        lines=f.read_text(errors='replace').splitlines()
        build_logs[f.name]=[s[:400] for s in lines if re.search(r'warn|stack|ub |buffer|resource',s,re.I)][:6]
    a=dict(read_only=True,no_device_work_launched=True,disassembly_sha256=sha(P/'kernel-disassembly.log'),
        retained_function_count=len(functions),separate_B0_A2_bodies=sides,
        function_names=[f['symbol'][:200] for f in functions[:20]],
        static_counts_do_not_prove_barrier_minimality=True,
        compiler_equivalence_not_claimed_from_static_counts=True,
        metadata_sections=metadata_sections,build_warnings=build_logs,
        stack_flags=[v for label,argv in load(P/'BUILD_COMMANDS.json') if label=='kernel-build' for v in argv if 'stack-size' in v],
        M1_primary_UB_bytes_at_8_workers=65536,UB_value_origin='Delivered source allocation formula; metadata dumps retained separately')
    if detail:
        lines=text.splitlines();index=next(i for i,s in enumerate(lines) if '<ablation_main$local>:' in s)
        a['main_entry_excerpt']=lines[index+1:index+9]
        a['counter_instruction_count']=sum(bool(re.search(r'sys.?cnt',s,re.I)) for s in lines)
    save(P/'OFFLINE_BINARY_AUDIT.json',a)
    print(json.dumps(a,ensure_ascii=True),flush=True)


def analyze_failure():
    assert not live()
    stop=load(P/'STOP_FAILURE.json');tag=stop['case']
    assert tag=='m0-w32-b512-s1-n1-d0-r1' and stop['exit_code']==20
    receipt=load(P/(tag+'.exit.json'));command_data=load(P/(tag+'.command.json'))
    gate_data=load(P/command_data['gate']);end=receipt['finished_epoch'];begin=gate_data['query_started_epoch']
    warm=(P/(tag+'.warm.raw')).read_bytes();assert len(warm)==2048
    warm_row=dict(zip('start end filled drain status begin count worker posted retired peak reserved'.split(),struct.unpack('<4Q8I',warm[:64])))
    assert warm_row['status']==0 and warm_row['count']==32 and warm_row['start']<warm_row['end']
    assert warm[64:]==b'\xff'*1984
    before=(P/(tag+'.before.workspace.raw')).read_bytes()
    assert before==(P/(tag+'.afterwarm.workspace.raw')).read_bytes()
    arena=(P/(tag+'.frozen-arena.raw')).read_bytes();assert len(arena)==3313664 and not any(arena)
    commands=list(P.glob('m*.command.json'));assert len(commands)==1
    assert not list(P.glob('m*.validated.json')) and not (P/(tag+'.all-results.raw')).exists()
    assert sha(P/MANIFEST)==MANIFEST_SHA
    for line in (P/MANIFEST).read_text().splitlines():
        h,name=line.split(maxsplit=1);assert sha(P/name)==h
    runtime=[];candidates=[]
    for root in (pathlib.Path.home()/'ascend/log',pathlib.Path.home()/'.ascend/log'):
        if not root.exists():continue
        for here,dirs,names in os.walk(root):
            if len(pathlib.Path(here).relative_to(root).parts)>=5:dirs[:]=[]
            for name in names:
                f=pathlib.Path(here)/name
                try:
                    stat=f.stat()
                    if stat.st_uid!=os.getuid() or not begin-10<=stat.st_mtime<=end+30 or stat.st_size>8*1024*1024:continue
                    if not re.search(r'plog|runtime|device',name,re.I):continue
                    candidates.append(str(f))
                    for line in f.read_text(errors='replace').splitlines():
                        if re.search(r'ablation|107000|ub.*size|stack.*size|kernel.*size|rtKernelLaunch|exceed|invalid',line,re.I):
                            if len(runtime)<16:runtime.append(dict(file=str(f),line=line[:700]))
                except OSError:pass
    save(P/'TASK_RUNTIME_ERROR_EXCERPTS.json',dict(window_epoch=[begin,end],candidate_logs=candidates[:20],excerpts=runtime))
    metadata={f.name:f.read_text(errors='replace').splitlines()[:8] for f in P.glob('metadata-*.log')}
    a=dict(status='HARD_BLOCKED',complete=False,validated_cases=0,attempted_cases=1,unlaunched_cases=39,
        failed_case=tag,first_failed_boundary='rtKernelLaunchWithFlagV2(main) returned 107000; warm completed and validated',
        device_main_execution_not_confirmed=True,warm_sample=warm_row,warm_workspace_unchanged=True,
        full_arena_zero_before_main=True,full_delivery_manifest_unchanged=True,
        host_main_abi_bytes=56,mode_offset=52,prepare_abi_bytes=32,
        launch_argv=command_data['argv'],gate_selected_state=gate_data['selected_state'],
        calibration=load(P/'CLOCK_CALIBRATION.json'),
        metadata_dumps=metadata,kernel_build_log=(P/'kernel-build.log').read_text(errors='replace').splitlines()[:8],
        runtime_excerpts=runtime,root_cause_not_inferred_from_numeric_code_alone=True,
        binaries={n:sha(P/n) for n in ('host','kernel.bin','warm.bin')},live=[],stop_sha256=sha(P/'STOP_FAILURE.json'),
        profiling_results_sha256=sha(PROFILE/'FINAL_PROFILING_RESULTS.json'))
    save(P/'BLOCKED_ABLATION_RESULTS.json',a)
    files={str(f.relative_to(P)):sha(f) for f in sorted(P.rglob('*')) if f.is_file() and f.name!='BLOCKED_ABLATION_PROVENANCE.json'}
    save(P/'BLOCKED_ABLATION_PROVENANCE.json',dict(artifacts=files))
    a['calibration']={k:a['calibration'][k] for k in ('empirical_ns_per_tick','event_intercept_ns','r_squared')}
    a['archive_directory']=str(P)
    a['archive_sha256']={n:sha(P/n) for n in ('BLOCKED_ABLATION_RESULTS.json','BLOCKED_ABLATION_PROVENANCE.json','CLOCK_CALIBRATION.json','TASK_RUNTIME_ERROR_EXCERPTS.json')}
    print(json.dumps(a,ensure_ascii=True),flush=True)


def wait_finalize():
    deadline=time.time()+240
    while live() and time.time()<deadline:time.sleep(10)
    if live():
        print(json.dumps(dict(state='EXISTING_RUNNER_STILL_ACTIVE',live=live(),no_replay=True)),flush=True)
        return
    assert not (P/'STOP_FAILURE.json').exists(),'Matrix failure latched; inspect without replay'
    final=load(P/'FINAL_ABLATION_RESULTS.json');assert final['complete'] and final['unique_cases']==40
    sys.path.insert(0,str(P))
    spec=importlib.util.spec_from_file_location('ablation_seal_runner',P/'runner.py')
    runner=importlib.util.module_from_spec(spec);spec.loader.exec_module(runner)
    runner.proof();report=runner.module();ns=final['calibration']['empirical_ns_per_tick']
    recomputed=report.summarize(P/'validated',ns,2)
    assert all(recomputed[k]==final[k] for k in ('runs','ratio8to32','ns_per_tick','repeats'))
    commands=list(P.glob('m*.command.json'));validated=list(P.glob('m*.validated.json'))
    assert len(commands)==len(validated)==40 and len(list((P/'validated').glob('*.bin')))==40
    results=[]
    for f in sorted(validated):
        a=load(f);tag=a['case'];c=load(P/(tag+'.command.json'))
        assert load(P/(tag+'.exit.json'))['exit_code']==0
        assert c['execution_files']==load(P/'execution-provenance.json')['files']
        assert load(P/c['gate'])['selected_state']=='idle'
        assert a['gate_sha256']==sha(P/c['gate'])
        for suffix,h in a['evidence_sha256'].items():assert sha(P/(tag+'.'+suffix))==h,tag+'.'+suffix
        assert all(a[k] is True for k in ('correct','all_checks_passed','cleanup_passed','frozen_suffix_unchanged','prepare_gate_passed_before_main'))
        raw=(P/(tag+'.all-results.raw')).read_bytes();active=(P/(tag+'.bin')).read_bytes();w=a['workers']
        assert len(raw)==8192 and active==raw[:w*256] and raw[w*256:]==b'\xff'*(8192-w*256)
        assert (P/'validated'/(tag+'.bin')).read_bytes()==active
        frozen=(P/(tag+'.frozen-arena.raw')).read_bytes();end=(P/(tag+'.final-arena.raw')).read_bytes()
        assert len(frozen)==len(end)==3313664 and frozen[8192:]==end[8192:]
        assert (P/(tag+'.before.workspace.raw')).read_bytes()==(P/(tag+'.afterwarm.workspace.raw')).read_bytes()
        if a['mode'] in (3,6):
            assert a['prepared'] and a['prepare_event_ms']>0
            assert (P/(tag+'.before.workspace.raw')).read_bytes()==(P/(tag+'.afterprep.workspace.raw')).read_bytes()
        else:assert not a['prepared'] and a['prepare_event_ms']==0 and not any(frozen)
        results.append(a)
    first=load(P/'FIRST_RESULTS.json')
    assert first['case']=='m0-w32-b512-s1-n1-d0-r1' and first['first_case_counted_once']
    assert sum(f.name==first['case']+'.command.json' for f in commands)==1
    for line in (P/MANIFEST).read_text().splitlines():
        h,name=line.split(maxsplit=1);assert sha(P/name)==h
    elf=load(P/'FINAL_ELF_CHECK.json');assert elf['sha256']==sha(P/'kernel.bin')
    assert sha(OLD/'BLOCKED_ABLATION_PROVENANCE.json')=='0a1dc1a7250d8e29ca51f4ef168ac4ebc379c02f64d6b5d9657290008cfa5ba7'
    for name,h in load(OLD/'BLOCKED_ABLATION_PROVENANCE.json')['artifacts'].items():assert sha(OLD/name)==h,name
    summary={}
    for key,group in final['runs'].items():
        mode=report.names.index(key.split('/')[0]);workers=int(key.split('/')[1]);events={}
        for diag in (0,1):
            rows=[a for a in results if a['mode']==mode and a['workers']==workers and a['diag']==diag]
            assert len(rows)==2
            events['off' if diag==0 else 'on']={}
            for k in ('warm_event_ms','prepare_event_ms','main_event_ms','inclusive_event_ms','first_use_wall_ms_including_validation_cleanup'):
                values=[a[k] for a in rows];events['off' if diag==0 else 'on'][k]=[statistics.median(values),min(values),max(values)]
        summary[key]=dict(off=group['off'],on=group['on'],perturb_pct=group['perturb_pct'],
            vs_baseline_pct=group['vs_baseline_pct'],events=events)
    audit=dict(complete=True,unique_cases=40,first_B0_counted_once=True,all_evidence_hashes_revalidated=True,
        final_loaded_elf_check=elf,summary=summary,ratio8to32=final['ratio8to32'],
        calibration={k:final['calibration'][k] for k in ('empirical_ns_per_tick','event_intercept_ns','r_squared','fit_residual_ns')},
        old_failed_directory_untouched=True,old_main_elf_sha256=sha(OLD/'kernel.bin'),live=[],
        A3_scope=final['A3_scope'],M2_build_scope=final['M2_build_scope'])
    binary_audit=P/'OFFLINE_BINARY_AUDIT.json'
    if binary_audit.exists():
        b=load(binary_audit)
        audit['binary_review']=dict(sha256=sha(binary_audit),disassembly_sha256=b['disassembly_sha256'],
            retained_function_count=b['retained_function_count'],separate_B0_A2_bodies=b['separate_B0_A2_bodies'],
            compiler_equivalence_not_claimed=True,stack_flags=b['stack_flags'])
    save(P/'FINAL_ABLATION_AUDIT.json',audit)
    files={str(f.relative_to(P)):sha(f) for f in sorted(P.rglob('*')) if f.is_file() and f.name!='FINAL_ABLATION_SEALED_PROVENANCE.json'}
    save(P/'FINAL_ABLATION_SEALED_PROVENANCE.json',dict(artifacts=files,
        sealed_after_runner_exit=True,reason='Include the closed runner log after its final output; preserve the original in-run provenance'))
    audit.update(archive_directory=str(P),archive_sha256={n:sha(P/n) for n in
        ('FINAL_ABLATION_RESULTS.json','FINAL_ABLATION_AUDIT.json','FINAL_ABLATION_SEALED_PROVENANCE.json','CLOCK_CALIBRATION.json','FINAL_ELF_CHECK.json')})
    exported=dict(audit)
    exported['summary']={}
    for key,group in summary.items():
        item=dict(group)
        item['off']={k:group['off'][k] for k in ('wave','core_first_us','core_issue_us','core_e2e_us','e2e','per_data','per_sqe','mpps','issueSpans','wait','markerSpans','full')}
        item['on']={k:group['on'][k] for k in ('wave','e2e','issueSpans','build','sqWrite','barriers','doorbell','total_data','per_data','mpps','first_db','min_db','max_db')}
        exported['summary'][key]=item
    encoded=json.dumps(exported,ensure_ascii=True);assert len(encoded.encode())<58000
    print(encoded,flush=True)


def main(config,assets):
    assert config['port']==31537 and socket.gethostname()=='notebook-33892208-cbd5-4420-bc87-7701f7e87bdb'
    os.environ['LD_LIBRARY_PATH']=str(CANN/'aarch64-linux/lib64')+':/usr/local/Ascend/driver/lib64/driver:'+os.environ.get('LD_LIBRARY_PATH','')
    os.environ['PATH']=str(CANN/'bin')+':'+str(CANN/'tools/bisheng_compiler/bin')+':'+os.environ.get('PATH','')
    phase=config['phase']
    if phase=='review_finalize':
        assert not live()
        offline_audit(detail=True);wait_finalize();return
    if phase=='wait_finalize':wait_finalize();return
    if phase=='analyze_failure':analyze_failure();return
    if config.get('offline_audit'):offline_audit(config.get('disassembly_detail',False))
    if phase=='inspect':
        logs=[]
        if P.exists():
            for f in sorted(P.glob('*.log')):
                lines=f.read_text(errors='replace').splitlines()
                errors=[s for s in lines if re.search('error:|fatal|undefined reference|cannot find|FAILED|STOP',s,re.I)]
                if errors:logs.append(dict(name=f.name,errors=errors[:6]))
        stop=load(P/'STOP_FAILURE.json') if (P/'STOP_FAILURE.json').exists() else None
        receipts=sorted(P.glob('m*.exit.json'),key=lambda f:f.stat().st_mtime)
        last=receipts[-1].name[:-len('.exit.json')] if receipts else ''
        wanted=stop.get('case',last) if stop else last
        chosen=[f for f in sorted(P.iterdir()) if f.is_file() and
            (f.name.startswith(wanted+'.') if wanted else not f.name.startswith('m'))] if P.exists() else []
        print(json.dumps(dict(read_only=True,live=live(),directory_exists=P.exists(),logs=logs,
            failures=[load(f) for f in sorted(P.glob('FAILURE-*.json'))][-2:],
            stop=stop,benchmark_commands=len(list(P.glob('m*.command.json'))),validated_cases=len(list(P.glob('m*.validated.json'))),
            latest_case=wanted,latest_receipt=load(receipts[-1]) if receipts else None,
            latest_result=load(P/(wanted+'.result.json')) if (P/(wanted+'.result.json')).exists() else None,
            files=[dict(name=f.name,bytes=f.stat().st_size) for f in chosen])),flush=True)
        return
    assert load(PROFILE/'FINAL_PROFILING_RESULTS.json')['complete']
    assert sha(PROFILE/'FINAL_PROFILING_RESULTS.json')=='959b91156c0dc8f10faae2509b702bab18778c5ccd8e0dcb35a5179ed5a6286b'
    assert not live(),'Profiling/application still running; no overlap allowed'
    if phase=='finalize_prepare':
        assert P.exists() and not (P/'execution-provenance.json').exists()
        assert not list(P.glob('clock-t*.command.json')) and not list(P.glob('m*.command.json'))
        manifest=load(P/'input-manifest.json');assert all(sha(P/n)==h for n,h in manifest.items())
        for step in ('frozen-manifest-check','kernel-build','warm-build','clock-build','kernel-link','warm-link','host-build'):
            assert load(P/(step+'.receipt.json'))['exit_code']==0,step
        before={n:sha(P/n) for n in ('host','kernel.bin','warm.bin')}
        backup=P/'prepare-recovery-remote.py';assert not backup.exists()
        backup.write_bytes(base64.b64decode(assets['remote.py']['data']))
        manifest[backup.name]=sha(backup);save(P/'input-manifest.json',manifest)
        save(P/'PREPARE_RECOVERY.json',dict(reason='Normalize compiler dependency paths containing sibling-directory references',
            no_recompile=True,no_device_work_launched=True,binaries_before=before,executed_recovery_source_sha256=sha(backup)))
        verify_build()
        assert all(sha(P/n)==h for n,h in before.items())
        return
    if phase=='prepare':
        assert not P.exists(),'Existing directory: inspect build effects before recovery'
        wait=ROOT/'ablation-512b-r2-build-wait.json'
        if config.get('wait') and wait.exists():
            deadline=load(wait)['next_check_epoch'];assert deadline-time.time()<=305
            while time.time()<deadline:time.sleep(min(30,max(0,deadline-time.time())))
        snapshot=gate(assets)
        if snapshot is None:return
        P.mkdir()
        for name,item in assets.items():
            rel=pathlib.PurePosixPath(name);assert not rel.is_absolute() and '..' not in rel.parts
            data=base64.b64decode(item['data']);assert hashlib.sha256(data).hexdigest()==item['sha256']
            f=P/name;f.parent.mkdir(parents=True,exist_ok=True);f.write_bytes(data)
        assert sha(P/MANIFEST)==MANIFEST_SHA
        command('frozen-manifest-check',['sha256sum','-c',MANIFEST])
        save(P/'input-manifest.json',{n:item['sha256'] for n,item in assets.items()})
        save(P/'PLAN.json',dict(configurations=10,unique_cases=40,diag_pair_order=[[0,1],[1,0]],
            repetition2_reverses_configuration_order=True,device=1,port=31537,bytes=512,channels=32,
            warm_workers=1,warm_pages=True,prepare_workers=32,arena_bytes=3313664,main_abi_bytes=56,
            same_binary_B0_remeasured=True,no_production_edits=True,sro_dro_unchanged=True,
            no_ablation_device_launch_before_msprof_complete=True,prebuild_gate=snapshot))
        build();return
    assert phase in ('CAL','FIRST','MATRIX') and P.exists()
    attempts=config.get('idle_attempts',1);assert 1<=attempts<=3
    for attempt in range(attempts):
        if config.get('wait') and (P/'wait-state.json').exists():
            deadline=load(P/'wait-state.json')['next_check_epoch'];assert deadline-time.time()<=305
            while time.time()<deadline:time.sleep(min(30,max(0,deadline-time.time())))
        log=P/('runner-'+phase+'-'+str(time.time_ns())+'.log')
        with log.open('w') as output:
            r=subprocess.run([sys.executable,'-B',str(P/'runner.py'),phase],cwd=P,stdout=output,stderr=subprocess.STDOUT,timeout=900)
        save(pathlib.Path(str(log)+'.receipt.json'),dict(exit_code=r.returncode,log_sha256=sha(log)))
        lines=log.read_text(errors='replace').splitlines()
        selected=[s for s in lines if any(k in s for k in ('calibration_complete','case_complete','ablation_complete','WAITING_','STOP_FAILURE'))]
        print(json.dumps(dict(runner_log=log.name,exit_code=r.returncode,results=selected[-45:])),flush=True)
        assert r.returncode==0,'Runner failed; later steps stopped'
        completed=P/({'CAL':'CLOCK_CALIBRATION.json','FIRST':'FIRST_RESULTS.json','MATRIX':'FINAL_ABLATION_RESULTS.json'}[phase])
        if completed.exists():return
        assert (P/'wait-state.json').exists() and load(P/'wait-state.json')['stage']==phase
        if not config.get('wait'):return

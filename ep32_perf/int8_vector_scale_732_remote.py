"""Build both exact INT8 variants before gated check/off/trace on physical8/12."""
import csv
import hashlib
import io
import json
import os
import pathlib
import re
import shlex
import shutil
import subprocess
import sys
import tarfile
import time

OLD = 'bdbaf8ceaf494dc6e30fa3211bc0968985a013ee'
NEW = '73272c32d482dc1f4f2adb29fdd01be4b2a89c96'
BASE = pathlib.Path('/root/tilexr-build-validation/quant-mte-bdbaf8ceaf49-v1')
ROOT = pathlib.Path('/root/tilexr-build-validation/int8-vector-scale-73272c32d482-v1')
GATES = pathlib.Path('/root/tilexr-build-validation/quant-mte-a482452e0d33-gates-v1')
KERNEL_SHA = '4fdf554dc610d2f8a1b87e95cc15eb04fc38a26cd1d911e8a3685b2e727cdae2'
SMOOTH_SHA = '1602201b0fb3597daa5f1be338a3c37cb7320617d98c7f04184465d69414e52e'


def blob(data):
    return hashlib.sha1(b'blob ' + str(len(data)).encode() + b'\0' + data).hexdigest()


def main():
    data = globals().get('DELTA_ARCHIVE_BYTES')
    if data is None:
        data = sys.stdin.buffer.read()
    assert hashlib.sha256(data).hexdigest() == DELTA_SHA256
    ROOT.mkdir(exist_ok=False)
    receipt = ROOT / 'result.json'
    state = {'sha': NEW, 'previous_sha': OLD, 'host': '90.90.93.81', 'cann_version': '9.3.0',
             'devices': [8, 12], 'local_diagnostic': False, 'topology_groups': [[8,9,10],[12,13,14,15]],
             'status': 'PREPARING', 'experiment_launched': False, 'hccl_repeated': False,
             'device_reset': False, 'root': str(ROOT)}

    def save():
        receipt.write_text(json.dumps(state, indent=2))

    source = BASE / 'source'
    binary = source / 'build-quant-ablation/src/ep/tilexr_quant_mte_ablation'
    kernel = binary.with_name('tilexr_ep_quant_mte_ablation.o')
    native = ('set -eo pipefail\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null\n'
              'unset ASCEND_RT_VISIBLE_DEVICES\n')
    try:
        previous = json.loads((BASE / 'build-result.json').read_text())
        assert previous['sha'] == OLD and previous['status'] == 'BUILD_PASS'
        assert hashlib.sha256(kernel.read_bytes()).hexdigest() == KERNEL_SHA
        kernel_mtime = kernel.stat().st_mtime_ns
        shutil.copy2(binary, ROOT / 'previous-host')
        state['previous_host_sha256'] = hashlib.sha256((ROOT / 'previous-host').read_bytes()).hexdigest()
        with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as archive:
            manifest = json.load(archive.extractfile('manifest.json'))
            assert manifest['sha'] == NEW
            assert not manifest['kernel_unchanged'] and manifest['dependency_pins_unchanged']
            authoritative = manifest.get('source_base_sha') == 'a482452e0d3374bf935cb5786ac04123d7547e23'
            if authoritative:
                prior = json.loads(pathlib.Path('/root/tilexr-build-validation/int8-vector-scale-41c053c454e2-v1/result.json').read_text())
                assert prior['sha'] == '41c053c454e25d362f63af2fb1f1dee6cb486d2a'
                assert prior['status'] == 'STOPPED' and not prior['experiment_launched'] and not prior['runs']
                assert prior['stage'] == 'build-sV0'
                mismatches = []
                for item in manifest['base_files']:
                    target = source / item['path']
                    content = os.readlink(target).encode() if target.is_symlink() else target.read_bytes()
                    if blob(content) != item['blob']:
                        mismatches.append(item['path'])
                assert not mismatches, 'Outside six-file snapshot mismatch: ' + ','.join(mismatches[:4])
                state.pop('previous_sha', None)
                state['previous_source_sha'] = prior['sha']
                state['previous_compiled_artifact_sha'] = '897dee0535b71bcfbc1b73f4b8aea793f2e70832'
                state['resumed_unlaunched_receipt'] = str(pathlib.Path('/root/tilexr-build-validation/int8-vector-scale-41c053c454e2-v1/result.json'))
                state['source_composition'] = {'base_sha': manifest['source_base_sha'], 'override_sha': NEW,
                    'exported_files': [{k: x[k] for k in ['path', 'new_blob', 'sha256']} for x in manifest['files']],
                    'full_change_set_from_base': manifest['full_change_set'], 'base_files_verified': len(manifest['base_files']),
                    'full_git_checkout_claimed': False}
            else:
                assert manifest['old_sha'] == OLD
            for item in manifest['files']:
                relative = pathlib.PurePosixPath(item['path'])
                assert not relative.is_absolute() and '..' not in relative.parts
                target = source / item['path']
                if not authoritative:
                    assert blob(target.read_bytes()) == item['old_blob'], 'Baseline source mismatch: ' + item['path']
                content = archive.extractfile('source/' + item['path']).read()
                assert blob(content) == item['new_blob']
                backup = ROOT / 'previous-source' / item['path']
                backup.parent.mkdir(parents=True, exist_ok=True)
                if target.exists():
                    shutil.copy2(target, backup)
                snapshot = ROOT / 'exact-candidate-files' / item['path']
                snapshot.parent.mkdir(parents=True, exist_ok=True)
                snapshot.write_bytes(content)
                assert hashlib.sha256(content).hexdigest() == item.get('sha256', hashlib.sha256(content).hexdigest())
                if not target.exists() or target.read_bytes() != content:
                    temp = target.with_name(target.name + '.published-candidate.tmp')
                    temp.write_bytes(content)
                    os.replace(temp, target)
            (ROOT / 'source-delta-manifest.json').write_text(json.dumps(manifest, indent=2))
        state['kernel_abi_bytes']=40
        state['study']={'slots':[8],'versions':['V0','V1'],'modes':['int8'],'check_tokens':16,'tokens':128,'off_warmups':5,'off_samples':20,'trace_warmups':5,'trace_retained':1,'fresh_qready_after_scale_store':True,'old_results_mixed':False}
        state['builds']=[];state['runs']=[];state['cases']=[]
        pair=pathlib.Path('/root/tilexr-build-validation/quant-mte-59ed61ed374a-pipe-v1/pair8-12-pipe-v1')
        qual=json.loads((pair/'result.json').read_text())['hccl_qualification']
        assert qual['exit']==0 and qual['devices']==[8,12] and len(qual['checks'])==8
        state['reused_subset_hccl']=str(pair/'result.json')
        smooth=GATES/'smooth.fp32';assert hashlib.sha256(smooth.read_bytes()).hexdigest()==SMOOTH_SHA
        state['smooth_metadata']=json.loads((GATES/'smooth.metadata.json').read_text())
        checker=GATES/'check_npu_status.py';assert hashlib.sha256(checker.read_bytes()).hexdigest()=='7b7b4658bc974bf43b333756a1ac4cf590e73e9fa37139d0de9e59202d96e0b9'
        deadline=time.monotonic()+2800
        def limit(seconds):
            remaining=deadline-time.monotonic()
            assert remaining>5,'Study time budget exhausted; inspect partial receipt before resuming'
            return min(seconds,remaining)
        def idle(name):
            p=subprocess.run(['/usr/bin/python3',str(checker),str(pair/'env_list.json'),'--wait-timeout','120','--interval','5'],capture_output=True,text=True,timeout=limit(135))
            (ROOT/(name+'.json')).write_text(p.stdout)
            state[name+'_exit']=p.returncode;save()
            assert p.returncode==0 and json.loads(p.stdout)['safe_to_use'],'Pair not confirmed idle: '+name
        def logged(stage,args,cwd,timeout,prefix=native):
            state.update(stage=stage,status='RUNNING',last_command=shlex.join(args));save()
            logdir=ROOT/'logs';logdir.mkdir(exist_ok=True)
            start=time.monotonic()
            with (logdir/(stage+'.stdout')).open('wb') as out,(logdir/(stage+'.stderr')).open('wb') as err:
                p=subprocess.run(['/bin/bash','--noprofile','--norc','-c',prefix+'exec '+shlex.join(args)],cwd=cwd,stdout=out,stderr=err,timeout=limit(timeout))
            stdout=(logdir/(stage+'.stdout')).read_text(errors='replace');stderr=(logdir/(stage+'.stderr')).read_text(errors='replace')
            if p.returncode:
                state['first_errors']=[x[:450] for x in (stderr+'\n'+stdout).splitlines() if re.search(r'fatal error:|error:|failed|mismatch|exception|undefined reference|CMake Error|invalid',x,re.I)][:6]
                state['failed_stage_exit']=p.returncode;save()
            return p.returncode,stdout,stderr,time.monotonic()-start
        prefix=native+'export TILEXR_CANN_HOME='+shlex.quote(str(BASE/'cann-view'))+'\nexport ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.3.0\nsource scripts/common_env.sh\n'
        def stats(values):
            import statistics
            v=sorted(values)
            def pct(p):
                x=(len(v)-1)*p;i=int(x);return v[i]+(v[min(i+1,len(v)-1)]-v[i])*(x-i)
            return {'count':len(v),'min':v[0],'mean':statistics.mean(v),'p50':pct(.5),'p90':pct(.9),'p99':pct(.99),'max':v[-1]}
        for version, enabled in [('V1','ON'),('V0','OFF')]:
            slots=8
            build=source/('build-int8-vector-scale-41c-'+version.lower())
            if build.exists():
                assert version == 'V0' and prior['stage'] == 'build-sV0' and not prior['experiment_launched'],'Unexpected existing build directory'
                state['cached_v0_build_reused'] = str(build)
            rc,out,err,wall=logged('configure-s'+version,['cmake','-S',str(source),'-B',str(build),'-DTILEXR_BUILD_EP=ON','-DTILEXR_BUILD_QUANT_MTE_ABLATION=ON','-DTILEXR_ABLATION_SEND_SLOTS=8','-DTILEXR_ABLATION_INT8_VECTOR_SCALE='+enabled],source,180,prefix)
            assert rc==0,'CANN configure failed slots'+version
            rc,out,err,wall=logged('build-s'+version,['cmake','--build',str(build),'--target','tilexr_quant_mte_ablation','-j8'],source,600,prefix)
            assert rc==0,'CANN build failed slots'+version
            cache=(build/'CMakeCache.txt').read_text();assert 'TILEXR_ABLATION_SEND_SLOTS:STRING=8' in cache
            flagfiles=[f for f in build.rglob('flags.make') if 'tilexr_quant_mte_ablation.dir' in str(f) or 'tilexr_ep_quant_mte_ablation' in str(f)]
            hostflags=[f for f in flagfiles if 'tilexr_quant_mte_ablation.dir' in str(f)]
            kernelflags=[f for f in flagfiles if 'tilexr_ep_quant_mte_ablation' in str(f)]
            define='TILEXR_ABLATION_SEND_SLOTS=8'
            assert hostflags and kernelflags and all(define in f.read_text() for f in hostflags+kernelflags),'Host/Kernel slot definitions mismatch'
            assert 'TILEXR_ABLATION_INT8_VECTOR_SCALE:BOOL='+enabled in cache
            assert all(('TILEXR_ABLATION_INT8_VECTOR_SCALE='+('1' if enabled=='ON' else '0')) in f.read_text() for f in hostflags+kernelflags),'Version compile definitions mismatch'
            binary=build/'src/ep/tilexr_quant_mte_ablation';kernel=binary.with_name('tilexr_ep_quant_mte_ablation.o');lib=build/'src/comm/libtile-comm.so'
            artifacts=[{'path':str(f),'bytes':f.stat().st_size,'sha256':hashlib.sha256(f.read_bytes()).hexdigest()} for f in [binary,kernel,lib]]
            link=subprocess.run(['/bin/bash','--noprofile','--norc','-c',native+'ldd '+shlex.quote(str(binary))],capture_output=True,text=True,timeout=20)
            (ROOT/('loaded-libraries-s'+version+'.log')).write_text(link.stdout+link.stderr)
            match=re.search(r'libtile-comm\.so\s+=>\s+(\S+)',link.stdout);assert match and link.returncode==0
            assert pathlib.Path(match.group(1)).resolve()==lib.resolve(),'Loaded another configuration library'
            state['builds'].append({'int8_version':version,'send_slots':slots,'build_dir':str(build),'host_kernel_definitions_verified':True,'artifacts':artifacts,'compiler_version':previous['compiler_version']});save()
        # Both configurations are fully built before any NPU test. Both checks
        # must pass before either version is benchmarked.
        for version in ['V1','V0']:
            info=next(x for x in state['builds'] if x['int8_version']==version)
            build=pathlib.Path(info['build_dir']);binary=build/'src/ep/tilexr_quant_mte_ablation';kernel=binary.with_name('tilexr_ep_quant_mte_ablation.o')
            identity=version+'-check';work=ROOT/version/'check';work.mkdir(parents=True)
            idle('pre-'+identity);state['experiment_launched']=True
            rc,out,err,wall=logged(identity,['timeout','--kill-after=10s','180s',str(binary),str(kernel),str(smooth),'8','12','--check-int8'],work,210)
            passed=rc==0 and ('INT8_NUMERICS_PASS version='+version+' tokens=16') in out and ('int8_version='+version+' send_slots=8') in err
            state['runs'].append({'int8_version':version,'send_slots':8,'mode':'int8','kind':'check','exit':rc,'wall_seconds':wall,'directory':str(work),'correctness_passed':passed,'pass_marker':[x for x in out.splitlines() if x.startswith('INT8_NUMERICS_')]});save()
            assert passed,'Strict boundary numerics failed '+version
            idle('post-'+identity)
        for version in ['V0','V1']:
            slots=8
            info=next(x for x in state['builds'] if x['int8_version']==version)
            build=pathlib.Path(info['build_dir']);binary=build/'src/ep/tilexr_quant_mte_ablation';kernel=binary.with_name('tilexr_ep_quant_mte_ablation.o')
            offrows={}
            for runkind in ['off','trace']:
                for mode in ['int8']:
                    identity=version+'-'+mode+'-'+runkind;work=ROOT/version/mode/runkind;work.mkdir(parents=True)
                    idle('pre-'+identity)
                    flag=('--profile-' if runkind=='off' else '--trace-')+mode
                    state['experiment_launched']=True
                    rc,out,err,wall=logged(identity,['timeout','--kill-after=10s','180s',str(binary),str(kernel),str(smooth),'8','12',flag],work,210)
                    run={'int8_version':version,'send_slots':slots,'mode':mode,'kind':runkind,'exit':rc,'wall_seconds':wall,'directory':str(work),'command':state['last_command']}
                    assert ('int8_version='+version+' send_slots=8') in err,'Runtime slot identity absent or mismatched'
                    if runkind=='off':
                        lines=[x for x in out.splitlines() if x.startswith(('mode,tokens,',mode+','))];rows=list(csv.DictReader(io.StringIO('\n'.join(lines))))
                        passed=rc==0 and len(rows)==1 and rows[0]['mode']==mode and rows[0]['tokens']=='128'
                        run['csv']=lines
                        if passed:offrows[mode]=rows[0]
                    else:
                        marker=mode.upper()+'_TRACE_PASS tokens=128'
                        passed=rc==0 and marker in out;run['pass_marker']=[x for x in out.splitlines() if x.startswith(marker)]
                    run['correctness_passed']=passed;state['runs'].append(run);save()
                    assert passed,'Run correctness failed '+identity
                    idle('post-'+identity)
                    if runkind=='trace':
                        raw=json.loads((work/(mode+'_token_trace.cycles.json')).read_text());perf=json.loads((work/(mode+'_token_trace.perfetto.json')).read_text())
                        assert raw['send_slots']==slots and perf['metadata']['send_slots']==slots and raw['int8_version']==version and perf['metadata']['int8_version']==version
                        records=raw['tokens'];assert len(records)==128 and [x['token'] for x in records]==list(range(128))
                        for e in perf['traceEvents']:
                            a=e.get('args',{})
                            if 'reclaim_token' in a:
                                token=a['send_token'];assert a['reclaim_token']==(token+slots if token<128-slots else -1) and a['final_drain']==(token>=128-slots)
                        scale=1e6/perf['metadata']['cycles_per_second']
                        q=[(x['q_ready']-x['q_begin'])*scale for x in records]
                        gaps=[(records[i]['send_submit']-records[i-1]['send_submit'])*scale for i in range(1,128)]
                        waits=[(x['completion_observed']-x['slot_wait_begin'])*scale for x in records]
                        case={'int8_version':version,'send_slots':slots,'mode':mode,'clock':perf['metadata'],'off_median_us':float(offrows[mode]['median_us']),'off_min_us':float(offrows[mode]['min_us']),'off_max_us':float(offrows[mode]['max_us']),'trace_start_to_drain_us':(raw['drain']-raw['start'])*scale,'qdur_us':stats(q),'send_interval_us':stats(gaps),'steady_reclaim_wait_us':stats(waits[:128-slots]),'final_drain_wait_us':stats(waits[128-slots:]),'final_tokens':[{'token':x['token'],'wait_us':waits[x['token']]} for x in records[128-slots:]],'last_qready_to_drain_us':(raw['drain']-records[-1]['q_ready'])*scale,'last_send_intent_to_drain_us':(raw['drain']-records[-1]['send_submit'])*scale,'qdur_over_2us':[{'token':x['token'],'qdur_us':q[x['token']]} for x in records if q[x['token']]>2],'steady_waits_over_0_1us':sum(x>.1 for x in waits[:128-slots]),'perfetto_events':len(perf['traceEvents']),'trace_relative':str(work.relative_to(ROOT))+'/'+mode+'_token_trace.perfetto.json','raw_relative':str(work.relative_to(ROOT))+'/'+mode+'_token_trace.cycles.json'}
                        state['cases'].append(case);(work/'summary.json').write_text(json.dumps(case,indent=2));save()
            for item in manifest['files']:assert blob((source/item['path']).read_bytes())==item['new_blob'],'Source changed during study'
        assert len(state['runs'])==6 and len(state['cases'])==2
        fields=['int8_version','send_slots','mode','off_median_us','off_min_us','off_max_us','trace_start_to_drain_us','qdur_p50_us','qdur_p99_us','send_interval_p50_us','steady_wait_p50_us','steady_wait_max_us','last_qready_to_drain_us']
        with (ROOT/'comparison.csv').open('w',newline='') as f:
            writer=csv.DictWriter(f,fieldnames=fields);writer.writeheader()
            for c in state['cases']:
                row={k:c[k] for k in fields if k in c};row.update(qdur_p50_us=c['qdur_us']['p50'],qdur_p99_us=c['qdur_us']['p99'],send_interval_p50_us=c['send_interval_us']['p50'],steady_wait_p50_us=c['steady_reclaim_wait_us']['p50'],steady_wait_max_us=c['steady_reclaim_wait_us']['max']);writer.writerow(row)
        (ROOT/'summary.json').write_text(json.dumps({'sha':NEW,'devices':[8,12],'cases':state['cases'],'old_results_mixed':False},indent=2))
        (ROOT/'README.txt').write_text('Unified 73272c3 V0/V1 INT8 on81 CANN9.3 physical/logical8->12, fixed8slots ABI40. Both builds precede both boundary checks; performance only after both exact-q/strict-scale checks pass. Each off5warmup20samples, trace5warmup1retained128tokens. Fresh Q_READY includes scale output readiness in both variants; no old traces mixed. V1 explicitly uses ZEROING,true,PRECISION_0ULP_FTZ_FALSE for127/max and1/alpha. Gains cannot be attributed solely to removal of Scalar synchronization: Vector Div/Mul also change. Q_BEGIN->Q_READY includes reads/dependencies and quantization, not pure Vector activity. SEND_SUBMIT is intent; COMPLETION_OBSERVED is an upper bound at reuse/drain, never a DMA busy interval. Event waits include overhead. Clock1GHz assumed, rawcycles retained. Off ACL event and trace start/drain differ; no negative overhead inference. One retained trace per version, all logs/outliers preserved. Boundary fixture is not exhaustive nor guaranteed perfect rounding ties after Smooth. No InstrTimeline or application replay.\n')
        state.update(status='PASS',experiment_exit=0);save()
    except Exception as exc:
        state.update(status='STOPPED',error=type(exc).__name__+': '+str(exc)[:450]);save()
    brief={k:v for k,v in state.items() if k not in ['source_composition','smooth_metadata']}
    brief['runs']=[{k:v for k,v in x.items() if k not in ['command','csv']} for x in state.get('runs',[])]
    brief['cases']=[{k:v for k,v in x.items() if k not in ['clock','qdur_over_2us','trace_relative','raw_relative','final_tokens']} for x in state.get('cases',[])]
    print(json.dumps(brief))

if __name__=='__main__':main()

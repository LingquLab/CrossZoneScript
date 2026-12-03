"""Apply only a published Host/doc delta, incrementally build, and run once on 0/4."""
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
NEW = '54adde18906924f5185a73f3c979322b9bcebbef'
BASE = pathlib.Path('/root/tilexr-build-validation/quant-mte-bdbaf8ceaf49-v1')
ROOT = pathlib.Path('/root/tilexr-build-validation/quant-mte-54adde189069-instrumented-warm-v1')
GATES = pathlib.Path('/root/tilexr-build-validation/quant-mte-a482452e0d33-gates-v1')
KERNEL_SHA = 'b73da67718ac14d32bfd0692e7c49d6b57a2ab9f67a059a266b92472c39cfca1'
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
            assert manifest['kernel_unchanged'] and manifest['dependency_pins_unchanged']
            authoritative = manifest.get('source_base_sha') == 'a482452e0d3374bf935cb5786ac04123d7547e23'
            if authoritative:
                prior = json.loads(pathlib.Path('/root/tilexr-build-validation/quant-mte-c16bb45d3c29-instrumented-v1/result.json').read_text())
                assert prior['build_exit'] == 0
                assert prior['sha'] == 'c16bb45d3c29b4a4e9b992816c6e7a50448e3c24'
                assert prior['sha'] == 'c16bb45d3c29b4a4e9b992816c6e7a50448e3c24'
                mismatches = []
                for item in manifest['base_files']:
                    target = source / item['path']
                    content = os.readlink(target).encode() if target.is_symlink() else target.read_bytes()
                    if blob(content) != item['blob']:
                        mismatches.append(item['path'])
                assert not mismatches, 'Outside six-file snapshot mismatch: ' + ','.join(mismatches[:4])
                state.pop('previous_sha', None)
                state['previous_source_sha'] = prior['sha']
                state['previous_compiled_artifact_sha'] = prior['sha']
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
        state.update(stage='incremental-build', status='BUILD_RUNNING', source=str(source),
                     published_delta_files=[x['path'] for x in manifest['files']], reused_submodule_count=25)
        save()
        prefix = native + ('export TILEXR_CANN_HOME=' + shlex.quote(str(BASE / 'cann-view')) +
            '\nexport ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.3.0\nsource scripts/common_env.sh\n')
        command = 'cmake --build build-quant-ablation --target tilexr_quant_mte_ablation -j8'
        with (ROOT / 'build.log').open('wb') as log:
            p = subprocess.run(['/bin/bash', '--noprofile', '--norc', '-c', prefix + command],
                               cwd=source, stdout=log, stderr=subprocess.STDOUT, timeout=600)
        state.update(build_exit=p.returncode, build_command=command,
                     compiler_version=previous['compiler_version'])
        if p.returncode:
            text = (ROOT / 'build.log').read_text(errors='replace')
            state.update(status='BUILD_FAILED', first_errors=[s[:280] for s in text.splitlines()
                if re.search(r'fatal error:|error:|CMake Error|undefined reference', s)][:6])
            save()
            print(json.dumps(state))
            return
        assert hashlib.sha256(kernel.read_bytes()).hexdigest() == KERNEL_SHA
        state['kernel_reused_without_rebuild'] = kernel.stat().st_mtime_ns == kernel_mtime
        state['artifacts'] = [{'path': str(f), 'sha256': hashlib.sha256(f.read_bytes()).hexdigest()}
                              for f in [binary, kernel]]
        for item in manifest['files']:
            assert blob((source / item['path']).read_bytes()) == item['new_blob']
        state['candidate_source_matches_fixed_delta'] = True
        state['kernel_abi_bytes'] = 40
        pair = pathlib.Path('/root/tilexr-build-validation/quant-mte-59ed61ed374a-pipe-v1/pair8-12-pipe-v1')
        q=json.loads((pair/'result.json').read_text())['hccl_qualification']
        assert q['exit']==0 and q['devices']==[8,12] and len(q['checks'])==8
        state['reused_subset_hccl']=str(pair/'result.json')
        lib=source/'build-quant-ablation/src/comm/libtile-comm.so'
        expected_lib='f694ab02ee7ada83a4cdc5fc92bcf33ae1893825c608bd4e4b2dce22073b3bf7'
        assert hashlib.sha256(lib.read_bytes()).hexdigest()==expected_lib
        link=subprocess.run(['/bin/bash','--noprofile','--norc','-c',native+'ldd '+shlex.quote(str(binary))],capture_output=True,text=True,timeout=20)
        (ROOT/'loaded-libraries.log').write_text(link.stdout+link.stderr)
        match=re.search(r'libtile-comm\.so\s+=>\s+(\S+)',link.stdout)
        assert link.returncode==0 and match
        loaded=pathlib.Path(match.group(1)).resolve();assert hashlib.sha256(loaded.read_bytes()).hexdigest()==expected_lib
        state['resolved_tile_comm']={'path':str(loaded),'sha256':expected_lib}
        smooth=GATES/'smooth.fp32';assert hashlib.sha256(smooth.read_bytes()).hexdigest()==SMOOTH_SHA
        state['smooth_metadata']=json.loads((GATES/'smooth.metadata.json').read_text())
        checker=GATES/'check_npu_status.py';config=pair/'env_list.json'
        def idle(name):
            p=subprocess.run(['/usr/bin/python3',str(checker),str(config),'--wait-timeout','120','--interval','5'],capture_output=True,text=True,timeout=135)
            (ROOT/(name+'.json')).write_text(p.stdout);state[name+'_exit']=p.returncode;save()
            assert p.returncode==0 and json.loads(p.stdout)['safe_to_use'],'Pair not confirmed idle'
        state['runs']=[]
        for mode,flag in [('on','--trace-int8')]:
            idle('pre_'+mode)
            work=ROOT/mode;work.mkdir()
            args=['timeout','--kill-after=10s','180s',str(binary),str(kernel),str(smooth),'8','12',flag]
            state.update(stage=mode,status='RUNNING',experiment_launched=True,last_command=shlex.join(args));save()
            start=time.monotonic()
            with (work/'stdout.log').open('wb') as out,(work/'stderr.log').open('wb') as err:
                p=subprocess.run(['/bin/bash','--noprofile','--norc','-c',native+'exec '+shlex.join(args)],cwd=work,stdout=out,stderr=err,timeout=210)
            wall=time.monotonic()-start
            out=(work/'stdout.log').read_text(errors='replace');err=(work/'stderr.log').read_text(errors='replace')
            run={'mode':mode,'exit':p.returncode,'wall_seconds':wall,'command':shlex.join(args)}
            if mode=='off':
                lines=[x for x in out.splitlines() if x.startswith(('mode,tokens,','int8,'))]
                rows=list(csv.DictReader(io.StringIO('\n'.join(lines))))
                passed=p.returncode==0 and len(rows)==1 and rows[0]['tokens']=='128'
                run['csv']=lines
            else:
                passed=p.returncode==0 and 'INT8_TRACE_PASS tokens=128' in out
                run['pass_marker']=[x for x in out.splitlines() if x.startswith('INT8_TRACE_PASS')]
            run['correctness_passed']=passed;state['runs'].append(run);save()
            if not passed:
                state['first_errors']=[x[:500] for x in (err+'\n'+out).splitlines() if re.search(r'error|fail|mismatch|invalid|exception',x,re.I)][:5]
                state['status']='RUN_FAILED';save();print(json.dumps(state));return
            idle('post_'+mode)
        raw=json.loads((ROOT/'on/int8_token_trace.cycles.json').read_text())
        perf=json.loads((ROOT/'on/int8_token_trace.perfetto.json').read_text())
        records=raw['tokens'];assert len(records)==128 and [x['token'] for x in records]==list(range(128))
        hz=perf['metadata']['cycles_per_second'];assert hz>0
        scale=1e6/hz
        def stats(values):
            import statistics
            v=sorted(values)
            return {'count':len(v),'min':v[0],'mean':statistics.mean(v),'p50':statistics.median(v),'p90':v[min(len(v)-1,int((len(v)-1)*.9))],'p99':v[min(len(v)-1,int((len(v)-1)*.99))],'max':v[-1]}
        qdur=[(x['q_ready']-x['q_begin'])*scale for x in records]
        gaps=[(records[i]['send_submit']-records[i-1]['send_submit'])*scale for i in range(1,128)]
        waits=[(x['completion_observed']-x['slot_wait_begin'])*scale for x in records]
        baseline=json.loads(pathlib.Path('/root/tilexr-build-validation/quant-mte-c16bb45d3c29-instrumented-v1/result.json').read_text())
        off=list(csv.DictReader(io.StringIO('\n'.join(baseline['runs'][0]['csv']))))[0]
        state['baseline_reused']={'sha':baseline['sha'],'path':'/root/tilexr-build-validation/quant-mte-c16bb45d3c29-instrumented-v1/result.json','off_event_median_us':float(off['median_us']),'kernel_sha256':KERNEL_SHA,'candidate_difference':'Host trace warmup loop and docs only; unchanged Kernel/ABI40'}
        state['instrumented_warmups']=5;state['instrumented_retained_launches']=1
        window=(raw['drain']-raw['start'])*scale
        summary={'sha':NEW,'devices':[8,12],'kernel_abi_bytes':40,'clock':perf['metadata'],'unit':'us assuming recorded frequency','off_event_median_us':float(off['median_us']),'trace_start_to_drain_us':window,'ratio_trace_window_to_off_event_median':window/float(off['median_us']),'quant_submission_to_ready_us':stats(qdur),'send_submission_interval_us':stats(gaps),'steady_reclaim_wait_us':stats(waits[:120]),'tail_drain_wait_us':stats(waits[120:]),'steady_waits_over_0_1us':sum(x>.1 for x in waits[:120]),'tail_tokens':[{'token':x['token'],'wait_us':waits[x['token']]} for x in records[120:]],'all_outlier_q_tokens_over_2us':[{'token':x['token'],'q_duration_us':qdur[x['token']]} for x in records if qdur[x['token']]>2], 'first_tokens':[dict(x, q_duration_us=qdur[x['token']],slot_wait_us=waits[x['token']],q_begin_relative_us=(x['q_begin']-raw['start'])*scale,q_ready_relative_us=(x['q_ready']-raw['start'])*scale,send_submit_relative_us=(x['send_submit']-raw['start'])*scale,completion_observed_relative_us=(x['completion_observed']-raw['start'])*scale) for x in records[:8]],'limitations':['Diagnostic tracing adds timestamps,UB and event operations.','One on process: five instrumented warmups and last retained launch; not a repeated statistical trace study.','Q_BEGIN->Q_READY includes input/Smooth reads, dependencies and INT8 preparation/quantization; not pure Vector execution.','Q_READY->SEND_SUBMIT also includes scale storage,slot reclamation and pack; no fabricated pack boundary.','SEND_SUBMIT is intent,not DMA issue acknowledgement or completion.','COMPLETION_OBSERVED at slot reuse/drain is an upper bound,not exact DMA completion.','Short reclaim waits cannot independently prove a quantization bottleneck.','Trace start/drain excludes trace output copy and differs from off ACL-event boundary.','Clock frequency is assumed_product_rule_1GHz unless explicitly overridden; rawcycles retained.']}
        (ROOT/'summary.json').write_text(json.dumps(summary,indent=2))
        (ROOT/'README.txt').write_text('INT8 token diagnostic c16. Open on/int8_token_trace.perfetto.json in Perfetto. Q submission->ready intervals and send intent instants; slot completion observation upper bounds only. No DMA execution intervals are claimed.\n'+json.dumps(summary,indent=2))
        state.update(status='PASS',experiment_exit=0,summary=summary);save()
    except Exception as exc:
        state.update(status='STOPPED',error=type(exc).__name__+': '+str(exc)[:400]);save()
    brief=dict(state)
    if 'source_composition' in brief: brief['source_composition']={k:v for k,v in brief['source_composition'].items() if k!='exported_files'}
    print(json.dumps(brief))

if __name__=='__main__':main()

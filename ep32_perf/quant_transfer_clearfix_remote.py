"""Compare online quantization with prequantized transfer on the same eight-slot binary."""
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
NEW = '8593acaf0d1dbcb67a738aed81be7f35435ed0fa'
BASE = pathlib.Path('/root/tilexr-build-validation/quant-mte-bdbaf8ceaf49-v1')
ROOT = pathlib.Path('/root/tilexr-build-validation/quant-transfer-clearfix-8593acaf0d1d-v1')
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
        prior_root=pathlib.Path('/root/tilexr-build-validation/quant-transfer-040dbf619d7e-v1')
        prior=json.loads((prior_root/'result.json').read_text())
        assert prior['sha']=='040dbf619d7e52a706a44ee81cc8ed65b6b4f63f' and prior['status']=='PASS' and len(prior['cases'])==16
        cached=pathlib.Path(prior['build_dir']);assert cached==source/'build-quant-transfer-040'
        for item in prior['artifacts']:assert hashlib.sha256(pathlib.Path(item['path']).read_bytes()).hexdigest()==item['sha256'],'040 cache artifact mismatch'
        oldmanifest=json.loads((prior_root/'source-delta-manifest.json').read_text())
        for item in oldmanifest['files']:assert blob((source/item['path']).read_bytes())==item['new_blob'],'040 source no longer matches: '+item['path']
        reference=ROOT/'reference-040';reference.mkdir()
        for name in ['result.json','summary.json','cases.csv','comparison.csv','source-delta-manifest.json']:shutil.copy2(prior_root/name,reference/name)
        backups=ROOT/'prior-compiled-040';backups.mkdir()
        for item in prior['artifacts']:shutil.copy2(item['path'],backups/pathlib.Path(item['path']).name)
        state['cached_build_reused']=str(cached);state['previous_artifacts']=prior['artifacts']
        with tarfile.open(fileobj=io.BytesIO(data), mode='r:gz') as archive:
            manifest = json.load(archive.extractfile('manifest.json'))
            assert manifest['sha'] == NEW
            assert not manifest['kernel_unchanged'] and manifest['dependency_pins_unchanged'] and len(manifest['files'])==9
            authoritative = manifest.get('source_base_sha') == 'a482452e0d3374bf935cb5786ac04123d7547e23'
            if authoritative:
                assert prior['sha']=='040dbf619d7e52a706a44ee81cc8ed65b6b4f63f'
                mismatches = []
                for item in manifest['base_files']:
                    target = source / item['path']
                    content = os.readlink(target).encode() if target.is_symlink() else target.read_bytes()
                    if blob(content) != item['blob']:
                        mismatches.append(item['path'])
                assert not mismatches, 'Outside nine-file snapshot mismatch: ' + ','.join(mismatches[:4])
                state.pop('previous_sha', None)
                state['previous_source_sha'] = prior['sha']
                state['single_variable_change']='Move online payload Duplicate7680+PIPE_V from per-token loop to once before loop; same Host/helper/CMake/ABI/slots and send/quant dependencies'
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
        state['study']={'send_slots':8,'int8_version':'V0','token_counts':[16,32,64,128],'processes':4,'cases':16,'warmups':5,'samples':20,'wire_bytes_per_token':8192,'off_logical_bytes_per_token':7680,'on_bf16_bytes_per_token':14336,'int8_smooth_bytes_per_token':28672,'profiling':False,'old_results_mixed':False}
        pair=pathlib.Path('/root/tilexr-build-validation/quant-mte-59ed61ed374a-pipe-v1/pair8-12-pipe-v1')
        qual=json.loads((pair/'result.json').read_text())['hccl_qualification'];assert qual['exit']==0 and qual['devices']==[8,12] and len(qual['checks'])==8
        state['reused_subset_hccl']=str(pair/'result.json')
        smooth=GATES/'smooth.fp32';assert hashlib.sha256(smooth.read_bytes()).hexdigest()==SMOOTH_SHA
        state['smooth_metadata']=json.loads((GATES/'smooth.metadata.json').read_text())
        checker=GATES/'check_npu_status.py';assert hashlib.sha256(checker.read_bytes()).hexdigest()=='7b7b4658bc974bf43b333756a1ac4cf590e73e9fa37139d0de9e59202d96e0b9'
        def idle(name):
            p=subprocess.run(['/usr/bin/python3',str(checker),str(pair/'env_list.json'),'--wait-timeout','120','--interval','5'],capture_output=True,text=True,timeout=135)
            (ROOT/(name+'.json')).write_text(p.stdout);state[name+'_exit']=p.returncode;save()
            assert p.returncode==0 and json.loads(p.stdout)['safe_to_use'],'Pair not confirmed idle: '+name
        def logged(stage,args,cwd,timeout,prefix=native):
            state.update(stage=stage,last_command=shlex.join(args));save();logs=ROOT/'logs';logs.mkdir(exist_ok=True);start=time.monotonic()
            with (logs/(stage+'.stdout')).open('wb') as out,(logs/(stage+'.stderr')).open('wb') as err:
                p=subprocess.run(['/bin/bash','--noprofile','--norc','-c',prefix+'exec '+shlex.join(args)],cwd=cwd,stdout=out,stderr=err,timeout=timeout)
            stdout=(logs/(stage+'.stdout')).read_text(errors='replace');stderr=(logs/(stage+'.stderr')).read_text(errors='replace')
            state[stage+'_exit']=p.returncode;state[stage+'_wall_seconds']=time.monotonic()-start
            if p.returncode:state['first_errors']=[x[:500] for x in (stderr+'\n'+stdout).splitlines() if re.search(r'error:|failed|mismatch|exception|undefined reference|CMake Error|invalid',x,re.I)][:12]
            save();return p.returncode,stdout,stderr,time.monotonic()-start
        build=cached;assert build.is_dir()
        prefix=native+'export TILEXR_CANN_HOME='+shlex.quote(str(BASE/'cann-view'))+'\nexport ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.3.0\nsource scripts/common_env.sh\n'
        rc,out,err,wall=logged('configure',['cmake','-S',str(source),'-B',str(build),'-DTILEXR_BUILD_EP=ON','-DTILEXR_BUILD_QUANT_MTE_ABLATION=ON','-DTILEXR_ABLATION_SEND_SLOTS=8','-DTILEXR_ABLATION_INT8_VECTOR_SCALE=OFF'],source,180,prefix);assert rc==0,'CANN configure failed'
        rc,out,err,wall=logged('build',['cmake','--build',str(build),'--target','tilexr_quant_mte_ablation','-j8'],source,720,prefix);assert rc==0,'CANN build failed'
        cache=(build/'CMakeCache.txt').read_text();assert 'TILEXR_ABLATION_SEND_SLOTS:STRING=8' in cache and 'TILEXR_ABLATION_INT8_VECTOR_SCALE:BOOL=OFF' in cache
        flags=[f for f in build.rglob('flags.make') if 'tilexr_quant_mte_ablation.dir' in str(f) or 'tilexr_ep_quant_mte_ablation' in str(f)]
        assert any('tilexr_quant_mte_ablation.dir' in str(f) for f in flags) and any('tilexr_ep_quant_mte_ablation' in str(f) for f in flags)
        assert all('TILEXR_ABLATION_SEND_SLOTS=8' in f.read_text() and 'TILEXR_ABLATION_INT8_VECTOR_SCALE=0' in f.read_text() for f in flags)
        hostsource=(source/'src/ep/kernels/tilexr_ep_quant_mte_ablation_host.cpp').read_text();kernelsource=(source/'src/ep/kernels/tilexr_ep_quant_mte_ablation.cpp').read_text()
        assert 'args.mode = transfer ? mode + 2 : mode;' in hostsource and 'for (size_t logical = 0; logical < 7680; ++logical)' in hostsource
        assert 'DataCopy(in.ReinterpretCast<uint8_t>(), prequant[token * 7680], 7680);' in kernelsource
        assert kernelsource.index('Duplicate(payload.Get<uint8_t>().ReinterpretCast<int32_t>(), int32_t(0), 7680 / 4);') < kernelsource.index('for (uint32_t token =')
        assert 'Duplicate(p.ReinterpretCast<int32_t>(), int32_t(0), 7680 / 4);' not in kernelsource
        binary=build/'src/ep/tilexr_quant_mte_ablation';kernel=binary.with_name('tilexr_ep_quant_mte_ablation.o');lib=build/'src/comm/libtile-comm.so'
        state['build_dir']=str(build);state['host_kernel_definitions_verified']=True;state['artifacts']=[{'path':str(f),'bytes':f.stat().st_size,'sha256':hashlib.sha256(f.read_bytes()).hexdigest()} for f in [binary,kernel,lib]]
        rc,out,err,wall=logged('ldd',['ldd',str(binary)],source,25);match=re.search(r'libtile-comm\.so\s+=>\s+(\S+)',out);assert rc==0 and match and pathlib.Path(match[1]).resolve()==lib.resolve()
        state['runs']=[];state['cases']=[]
        # Existing four paths, each validates every measured N after timing.
        for flag,mode,kind in [('--quant-mxfp8','mxfp8','on'),('--transfer-mxfp8','mxfp8','off'),('--quant-int8','int8','on'),('--transfer-int8','int8','off')]:
            identity=kind+'-'+mode;work=ROOT/identity;work.mkdir();idle('pre-'+identity)
            state.update(status='RUNNING',experiment_launched=True);save()
            rc,out,err,wall=logged(identity,['timeout','--kill-after=10s','180s',str(binary),str(kernel),str(smooth),'8','12',flag],work,210)
            label=mode+('_prequant_transfer' if kind=='off' else '')
            lines=[x for x in out.splitlines() if x.startswith(('mode,tokens,',label+','))];rows=list(csv.DictReader(io.StringIO('\n'.join(lines))))
            passed=rc==0 and len(rows)==4 and [int(x['tokens']) for x in rows]==[16,32,64,128] and all(x['mode']==label and int(x['wire_bytes'])==int(x['tokens'])*8192 and float(x['min_us'])>0 for x in rows) and 'int8_version=V0 send_slots=8' in err
            run={'kind':kind,'mode':mode,'flag':flag,'kernel_mode':(0 if mode=='mxfp8' else 1)+(2 if kind=='off' else 0),'exit':rc,'wall_seconds':wall,'command':state['last_command'],'csv':lines,'correctness_passed':passed}
            state['runs'].append(run);save();assert passed,'CLI correctness/metadata failed '+identity
            (work/'raw-host-output.csv').write_text('\n'.join(lines)+'\n')
            for row in rows:
                state['cases'].append({'kind':kind,'format':mode,'mode':label,'kernel_mode':run['kernel_mode'],'tokens':int(row['tokens']),'wire_bytes':int(row['wire_bytes']),'median_us':float(row['median_us']),'min_us':float(row['min_us']),'max_us':float(row['max_us']),'correctness_passed':True})
            save();idle('post-'+identity)
        assert len(state['cases'])==16 and len(state['runs'])==4
        def fit(points):
            xs=[x for x,y in points];ys=[y for x,y in points];xm=sum(xs)/len(xs);ym=sum(ys)/len(ys)
            slope=sum((x-xm)*(y-ym) for x,y in points)/sum((x-xm)**2 for x in xs);intercept=ym-slope*xm
            residuals=[{'tokens':x,'observed_us':y,'fitted_us':intercept+slope*x,'residual_us':y-(intercept+slope*x)} for x,y in points];sse=sum(x['residual_us']**2 for x in residuals);sst=sum((y-ym)**2 for y in ys)
            return {'slope_us_per_token':slope,'intercept_us':intercept,'r_squared':1-sse/sst if sst else None,'max_abs_residual_us':max(abs(x['residual_us']) for x in residuals),'residuals':residuals}
        deltas=[];fits=[]
        for mode in ['mxfp8','int8']:
            cs={(x['kind'],x['tokens']):x for x in state['cases'] if x['format']==mode}
            for n in [16,32,64,128]:
                on=cs['on',n];off=cs['off',n];d=on['median_us']-off['median_us'];deltas.append({'format':mode,'tokens':n,'on_median_us':on['median_us'],'off_median_us':off['median_us'],'delta_us':d,'delta_per_token_us':d/n})
            onfit=fit([(n,cs['on',n]['median_us']) for n in [16,32,64,128]]);offfit=fit([(n,cs['off',n]['median_us']) for n in [16,32,64,128]])
            difference=((cs['on',128]['median_us']-cs['on',32]['median_us'])-(cs['off',128]['median_us']-cs['off',32]['median_us']))/96
            fits.append({'format':mode,'on':onfit,'off':offfit,'slope_difference_us_per_token':onfit['slope_us_per_token']-offfit['slope_us_per_token'],'difference_128_32_us_per_token':difference})
        state['deltas']=deltas;state['fits']=fits
        oldcases={(x['format'],x['kind'],x['tokens']):x for x in prior['cases']};oldelta={(x['format'],x['tokens']):x for x in prior['deltas']};oldfits={x['format']:x for x in prior['fits']}
        changes=[]
        for c in state['cases']:
            old=oldcases[c['format'],c['kind'],c['tokens']]
            changes.append({'format':c['format'],'kind':c['kind'],'tokens':c['tokens'],'old_040_median_us':old['median_us'],'new_859_median_us':c['median_us'],'old_minus_new_us':old['median_us']-c['median_us'],'old_minus_new_us_per_token':(old['median_us']-c['median_us'])/c['tokens'],'new_over_old_minus_one_percent':(c['median_us']/old['median_us']-1)*100})
        delta_changes=[{'format':d['format'],'tokens':d['tokens'],'old_040_delta_per_token_us':oldelta[d['format'],d['tokens']]['delta_per_token_us'],'new_859_delta_per_token_us':d['delta_per_token_us'],'old_minus_new_delta_per_token_us':oldelta[d['format'],d['tokens']]['delta_per_token_us']-d['delta_per_token_us']} for d in deltas]
        fit_changes=[{'format':f['format'],'old_040_slope_difference_us_per_token':oldfits[f['format']]['slope_difference_us_per_token'],'new_859_slope_difference_us_per_token':f['slope_difference_us_per_token'],'old_minus_new_slope_difference_us_per_token':oldfits[f['format']]['slope_difference_us_per_token']-f['slope_difference_us_per_token']} for f in fits]
        state['comparison_to_040']={'cases':changes,'deltas':delta_changes,'fits':fit_changes,'limits':'Sequential single-process aggregate comparisons, not paired randomized trials. Off-path timing drift is retained. Online speedup cannot be attributed solely to clear without considering measurement variation. Both residual estimates remain quant+input-path cost, not exact overlap.'}
        (ROOT/'comparison-to-040.json').write_text(json.dumps(state['comparison_to_040'],indent=2))
        for filename,rows in [('old-new-cases.csv',changes),('old-new-deltas.csv',delta_changes),('old-new-fits.csv',fit_changes)]:
            with (ROOT/filename).open('w',newline='') as f:w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)

        for filename,rows in [('cases.csv',state['cases']),('comparison.csv',deltas)]:
            with (ROOT/filename).open('w',newline='') as f:w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
        state['limitations']=['Difference is online quantization plus input-path residual, not causal pure quantization cost or exact hidden fraction.','Same8192wire bytes and sharedpack480->512,8slots,MTE3/native comm; on/off input paths differ.','On reads14336BF16 bytes/token plus28672Smooth forINT8; off reads7680logical prequantized bytes/token.','Off also omits online payload zeroing and quantization synchronizations; CPU payload generation/upload excluded from timing.','Each CLI validates all four N after timing, final received outputs; transfer additionally verifies7680logical bytes/token.','Five warmups and20samples perN in one process perCLI; aggregates only, not per-sample raw timestamps.','Linear fits use four N medians and report residuals; slope difference/startup reduction is an approximation.','Purequant d852 numbers are a separate scope and must not be divided/subtracted to invent exact hidden ratios.','Clear initialization now occurs once for online mode, matching main payload initialization; other extraction differences remain, including one input buffer versus main two.','Main already has V_S/S_V; they are not described as wholly artificial ablation synchronization.','040 residual .300/.663 was online+input-path incremental time, not evidence of no overlap.']
        for item in manifest['files']:assert blob((source/item['path']).read_bytes())==item['new_blob'],'Source changed during study'
        (ROOT/'summary.json').write_text(json.dumps({k:state[k] for k in ['sha','devices','study','cases','deltas','fits','comparison_to_040','limitations']},indent=2))
        state.update(status='PASS',experiment_exit=0);save()
    except Exception as exc:
        state.update(status='STOPPED',error=type(exc).__name__+': '+str(exc)[:500]);save()
    print(json.dumps({k:v for k,v in state.items() if k not in ['source_composition','smooth_metadata']}))
if __name__=='__main__':main()

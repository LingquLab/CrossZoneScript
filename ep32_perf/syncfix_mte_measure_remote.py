"""Assembly-gated V0 boundary/ablation/MTE-only measurements; no profiling."""
import pathlib,json,hashlib,subprocess,shlex,time,re,csv,io,shutil
ROOT=pathlib.Path('/root/tilexr-build-validation/syncfix-mte-only-7ae35dddecbe-v1')
GATES=pathlib.Path('/root/tilexr-build-validation/quant-mte-a482452e0d33-gates-v1')
SMOOTH_SHA='1602201b0fb3597daa5f1be338a3c37cb7320617d98c7f04184465d69414e52e'
def sha(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def blob(b):return hashlib.sha1(b'blob '+str(len(b)).encode()+b'\0'+b).hexdigest()
def main():
    state=json.loads((ROOT/'result.json').read_text());assert state['sha']=='7ae35dddecbe16f21e26cb3d9691e086bb853fe8' and state['status']=='BUILT_NEEDS_ASSEMBLY_REVIEW' and not state['experiment_launched']
    shutil.copy2(ROOT/'result.json',ROOT/'build-result.before-run.json')
    def save():(ROOT/'result.json').write_text(json.dumps(state,indent=2))
    native='set -eo pipefail\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null\nunset ASCEND_RT_VISIBLE_DEVICES ASCEND_VISIBLE_DEVICES NPU_VISIBLE_DEVICES ASCEND_DEVICE_ID TILEXR_TRACE_CYCLES_PER_SECOND\n'
    source=pathlib.Path(state['build_dir']).parent
    prior=json.loads((ROOT/'reference-859/result.json').read_text());assert prior['sha']=='8593acaf0d1dbcb67a738aed81be7f35435ed0fa'
    manifest=json.loads((ROOT/'source-delta-manifest.json').read_text());assert len(manifest['files'])==12
    try:
        for group in state['artifacts'].values():
            for item in group:assert sha(pathlib.Path(item['path']))==item['sha256']
        def instructions(name):
            f=ROOT/(name+'.disassembly.txt');assert sha(f)==state['assembly'][name]['disassembly_sha256'];out={}
            for line in f.read_text().splitlines():
                m=re.match(r'\s*([0-9a-f]+):\s+[0-9a-f]+\s+(.+)',line)
                if m:out[int(m[1],16)]=m[2].strip()
            return out
        ab=instructions('ablation');mt=instructions('mte_only')
        vs=[(pc,x) for pc,x in ab.items() if 0x100c<=pc<0x156c and ('SET_FLAG_V.S' in x or 'WAIT_FLAG.V.S' in x)]
        assert [pc for pc,x in vs]==[0x11e4,0x11ec], 'Unexpected nontrace outer V_S remains'
        for pc,word in [(0x1234,'SET_FLAG.S.V'),(0x125c,'WAIT_FLAG_V.S'),(0x1408,'SET_FLAG.S.V'),(0x140c,'WAIT_FLAG_V.S'),(0x1430,'WAIT_FLAG_V.MTE3')]:assert word in ab[pc]
        loop=[(pc,x) for pc,x in mt.items() if 0x27c<=pc<=0x29c]
        assert loop and sum('MOV_UB_TO_OUT' in x for pc,x in loop)==1
        assert all(not re.search(r'SET_FLAG|WAIT_FLAG|MOV_OUT_TO_UB|\bVF\b|\bBAR\.',x) for pc,x in loop)
        assert 'MOV_UB_TO_OUT' in mt[0x298] and '[X7]' in mt[0x298] and '0x27c' in mt[0x29c]
        for pc,word in [(0x224,'MOV_OUT_TO_UB'),(0x228,'BAR.ALL'),(0x244,'WAIT_FLAG.MTE2.S'),(0x248,'SYS_CNT'),(0x250,'SET_FLAG.S.MTE3'),(0x258,'WAIT_FLAG.S.MTE3'),(0x2a8,'SET_FLAG.MTE3.S'),(0x2b0,'WAIT_FLAG.MTE3.S'),(0x2b4,'SYS_CNT')]:assert word in mt[pc]
        review={'sha':state['sha'],'ablation_nontrace_vs':[{ 'pc':hex(pc),'instruction':x} for pc,x in vs],'ablation_conclusion':'Only internal max V_S pair11e4/11ec remains in nontrace mode1; no outer V_S in MX/V0. Preserve internal alpha S_V1234/125c and caller scale publication S_V1408/140c, lane wait1430. V1 not compiled in this V0 study.','mte_only_loop':[{ 'pc':hex(pc),'instruction':x} for pc,x in loop],'mte_only_boundaries':'preload224, BAR.ALL228, MTE2_S244 before begin248; S_MTE3 gate250/258; immutable UB sourceX7 in loop27c..29c; final MTE3_S2a8/2b0 then end2b4; timing copyout after end. No per-send event/sync, MTE2 or Vector pack in loop.','limits':['Static instruction evidence is not a per-send completion timeline.','Device timing window includes one start gate/setup and final drain; per-send value is amortized over N.']}
        (ROOT/'assembly-review.json').write_text(json.dumps(review,indent=2));state['assembly_review_passed']=True;save()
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

        build=pathlib.Path(state['build_dir']);binary=pathlib.Path(state['artifacts']['ablation'][0]['path']);kernel=pathlib.Path(state['artifacts']['ablation'][1]['path'])
        state['runs']=[];check=ROOT/'check-int8';check.mkdir();idle('pre-check-int8');state['experiment_launched']=True;save()
        rc,out,err,wall=logged('check-int8',['timeout','--kill-after=10s','180s',str(binary),str(kernel),str(smooth),'8','12','--check-int8'],check,210)
        passed=rc==0 and 'INT8_NUMERICS_PASS version=V0 tokens=16' in out and 'int8_version=V0 send_slots=8' in err
        state['runs'].append({'kind':'check','mode':'int8','exit':rc,'wall_seconds':wall,'correctness_passed':passed});save();assert passed,'V0 strict boundary check failed';idle('post-check-int8')
        state['cases']=[]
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
        assert len(state['cases'])==16 and len(state['runs'])==5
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
            changes.append({'format':c['format'],'kind':c['kind'],'tokens':c['tokens'],'old_859_median_us':old['median_us'],'new_7ae_median_us':c['median_us'],'old_minus_new_us':old['median_us']-c['median_us'],'old_minus_new_us_per_token':(old['median_us']-c['median_us'])/c['tokens'],'new_over_old_minus_one_percent':(c['median_us']/old['median_us']-1)*100})
        delta_changes=[{'format':d['format'],'tokens':d['tokens'],'old_859_delta_per_token_us':oldelta[d['format'],d['tokens']]['delta_per_token_us'],'new_7ae_delta_per_token_us':d['delta_per_token_us'],'old_minus_new_delta_per_token_us':oldelta[d['format'],d['tokens']]['delta_per_token_us']-d['delta_per_token_us']} for d in deltas]
        fit_changes=[{'format':f['format'],'old_859_slope_difference_us_per_token':oldfits[f['format']]['slope_difference_us_per_token'],'new_7ae_slope_difference_us_per_token':f['slope_difference_us_per_token'],'old_minus_new_slope_difference_us_per_token':oldfits[f['format']]['slope_difference_us_per_token']-f['slope_difference_us_per_token']} for f in fits]
        state['comparison_to_859']={'cases':changes,'deltas':delta_changes,'fits':fit_changes,'limits':'Sequential single-process aggregate comparisons, not paired randomized trials. Off-path timing drift is retained. Online change cannot be attributed solely to outer V_S without considering measurement variation. Both residual estimates remain quant+input-path cost, not exact overlap.'}
        (ROOT/'comparison-to-859.json').write_text(json.dumps(state['comparison_to_859'],indent=2))
        for filename,rows in [('859-vs-7ae-cases.csv',changes),('859-vs-7ae-deltas.csv',delta_changes),('859-vs-7ae-fits.csv',fit_changes)]:
            with (ROOT/filename).open('w',newline='') as f:w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)

        for filename,rows in [('cases.csv',state['cases']),('comparison.csv',deltas)]:
            with (ROOT/filename).open('w',newline='') as f:w=csv.DictWriter(f,fieldnames=list(rows[0]));w.writeheader();w.writerows(rows)
        state['limitations']=['Difference is online quantization plus input-path residual, not causal pure quantization cost or exact hidden fraction.','Same8192wire bytes and sharedpack480->512,8slots,MTE3/native comm; on/off input paths differ.','On reads14336BF16 bytes/token plus28672Smooth forINT8; off reads7680logical prequantized bytes/token.','Off also omits online payload zeroing and quantization synchronizations; CPU payload generation/upload excluded from timing.','Each CLI validates all four N after timing, final received outputs; transfer additionally verifies7680logical bytes/token.','Five warmups and20samples perN in one process perCLI; aggregates only, not per-sample raw timestamps.','Linear fits use four N medians and report residuals; slope difference/startup reduction is an approximation.','Purequant d852 numbers are a separate scope and must not be divided/subtracted to invent exact hidden ratios.','Online payload initialization remains once; this ablation change only removes outer V_S with no Scalar consumer. Main and ablation input-buffer counts still differ.','Main already has V_S/S_V; they are not described as wholly artificial ablation synchronization.','Earlier residuals are online+input-path incremental time, not evidence of no overlap.','Wait V_MTE3 executes on MTE3 waiting for Vector; it is not by itself a Scalar completion wait.','Single AIV can overlap independent pipelines. Coeff copy is enqueued after both same-MTE2 input/Smooth transfers; no unsupported race claim.','Local HardEvent cannot be used to synchronize different AIVs.']
        for item in manifest['files']:assert blob((source/item['path']).read_bytes())==item['new_blob'],'Source changed during study'
        (ROOT/'summary.json').write_text(json.dumps({k:state[k] for k in ['sha','devices','study','cases','deltas','fits','comparison_to_859','limitations']},indent=2))
        

        # Separate ABI32 UB-ready send service measurement, one Host process.
        mhost=pathlib.Path(state['artifacts']['mte_only'][0]['path']);mker=pathlib.Path(state['artifacts']['mte_only'][1]['path']);work=ROOT/'mte-only';work.mkdir();idle('pre-mte-only')
        rc,out,err,wall=logged('mte-only',['timeout','--kill-after=10s','180s',str(mhost),str(mker),'8','12'],work,210)
        lines=[x for x in out.splitlines() if x.startswith('tokens,wire_bytes,') or re.match(r'^(16|32|64|128),',x)];rows=list(csv.DictReader(io.StringIO('\n'.join(lines))))
        passed=rc==0 and len(rows)==4 and [int(x['tokens']) for x in rows]==[16,32,64,128] and all(int(x['wire_bytes'])==int(x['tokens'])*8192 and float(x['loop_cycles_min'])>0 for x in rows) and 'assumed_product_rule_1GHz' in err
        state['runs'].append({'kind':'mte_only','exit':rc,'wall_seconds':wall,'correctness_passed':passed,'command':state['last_command'],'csv':lines});save();assert passed,'MTE-only timing/full-byte check failed';idle('post-mte-only')
        (work/'raw-host-output.csv').write_text('\n'.join(lines)+'\n');state['mte_only_cases']=[{k:int(v) if k in ['tokens','wire_bytes'] else float(v) for k,v in x.items()} for x in rows]
        mfit=fit([(x['tokens'],x['loop_cycles_median']/1000) for x in state['mte_only_cases']]);state['mte_only_fit_assuming_1GHz']=mfit
        state['mte_only_limits']=['Immutable8192B UB source; loop has only repeated remote writes plus scalar issue/control; no quant, Vector pack, per-token MTE2, or send-slot overwrite.','Loop counter window includes once-per-launch start gate/setup and final drain. It measures amortized bulk send service, not isolated instruction latency.','SYS_CNT1GHz assumed, raw loop-cycle aggregates retained; slope reported under that assumption.','Receiver is poisoned and every received byte checked after each launch by Host; no receive kernel is launched.','ACL full-kernel time includes preload/timing copyout and is secondary.','Standalone MTE service vs standalone quant timing does not by itself prove exact hiding in a combined pipeline.']
        (ROOT/'mte-only-fit.json').write_text(json.dumps(mfit,indent=2))
        with (ROOT/'mte-only-cases.csv').open('w',newline='') as f:w=csv.DictWriter(f,fieldnames=list(state['mte_only_cases'][0]));w.writeheader();w.writerows(state['mte_only_cases'])
        for item in manifest['files']:assert sha(source/item['path'])==item['sha256'],'Source changed during run'
        state.update(status='PASS',experiment_exit=0);save()
        (ROOT/'summary.json').write_text(json.dumps({k:state[k] for k in ['sha','devices','study','cases','deltas','fits','comparison_to_859','mte_only_cases','mte_only_fit_assuming_1GHz','limitations','mte_only_limits']},indent=2))
    except Exception as exc:
        state.update(status='STOPPED',error=type(exc).__name__+': '+str(exc)[:500]);save()
    print(json.dumps({k:v for k,v in state.items() if k not in ['assembly','source_composition','previous_artifacts','smooth_metadata']}))
if __name__=='__main__':main()

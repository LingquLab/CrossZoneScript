"""One isolated BS128 correctness diagnostic, with the standard idle admission."""
import json,runpy,subprocess
from pathlib import Path
HERE=Path(__file__).resolve().parent
find_ssh=runpy.run_path(str(HERE.parent/'step1/transport.py'))['find_ssh']
PREP=r'''
import json,shutil
from pathlib import Path
old=Path('/root/deepep-build-validation/ep16-wave-jitfix-465ae5f-host81-bs128-v1')
root=Path('/root/deepep-build-validation/ep16-wave-scalar-compute-trace-465ae5f-host81-bs128-v1')
assert not root.exists(),'Numeric diagnostic exists; inspect saved evidence without replay'
prior=json.loads((old/'benchmark-receipt.json').read_text());assert prior['status']=='FAIL' and not prior.get('active')
root.mkdir();cfg=json.loads((old/'config.json').read_text());cfg['root']=str(root)
(root/'config.json').write_text(json.dumps(cfg,indent=2))
p=json.loads((old/'prepare-receipt.json').read_text());assert p['status']=='PREPARED'
harness=root/'harness';shutil.copytree(Path(p['harness']).parents[1],harness/'tests')
entry=harness/'tests/ubx/test_combine.py';text=entry.read_text()
needle='            wave = None\n            if wave_mode:'
assert text.count(needle)==1
text=text.replace(needle,'            if wave_mode:\n                from wave_numeric_probe import dispatch_expert_probe\n                reference.agree_check(lambda: dispatch_expert_probe(torch, recv, handle, expert, routes, reference, args, rank), args, rank)\n'+needle)
needle='    reference.agree_check(lambda: torch.testing.assert_close(eager.cpu(), expected, **tolerance), args, rank)'
assert text.count(needle)==1
text=text.replace(needle,'    if wave is not None:\n        from wave_numeric_probe import output_probe\n        output_probe(torch, eager, expected, args, rank, wave, reference, handle)\n'+needle)
entry.write_text(text);(entry.parent/'wave_numeric_probe.py').write_text(PROBE)
fixture=entry.parent/'wave_combine_fixture.py';fixture_text=fixture.read_text()
needle='        return WaveAdapter(wave, registered, output, runtime.stream)'
assert fixture_text.count(needle)==1
fixture_text=fixture_text.replace(needle,'        from wave_numeric_probe import registered_probe\n        registered_probe(torch, registered, expert[:valid_rows], args, rank)\n'+needle)
fixture.write_text(fixture_text)
runtime=root/'wave-runtime'
shutil.copytree(Path(p['runtimes']['wave']['python']).parents[1],runtime,symlinks=True)
header=runtime/'lib/python3.11/site-packages/deep_ep/include/deep_ep/impls/ep/ubx_combine_ep16_wave_kernel.hpp'
before=header.read_text();after=before
needle='        Read(descriptor_,reinterpret_cast<uint64_t>(tasks_+index),sizeof(Task));'
assert after.count(needle)==1;after=after.replace(needle,needle+'\n        PipeBarrier<PIPE_ALL>();')
needle='            Read(input,source,kRowBytes);'
assert after.count(needle)==1;after=after.replace(needle,needle+'\n            PipeBarrier<PIPE_ALL>();')
after=after.replace('PipeBarrier<PIPE_V>();','PipeBarrier<PIPE_ALL>();')
after=after.replace('            Fence<HardEvent::V_MTE2>();','            PipeBarrier<PIPE_ALL>(); Fence<HardEvent::V_MTE2>();')
needle='        Store((raw ? input : out).template ReinterpretCast<uint8_t>(),destination,kRowBytes);'
assert after.count(needle)==1;after=after.replace(needle,'        PipeBarrier<PIPE_ALL>();\n'+needle)
trace='        const bool trace=final && t->sourceToken==0;\n        const uint64_t traceBase=base_+l_.control+1536*1024;\n        if(trace) { Store(descriptor_,traceBase,sizeof(Task)); Fence<HardEvent::MTE3_S>(); }\n'
needle='        auto input=ub_.ReinterpretCast<bfloat16_t>();'
assert after.count(needle)==1;after=after.replace(needle,trace+needle)
needle='            if (raw) break;'
assert after.count(needle)==1;after=after.replace(needle,'            if(trace) {\n                PipeBarrier<PIPE_ALL>();\n                Store(input.ReinterpretCast<uint8_t>(),traceBase+256+k*512,32);\n                Fence<HardEvent::MTE3_S>();\n                union { float f; uint32_t u; } value; value.f=t->inputs[k].weight;\n                for(uint32_t j=0;j<4;++j) marker_.SetValue(j,uint64_t(value.u));\n                Fence<HardEvent::S_MTE3>();\n                Store(marker_.ReinterpretCast<uint8_t>(),traceBase+256+k*512+192,32);\n                Fence<HardEvent::MTE3_S>();\n            }\n'+needle)
needle='            if (k==0) Muls(sum,cast,t->inputs[k].weight,kHidden);'
assert after.count(needle)==1;after=after.replace(needle,'            if(trace) {\n                PipeBarrier<PIPE_ALL>();\n                Store(cast.ReinterpretCast<uint8_t>(),traceBase+256+k*512+64,32);\n                Fence<HardEvent::MTE3_S>();\n            }\n'+needle)
needle='            PipeBarrier<PIPE_ALL>(); Fence<HardEvent::V_MTE2>();'
assert after.count(needle)==1;after=after.replace(needle,'            if(trace) {\n                PipeBarrier<PIPE_ALL>();\n                Store(sum.ReinterpretCast<uint8_t>(),traceBase+256+k*512+128,32);\n                Fence<HardEvent::MTE3_S>();\n            }\n'+needle)
needle='        uint64_t destination;'
assert after.count(needle)==1;after=after.replace(needle,'        if(trace) {\n            PipeBarrier<PIPE_ALL>();\n            Store(out.ReinterpretCast<uint8_t>(),traceBase+4608,32);\n            Fence<HardEvent::MTE3_S>();\n        }\n'+needle)
needle='            if (k==0) Muls(sum,cast,t->inputs[k].weight,kHidden);'
assert after.count(needle)==1
# Materialize the UB field before crossing the API's scalar-reference boundary.
after=after.replace(needle,'            const float scalarWeight=t->inputs[k].weight;\n            if (k==0) Muls(sum,cast,scalarWeight,kHidden);')
after=after.replace('Muls(product,cast,t->inputs[k].weight,kHidden);','Muls(product,cast,scalarWeight,kHidden);')
assert after!=before;header.write_text(after)
import hashlib
p['runtimes']=dict(p['runtimes']);p['runtimes']['wave']=dict(p['runtimes']['wave'],python=str(runtime/'bin/python'),diagnostic_header_sha256=hashlib.sha256(after.encode()).hexdigest(),diagnostic_variant='materialized_scalar_token0_trace')
p.update(root=str(root),harness=str(entry),diagnostic_only=True)
(root/'prepare-receipt.json').write_text(json.dumps(p,indent=2))
'''
remote=(HERE/'remote_run_five_bench.py').read_text()
remote=remote.replace("'--require-clock-alignment','--output'","'--require-clock-alignment','--check-only','--output'")
remote=remote.replace("  cases=list(output.glob('bs-*-rank-mean.json'));assert len(cases)==1", "  state['status']='CHECK_ONLY_PASS';save();break\n  cases=list(output.glob('bs-*-rank-mean.json'));assert len(cases)==1")
remote=remote.replace("sys.exit(0 if state['status'] in ('PASS','SUBSET_PASS') else 1)","sys.exit(0 if state['status'] in ('PASS','SUBSET_PASS','CHECK_ONLY_PASS') else 1)")
code='PROBE='+repr((HERE/'wave_numeric_probe.py').read_text())+'\n'+PREP+'\nVERSIONS=["direct"]\nROOT='+repr('/root/deepep-build-validation/ep16-wave-scalar-compute-trace-465ae5f-host81-bs128-v1')+'\nCHECKER='+repr((HERE/'check_npu_status.py').read_text())+'\n'+remote
q=subprocess.run([*find_ssh('90.90.93.81'),'python3 -'],input=code,capture_output=True,text=True,timeout=1200)
Path('wave-scalar-trace.stdout.log').write_text(q.stdout);Path('wave-scalar-trace.stderr.log').write_text(q.stderr)
# A failed correctness assertion is expected evidence, preserved for a separate read.
assert q.returncode==0,'Numerical diagnostic incomplete or correctness failed; inspect saved diagnostic files and active state without replay'
print(q.stdout.strip())

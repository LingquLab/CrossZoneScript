"""Reuse the tested PR5 link-fix snapshot and SDK; prepare all kernels before resource polling."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime,timezone
import hashlib
import json
from pathlib import Path

from transport import BASE,WORK,ROOT,TASK,CONTAINER,COMMIT,HOSTS,rpc,inside,copy,stage_files,command
from run import inventory


def main():
    WORK.mkdir(parents=True,exist_ok=True)
    state_path=WORK/'prepare-state.json'
    state=dict(stage='prepare_pr5',pass_=False,commit=COMMIT,base_commit='fff59f1c8ef7cc5193d9e4d4e96e5bb8f3a6c0e6',
               fix_branch='codex/pr5-combine-bank-link-fix',pr_source_modified=False,
               test_started=False,npu_operator_launched=False,occupancy_checked=False,state_path=str(state_path),
               parameters=dict(world=16,bs=256,topk=6,num_experts=384,experts_per_rank=24,hidden=5120,
                    intermediate_hidden=2304,shared_experts=1,routing='balanced',timer=False,
                    warmups=50,iterations=50,clock_alignment=True,clock_align_lead_us=200000),
               sdk_commit='e18c5d64fe1371838528624ebe86d7c611e2f1d1',sdk_base_commit='365cb557d05ffa9d94e5d04b41596d08a3df0385')
    def save():
        state['observed_at_utc']=datetime.now(timezone.utc).isoformat()
        state_path.write_text(json.dumps(state,indent=2))
    try:
        previous=json.loads((BASE/'pr5-bank-link-fix-70e9921/state.json').read_text())
        assert previous['pass_'] and previous['commit']==COMMIT
        assert previous['build_result']['native_sha256']=='a690eb1e5bd8c7a856f24118bf246d483b91208d22f171b0ea352a8eca8b5745'
        source=BASE/'pc-source/DeepGEMM-Ascend'
        try:command(['git','-C',str(source),'cat-file','-e',COMMIT+'^{commit}'])
        except RuntimeError:
            command(['git','-c','http.sslVerify=false','-C',str(source),'fetch','--no-tags','https://github.com/SilentEmotion/DeepGEMM-Ascend.git',COMMIT],180)
        names=['csrc/apis/mega_moe.hpp','csrc/apis/tilexr_clock.hpp','csrc/backends/tilexr_dispatch.hpp',
               'csrc/jit_kernels/mega_moe.hpp','csrc/jit_kernels/clock_align.hpp',
               'deep_gemm/include/deep_gemm/ep64_dispatch/layout.hpp','deep_gemm/include/deep_gemm/ep64_dispatch/mega_moe.hpp',
               'deep_gemm/include/deep_gemm/ep64_dispatch/combine_layout.hpp','deep_gemm/include/deep_gemm/ep64_dispatch/combine_tilexr.hpp',
               'deep_gemm/include/deep_gemm/ep64_dispatch/comm.hpp','deep_gemm/include/deep_gemm/ep64_dispatch/tilexr_channel.hpp',
               'deep_gemm/include/deep_gemm/ep64_dispatch/tilexr_queue.hpp','deep_gemm/include/deep_gemm/ep64_dispatch/token_writer_tilexr.hpp',
               'deep_gemm/include/deep_gemm/layout/mega_moe.hpp','deep_gemm/include/deep_gemm/clock_align.hpp',
               'deep_gemm/mega/clock_align.py','deep_gemm/mega/timer.py','deep_gemm/mega/inference.py',
               'tests/test_mega_moe.py','tests/megamoe_tilexr_dispatch.py','tests/megamoe_tilexr_timing.py',
               'tests/megamoe_tilexr_control.py','tests/megamoe_domains.py','deep_gemm/__init__.py','setup.py']
        contracts={name:hashlib.sha256(command(['git','-C',str(source),'show',COMMIT+':'+name])).hexdigest() for name in names}
        state['source_contract_sha256']=contracts
        with ThreadPoolExecutor(max_workers=7) as pool:values=list(pool.map(inventory,HOSTS))
        state['runtime_inventory']=[dict(host=h,**v) for h,v in zip(HOSTS,values)]
        state['running_container_hosts']=[h for h,v in zip(HOSTS,values) if v['container_running']]
        save();assert '141.61.94.99' in state['running_container_hosts'],'Existing build container unavailable'
        directory=Path(__file__).parent
        stage_files('141.61.94.99',[(directory/name,TASK+'/'+name) for name in ('offline_cache.py','cache_tools.py','sdk_check.py')])
        cfg=dict(task=TASK,commit=COMMIT,contracts=contracts,prior_snapshot=previous['build_result']['snapshot'],
                 native_sha256=previous['build_result']['native_sha256'])
        program=(directory/'prepare_server.py').read_text().replace('CFG = {}','CFG = '+repr(cfg),1)
        result=inside('141.61.94.99',program,850,shell=True)
        state['build_result']=result
        assert result['pass_'],'PR5 offline preparation failed; see build-result.json'
        remote_archive='/tmp/codex-pr5-70e9921-16p-e384-align50-prepared.tar.gz'
        rpc('141.61.94.99','import subprocess,json\n'+
            f'p=subprocess.run(["docker","cp",{CONTAINER+":"+result["archive"]!r},{remote_archive!r}],capture_output=True,text=True,timeout=60)\n'+
            'assert p.returncode==0,p.stderr[-600:]\nprint(json.dumps(dict(pass_=True)))\n',75)
        archive=WORK/'prepared-runtime.tar.gz';copy('root@141.61.94.99:'+remote_archive,archive)
        assert hashlib.sha256(archive.read_bytes()).hexdigest()==result['archive_sha256']
        state.update(stage='pr5_host_and_aligned_device_ready',pass_=True,pc_runtime_archive=str(archive))
        save();print(json.dumps({k:v for k,v in state.items() if k!='source_contract_sha256'}));return 0
    except Exception as exc:
        state.update(failed_stage=state['stage'],stage='preparation_incomplete',error_type=type(exc).__name__,error=str(exc)[-1200:])
        save();print(json.dumps({k:v for k,v in state.items() if k!='source_contract_sha256'}));return 1


if __name__=='__main__':raise SystemExit(main())

"""Build an isolated diagnostic wheel, preserving the measured installation."""
import argparse
import hashlib
import json
import os
import pathlib
import re
import subprocess
import sys
BASE=pathlib.Path('/root/cross-zone/f64d4494-df67-4390-94f1-cee9a1436f69/latest-a83011cb7e8a')
SHA='83e4ce0225c33949426ad562b695d26d79d115ed'
REPO=BASE/'DeepEP'
ROOT=BASE/'profile-83e4ce0-11'
PYTHON=ROOT/'.venv/bin/python'
RUN='ubx_bs32_ep32_83e4ce0_stages_11'
def step(argv,label,timeout,cwd=REPO,env=None):
    with (ROOT/(label+'.stdout')).open('wb') as out,(ROOT/(label+'.stderr')).open('wb') as err:
        subprocess.run(list(map(str,argv)),cwd=cwd,stdout=out,stderr=err,timeout=timeout,check=True,env=env)
def build():
    ROOT.mkdir(exist_ok=False)
    assert subprocess.check_output(['git','-C',str(REPO),'rev-parse','HEAD'],text=True).strip()==SHA
    os.environ.update(DEEPEP_NPU_ARCH='Ascend950',CMAKE_BUILD_PARALLEL_LEVEL='4',DEEPEP_BUILD_MEGAMOE='OFF',DEEPEP_BUILD_EP_GMM_FUSED='OFF',DEEPEP_LL_REFERENCE_PROFILE='ON',PYTHONDONTWRITEBYTECODE='1')
    os.environ['PATH']=str(BASE/'.venv/bin')+os.pathsep+os.environ.get('PATH','')
    for name in ('SHMEM_ROOT','CATLASS_ROOT'):os.environ.pop(name,None)
    wheels=ROOT/'wheels';wheels.mkdir()
    step([BASE/'.venv/bin/python','-m','pip','wheel','--no-index','--no-build-isolation','--no-deps','-v','.', '-w',wheels],'build',1400)
    wheel,=wheels.glob('*.whl')
    result={'revision':SHA,'wheel':str(wheel),'wheel_sha256':hashlib.sha256(wheel.read_bytes()).hexdigest(),'reference_profile':True}
    (ROOT/'wheel.json').write_text(json.dumps(result))
    print(json.dumps(result),flush=True)
def instrument(text):
    changes=[
      ('        PublishRoutes(ctx, ub, mem, pending);','        PublishRoutes(ctx, ub, mem, pending);\n#ifdef DEEPEP_LL_REFERENCE_PROFILE\n        ctx.profile->Detail(112U, ctx.profile->Clock());\n#endif'),
      ('        SendPayloads(ctx, ub, mem, pending);','        SendPayloads(ctx, ub, mem, pending);\n#ifdef DEEPEP_LL_REFERENCE_PROFILE\n        ctx.profile->Detail(114U, ctx.profile->Clock());\n#endif'),
      ('        Relay(ctx, ub, mem);','        Relay(ctx, ub, mem);\n#ifdef DEEPEP_LL_REFERENCE_PROFILE\n        ctx.profile->Detail(115U, ctx.profile->Clock());\n#endif'),
      ('    for (uint32_t host = 0U; host < mem.ranks / 16U; ++host) {','''#ifdef DEEPEP_LL_REFERENCE_PROFILE
    ctx.profile->Detail(113U, ctx.profile->Clock());
    uint64_t pairTicks = 0U;
#endif
    for (uint32_t host = 0U; host < mem.ranks / 16U; ++host) {'''),
      ('                const auto pair = ubx::NextPair(routes, cursor, ctx.num_tokens, Layout::kNumTopk,\n                                                localExperts, host, group);','''#ifdef DEEPEP_LL_REFERENCE_PROFILE
                const uint64_t pairStart = ctx.profile->Clock();
#endif
                const auto pair = ubx::NextPair(routes, cursor, ctx.num_tokens, Layout::kNumTopk,
                                                localExperts, host, group);
#ifdef DEEPEP_LL_REFERENCE_PROFILE
                pairTicks += ctx.profile->Clock() - pairStart;
#endif'''),
      ('template <class Layout>\n__aicore__ inline void Relay(','''template <class Layout>
__aicore__ inline void Relay('''),
    ]
    for old,new in changes:
        assert text.count(old)==1,old[:90]
        text=text.replace(old,new)
    marker='''        }
    }
}

template <class Layout>
__aicore__ inline void Relay'''
    assert text.count(marker)==1
    text=text.replace(marker,'''        }
    }
#ifdef DEEPEP_LL_REFERENCE_PROFILE
    ctx.profile->Detail(124U, pairTicks);
#endif
}

template <class Layout>
__aicore__ inline void Relay''')
    # Keep inner-loop timing accumulated in scalar registers; export once per core.
    marker='    uint32_t owner = 0U;'
    assert text.count(marker)==1
    text=text.replace(marker,'''    uint32_t owner = 0U;
#ifdef DEEPEP_LL_REFERENCE_PROFILE
    uint64_t routeTicks=0U, pairTicks=0U, waitTicks=0U, deliverTicks=0U;
#endif''')
    marker='        const uint32_t tokens = LoadRoutes(ctx, ub, mem, source);'
    # Appears in PlanCounts as well: only patch the Relay suffix.
    start=text.index('__aicore__ inline void Relay(')
    prefix,suffix=text[:start],text[start:]
    assert suffix.count(marker)==1
    suffix=suffix.replace(marker,'''#ifdef DEEPEP_LL_REFERENCE_PROFILE
        uint64_t stamp=ctx.profile->Clock();
#endif
        const uint32_t tokens = LoadRoutes(ctx, ub, mem, source);
#ifdef DEEPEP_LL_REFERENCE_PROFILE
        routeTicks+=ctx.profile->Clock()-stamp;
#endif''')
    marker='            const auto pair = ubx::NextPair(routes, cursor, tokens, Layout::kNumTopk, localExperts, host, group);'
    assert suffix.count(marker)==1
    suffix=suffix.replace(marker,'''#ifdef DEEPEP_LL_REFERENCE_PROFILE
            stamp=ctx.profile->Clock();
#endif
'''+marker+'''
#ifdef DEEPEP_LL_REFERENCE_PROFILE
            pairTicks+=ctx.profile->Clock()-stamp;
#endif''')
    marker='            Wait(packet + ubx::kTokenReserve - 32U, scratch, ctx.ubx_epoch);'
    suffix=suffix.replace(marker,'''#ifdef DEEPEP_LL_REFERENCE_PROFILE
            stamp=ctx.profile->Clock();
#endif
'''+marker)
    marker='            for (uint32_t i = 0U; i < pair.count; ++i) {'
    assert suffix.count(marker)==1
    suffix=suffix.replace(marker,'''#ifdef DEEPEP_LL_REFERENCE_PROFILE
            waitTicks+=ctx.profile->Clock()-stamp;
            stamp=ctx.profile->Clock();
#endif
'''+marker)
    marker='''                Deliver(ctx, ub, source, i ? pair.second : pair.first, host, group, true);
            }'''
    suffix=suffix.replace(marker,marker+'''
#ifdef DEEPEP_LL_REFERENCE_PROFILE
            deliverTicks+=ctx.profile->Clock()-stamp;
#endif''')
    marker='''}

template <class Layout>
__aicore__ inline void Run'''
    assert suffix.count(marker)==1
    suffix=suffix.replace(marker,'''#ifdef DEEPEP_LL_REFERENCE_PROFILE
    ctx.profile->Detail(120U,routeTicks); ctx.profile->Detail(121U,pairTicks);
    ctx.profile->Detail(122U,waitTicks); ctx.profile->Detail(123U,deliverTicks);
#endif
}

template <class Layout>
__aicore__ inline void Run''')
    return prefix+suffix

def install(gid):
    ROOT.mkdir(exist_ok=True)
    manifest=json.loads((ROOT/'wheel.json').read_text());wheel=pathlib.Path(manifest['wheel'])
    assert manifest['revision']==SHA and hashlib.sha256(wheel.read_bytes()).hexdigest()==manifest['wheel_sha256']
    assert not PYTHON.exists(),'isolated profile installation already exists'
    step([sys.executable,'-m','venv','--system-site-packages',ROOT/'.venv'],'venv',60)
    step([PYTHON,'-m','pip','install','--no-index','--no-deps','--force-reinstall',wheel],'install',120)
    package=ROOT/'.venv/lib/python3.11/site-packages/deep_ep'
    assert json.loads((package/'_build_info.json').read_text())['ll_reference_profile'] is True
    header=package/'_kernel_src/shmem/src/device/gm2gm/engine/rdma_backends/rdma_device_backend_hns_1825.hpp'
    text=header.read_text();old='constexpr uint32_t ACLSHMEMI_HNS_1825_SQ_DB_SGID_IDX = 1;'
    assert text.count(old)==1
    header.write_text(text.replace(old,old.replace('= 1;','= '+str(gid)+';')))
    ubx=package/'include/deep_ep/impls/ep/ubx_dispatch.hpp'
    original=ubx.read_text();(ROOT/'original-ubx_dispatch.hpp').write_text(original)
    ubx.write_text(instrument(original))
    (ROOT/'instrumentation.json').write_text(json.dumps({'revision':SHA,'gid':gid,'ubx_before_sha256':hashlib.sha256(original.encode()).hexdigest(),'ubx_after_sha256':hashlib.sha256(ubx.read_bytes()).hexdigest(),'words':{'112':'after_publish_routes','113':'after_local_fanout','114':'after_payload_puts','115':'after_relay','120':'relay_route_load_ticks','121':'relay_pair_scan_ticks','122':'relay_landing_wait_ticks','123':'relay_deliver_ticks','124':'sender_pair_scan_ticks'}}))
    entry=BASE/'ops/profile83_entry.py'
    assert not entry.exists()
    source=(REPO/'tests/elastic/test_ep_low_latency.py').read_text()
    source=source.replace('PROJECT_ROOT = Path(__file__).resolve().parents[2]', 'PROJECT_ROOT = Path('+repr(str(REPO))+')')
    entry.write_text('import profile83_hook\n'+source)
    print(json.dumps({'installed':True,'revision':SHA,'gid':gid,'profile_root':str(ROOT)}),flush=True)
def test(node):
    r=subprocess.run(['npu-smi','info'],capture_output=True,text=True,check=True,timeout=30)
    assert sorted({int(n) for n in re.findall(r'No running processes found in NPU\s+(\d+)',r.stdout)})==list(range(16)),'devices occupied; no capture started'
    assert not (ROOT/'test-receipt.json').exists()
    old=json.loads((BASE/'quick-perf-test-receipt.json').read_text())
    command=list(old['command']);command[0]=str(PYTHON);command[1]=str(BASE/'ops/profile83_entry.py')
    command[command.index('--node-rank')+1]=str(node)
    command[command.index('--run-name')+1]=RUN
    command[command.index('--output-dir')+1]=str(ROOT/'results')
    command+=['--ll-reference-profile','--ll-timer-iters','5']
    env=dict(os.environ);env.update(EP_JIT_CACHE_DIR=str(ROOT/('jit-cache-node'+str(node))),EP_JIT_PRINT_COMPILER_COMMAND='1',ASCEND_RT_VISIBLE_DEVICES=','.join(map(str,range(16))),DEEPEP_LL_BACKEND='rdma',PYTHONDONTWRITEBYTECODE='1')
    for name in ('RANK','WORLD_SIZE','LOCAL_RANK','LOCAL_WORLD_SIZE','TORCHELASTIC_RUN_ID','PYTHONPATH','SHMEM_ROOT'):env.pop(name,None)
    env['PATH']=str(PYTHON.parent)+os.pathsep+env.get('PATH','')
    import resource,signal
    soft,hard=resource.getrlimit(resource.RLIMIT_NOFILE)
    if soft<65536:resource.setrlimit(resource.RLIMIT_NOFILE,(65536,hard))
    receipt={'revision':SHA,'node_rank':node,'command':command}
    with (ROOT/'test.stdout').open('wb') as out,(ROOT/'test.stderr').open('wb') as err:
        process=subprocess.Popen(command,cwd=ROOT,env=env,stdout=out,stderr=err,start_new_session=True)
        receipt['pid']=process.pid;(ROOT/'test-receipt.json').write_text(json.dumps(receipt))
        try:receipt['exit_code']=process.wait(timeout=1100)
        except subprocess.TimeoutExpired:
            os.killpg(process.pid,signal.SIGTERM)
            try:process.wait(timeout=20)
            except subprocess.TimeoutExpired:os.killpg(process.pid,signal.SIGKILL);process.wait(timeout=20)
            receipt['exit_code']=process.returncode;receipt['timed_out']=True
    (ROOT/'test-result.json').write_text(json.dumps(receipt))
    assert receipt['exit_code']==0 and not receipt.get('timed_out'),'capture failed; inspect saved evidence'
    print(json.dumps({'tested':True,'revision':SHA,'node_rank':node,'exit_code':0}),flush=True)
if __name__=='__main__':
    p=argparse.ArgumentParser();p.add_argument('mode',choices=['build','install','test']);p.add_argument('--gid',type=int);p.add_argument('--node',type=int);a=p.parse_args()
    if a.mode=='install':install(a.gid)
    elif a.mode=='test':test(a.node)
    else:build()

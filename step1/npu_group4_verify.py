"""Strict Direct smoke/full correctness, no timing claims from API envelopes."""
import argparse
import json
import os
from pathlib import Path
from reference import *
import group4_reference as g4


def worker(rank,args):
    import torch
    import torch_npu
    import deep_ep
    from deep_ep._store import StoreGroup
    from deep_ep._runtime import runtime_of
    torch.npu.set_device(rank);torch.set_num_threads(1)
    os.environ.update(RANK=str(rank),WORLD_SIZE='16',MASTER_ADDR='127.0.0.1',MASTER_PORT='29901',DEEPEP_SHMEM_ENDPOINT='tcp://127.0.0.1:29902',DEEPEP_LL_BACKEND='rdma',DEEPEP_UBX_EP16_COMBINE_META='1',DEEPEP_UBX_EP16_COMBINE_PATH='group4',DEEPEP_UBX_EP16_COMBINE_MODE='v2')
    group=StoreGroup.from_env(timeout=120,standalone=True,namespace='group4_'+args.phase)
    buf=None;results={}
    try:
        buf=deep_ep.ElasticBuffer(group=group,num_bytes=8<<30,num_max_tokens_per_rank=128,hidden=0,num_topk=0,explicitly_destroy=True,num_cpu_timeout_secs=120,use_1g_huge_pages=False)
        def prepare(bs,seed,routes=None,cpu_sync=False,mutate=False):
            routes=make_balanced_routes(bs,seed) if routes is None else routes
            weights=make_weights(bs,seed,signed=bool(seed%2))
            x,sc=make_fp8_input(rank,bs)
            wn=weights[rank].contiguous().npu()
            recv,_,_,handle,event=buf.dispatch((x.npu(),sc.npu()),topk_idx=torch.tensor(routes[rank],dtype=torch.int64,device=f'npu:{rank}'),topk_weights=wn,num_experts=384,num_max_tokens_per_rank=128,do_expand=True,do_cpu_sync=cpu_sync,do_handle_copy=True)
            event.current_stream_wait();torch.npu.synchronize()
            if mutate:wn.fill_(float('nan'));torch.npu.synchronize()
            eo,rows=run_expert_gemm_from_entries(recv[0],routes,rank,bs)
            assert rows==int(handle.send_counts[-1].item())
            golden=cpu_golden_combine(routes,weights,x,rank,bs)
            exp,sp,pp=cpu_oracle_metadata(routes,weights,rank,bs)
            actual=[[v&0xffffffff for v in r] for r in handle.ubx_row_meta[:rows].cpu().tolist()]
            assert [tuple(r[:5]) for r in actual]==exp
            assert [v&0xffffffff for v in handle.ubx_source_plan.cpu().tolist()]==sp
            assert [v&0xffffffff for v in handle.ubx_pair_plan.cpu().tolist()]==pp
            assert handle.ubx_combine_meta_version==2
            for row,(source,token,k,weight,expert) in zip(actual,exp):
                masks=lanes=0
                for slot,e in enumerate(routes[source][token]):
                    if not 0<=e<384:continue
                    g=e//96
                    if not ((masks>>(g*8))&255):lanes|=((e//24)&3)<<(g*2)
                    masks|=(1<<slot)<<(g*8)
                assert row[5:]==[masks,lanes,0x47525034]
            protocol=g4.golden(routes,weights,x,rank,bs,expert_surrogate_row)
            return eo,handle,protocol,golden
        def check(name,prepared,negative=False):
            eo,h,g,model=prepared
            if negative:eo=-eo;g=-g;model=-model
            out,rw,event=buf.combine(eo,h,topk_weights=None)
            event.current_stream_wait();torch.npu.synchronize()
            assert rw is None
            stats=compare_bf16(out.cpu(),g)
            assert stats['nan_inf']==0 and stats['max_abs']==0,(rank,name,stats)
            results[name]=dict(protocol=stats,model=g4.model_metrics(out.cpu(),model))
        initial=prepare(32,1,mutate=True)
        check('bs32_first',initial);check('bs32_repeat',initial)
        check('bs32_bank_reuse_changed_payload',initial,negative=True)
        check('bs32_second_bank_reuse',initial)
        if args.phase=='full':
            for seed in (1,):
                for bs in (32,64,128):check(f'seed{seed}_bs{bs}',prepare(bs,seed,mutate=True))
            check('invalid_nan_capacity',prepare(32,10,make_all_invalid_routes(32)))
            check('invalid_nan_zero_rows',prepare(32,10,make_all_invalid_routes(32),cpu_sync=True))
            check('pair_heavy_signed',prepare(32,11,make_pair_heavy_routes(32,11)))
            single=[[([s*24]+[-1]*7) for _ in range(32)] for s in range(16)]
            check('single_assignment',prepare(32,12,single))
            hotspot=[[[k for k in range(8)] for _ in range(32)] for _ in range(16)]
            check('all_experts_one_rank',prepare(32,13,hotspot))
            local=[[[s*24+k for k in range(8)] for _ in range(32)] for s in range(16)]
            check('all_self',prepare(32,14,local))
            check('different_expert_output',initial,negative=True)
            a=prepare(32,15,mutate=True);b=prepare(128,16,mutate=True)
            check('old_handle_after_dispatch',a);check('new_handle',b)
            check('exact_rows',prepare(32,17,cpu_sync=True))
            batch=[prepare(bs,100+i,mutate=True) for i,bs in enumerate((32,128,64,32,128,64))]
            stream=runtime_of(buf).stream
            graph=torch.npu.NPUGraph();kept=[]
            with torch.npu.graph(graph,stream=stream):
                for eo,h,g,model in batch:kept.append(buf.combine(eo,h,topk_weights=None))
            torch.npu.synchronize()
            for _ in range(10):
                with torch.npu.stream(stream):graph.replay()
                torch.npu.synchronize()
                for i,(_,_,golden,model) in enumerate(batch):
                    stats=compare_bf16(kept[i][0].cpu(),golden)
                    assert stats['nan_inf']==0 and stats['max_abs']==0,('mixed_graph',i,stats)
            results['mixed_bs_60_graph_rounds']={'max_abs':0,'nan_inf':0}
            del graph,kept
            # Captured constant-shape graphs also exercise50back-to-back calls.
            for bs in (32,64,128):
                prepared=prepare(bs,600+bs)
                eo,h,g,model=prepared;graph=torch.npu.NPUGraph();kept=[]
                with torch.npu.graph(graph,stream=stream):
                    for _ in range(50):kept.append(buf.combine(eo,h,topk_weights=None))
                torch.npu.synchronize()
                with torch.npu.stream(stream):graph.replay()
                torch.npu.synchronize()
                stats=compare_bf16(kept[-1][0].cpu(),g)
                assert stats['nan_inf']==0 and stats['max_abs']==0,('graph50',bs,stats)
                results[f'graph50_bs{bs}']=stats
                del graph,kept
        all_results=group.all_gather(results,'done_results')
        if rank==0:Path(args.out).write_text(json.dumps({'pass':True,'ranks':16,'cases':list(results),'all_ranks':all_results},indent=2))
        group.barrier('done')
    except Exception as exc:
        import traceback
        failure={'rank':rank,'error':str(exc),'traceback':traceback.format_exc()}
        Path(args.out).with_name('rank-'+str(rank)+'-first-error.json').write_text(json.dumps(failure,indent=2))
        traceback.print_exc();sys.stderr.flush();sys.stdout.flush()
        group.abort(exc);raise
    finally:
        if buf is not None:
            try:buf.destroy()
            except Exception:pass
        try:group.close()
        except Exception:pass

if __name__=='__main__':
    parser=argparse.ArgumentParser();parser.add_argument('--phase',choices=('smoke','full'),default='smoke');parser.add_argument('--out',required=True)
    args=parser.parse_args()
    import torch.multiprocessing as mp
    mp.spawn(worker,args=(args,),nprocs=16,join=True)

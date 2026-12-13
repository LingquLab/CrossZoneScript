"""为既有32p计划增加E192模型变体并生成显式参数worker；纯CPU准备，不恢复32p。"""
import argparse
import copy
import hashlib
import io
import itertools
import json
from pathlib import Path
import ast
import tokenize


def parameterize_experts(source):
    tree=ast.parse(source)
    scopes=[(n.lineno,n.end_lineno) for n in tree.body if isinstance(n,ast.FunctionDef) and n.name in ('native_worker','tilexr_worker')]
    assert len(scopes)==2
    tokens=[];count=0
    for token in tokenize.generate_tokens(io.StringIO(source).readline):
        if token.type==tokenize.NUMBER and token.string=='384' and any(a<=token.start[0]<=b for a,b in scopes):
            token=token._replace(string='args.num_experts');count+=1
        tokens.append(token)
    assert count>=8,'expected model constants not found in fixed worker'
    result=tokenize.untokenize(tokens)
    marker='    args=parser.parse_args()';assert result.count(marker)==1
    result=result.replace(marker,"    parser.add_argument('--num-experts',type=int,choices=[192,384],default=384,help='专家数，默认384；显式192用于32p减半变体，须重建本变体参考与布局验收')\n"+marker)
    marker='    plan=json.loads(args.plan.read_text())';assert result.count(marker)==1
    result=result.replace(marker,marker+"\n    assert args.num_experts in (192,384) and args.num_experts%(int(os.environ['WORLD_SIZE'])*8)==0\n    assert args.num_experts==384 or int(os.environ['WORLD_SIZE'])*8==32\n    assert all(item.get('num_experts',args.num_experts)==args.num_experts for item in plan), 'model variant/CLI mismatch'\n    for item in plan:item['num_experts']=args.num_experts")
    marker='    assert not torch.distributed.is_initialized()';assert result.count(marker)==1
    metadata="""    rank=int(os.environ['RANK'])*8+local_rank
    for path in args.output.glob(f'*-t*/rank{rank:04d}_benchmark.json'):
        record=json.loads(path.read_text())
        record.update(num_experts=args.num_experts,experts_per_rank=args.num_experts//(int(os.environ['WORLD_SIZE'])*8),
            model_variant=f'e{args.num_experts}',requires_same_experts_reference=True)
        path.write_text(json.dumps(record,indent=2)+'\\n')
"""
    result=result.replace(marker,metadata+marker)
    compile(result,'expert-variant-worker','exec')
    return result


def main():
    p=argparse.ArgumentParser(description=__doc__)
    p.add_argument('--base-plan',type=Path,required=True,help='既有32p/E384计划JSON；只读取，不修改历史计划')
    p.add_argument('--full-worker',type=Path,required=True,help='固定full worker源码')
    p.add_argument('--stage-worker',type=Path,required=True,help='固定阶段worker源码')
    p.add_argument('--output',type=Path,required=True,help='写新增计划及参数化worker的独立目录；不发起主机命令或NPU测试')
    args=p.parse_args();base=json.loads(args.base_plan.read_text(encoding='utf-8'))
    assert base['world_size']==32 and base['model']['experts']==384
    assert base['batches']==[32,64,128,256,512,1024] and base['timers']==[0,1]
    args.output.mkdir(parents=True,exist_ok=True)
    plan=copy.deepcopy(base);plan['model']['experts']=192
    plan.update(status='PENDING_USER_RESUME',npu_workloads_started=False,host_commands_run=False,
        model_variant='e192',experts_per_rank=6,original_experts=384,original_model_retained=True,
        original_plan_sha256=hashlib.sha256(args.base_plan.read_bytes()).hexdigest(),
        reference_policy='两侧必须E192；独立重建参考/布局/注册验收；严禁复用E384输出指纹或性能，严禁MTE代替URMA Dispatch配对',
        resume_policy='仅在用户恢复32p后按本变体入队；资源空闲不构成恢复授权',
        phase_trace=False,case_identity_fields=['world_size','num_experts','dispatch','combine','op_mode','bs','timer','clock','phase','candidate','sdk'],
        requires_new_layout_registration_and_reference=True,device_validation='NOT_RUN')
    cases=[]
    dispatch_modes={'full','dispatch','no-combine','dispatch-combine'}
    combine_modes={'full','combine','no-dispatch','dispatch-combine'}
    for profile,mode,bs,timer in itertools.product(base['transports'],base['modes'],base['batches'],base['timers']):
        cases.append(dict(id=f'ep32-e0192-{profile["id"]}-{mode}-bs{bs:04d}-t{timer}-c1',world_size=32,num_experts=192,
            experts_per_rank=6,op_mode=mode,bs=bs,timer=timer,clock=1,phase=False,
            dispatch='mte' if mode in dispatch_modes else '-',combine=profile['id'] if mode in combine_modes else '-',
            preparation_profile=profile['id'],backends=['native','tilexr'],status='PENDING_PAUSED',
            requires_capability=profile.get('requires_capability',False),worker_extra_args=['--num-experts','192','--timer-order',str(timer)],
            worker_plan=[dict(id=f'{mode}-e0192-bs{bs:04d}',mode=mode,tokens=bs,routing=base['model']['routing'],
                policy='mte' if profile['id']=='mte' else 'urma-v0',num_experts=192)]))
    assert len(cases)==252 and len({c['id'] for c in cases})==252
    plan['paired_mte_dispatch_cases']=cases
    plan['urma_dispatch_extensions']=dict(num_experts=192,inherit_existing_case_selection=True,
        batches=base['batches'],modes=base['modes'],timers=base['timers'],combine_profiles=['mte','urma6','urma6p2'],
        phase='继承原case显式开关，不混合phase捕获与phase关闭窗口',
        native32_urma_dispatch_supported_by_current_host=False,allow_mte_reference_substitution=False,
        status='PENDING_CAPABILITY_AND_USER_RESUME',
        policy='URMA WRITE既有扩展也增加E192；按实际能力独立验收，原生缺口保持缺口，E384失败不改写')
    workers=[]
    for kind,path in [('full',args.full_worker),('stage',args.stage_worker)]:
        original=path.read_text(encoding='utf-8');text=parameterize_experts(original)
        dest=args.output/f'worker_{kind}_experts.py';dest.write_bytes(text.encode())
        workers.append(dict(kind=kind,base_sha256=hashlib.sha256(original.encode()).hexdigest(),
            file=dest.name,sha256=hashlib.sha256(text.encode()).hexdigest(),syntax='PASS',
            argument='--num-experts 192',default_num_experts=384,device_validation='NOT_RUN'))
    plan['prepared_workers']=workers
    (args.output/'plan-e192.json').write_bytes((json.dumps(plan,ensure_ascii=False,indent=2)+'\n').encode())
    print(json.dumps(dict(status='PASS',purpose='CPU case/worker preparation only; not device PASS',
        world_size=32,num_experts=192,experts_per_rank=6,paired_cases=len(cases),
        host_commands_run=False,npu_workloads_started=False,resumption_state='PAUSED',workers=workers)),flush=True)


if __name__=='__main__':main()

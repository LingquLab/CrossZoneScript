# Copyright (c) 2026 TileXR Project.
# Fixed first-success baseline: 8192-token prefill, one output, no prefix-cache reuse.
import json

ROOT='/home/ma-user/.cache/glm52-prefill-f0e03742'
MODEL='/home/ma-user/work/GLM/models/GLM-5.2-w4a4c8-mxfp4'
HOSTS=[{'port':31815,'ip':'4.30.87.23'}, {'port':31414,'ip':'4.30.41.217'}]

def plan(rank):
    assert rank in (0,1)
    environment={'ASCEND_RT_VISIBLE_DEVICES':'0,1,2,3,4,5,6,7','HCCL_OP_EXPANSION_MODE':'AIV',
                 'HCCL_BUFFSIZE':'2048','HCCL_CONNECT_TIMEOUT':'180','HCCL_EXEC_TIMEOUT':'180',
                 'PYTORCH_NPU_ALLOC_CONF':'expandable_segments:True','TASK_QUEUE_ENABLE':'1',
                 'VLLM_ASCEND_ENABLE_FLASHCOMM1':'1','VLLM_ASCEND_ENABLE_PREFETCH_MLP':'1',
                 'VLLM_HOST_IP':HOSTS[rank]['ip'],'HCCL_IF_IP':HOSTS[rank]['ip'],
                 'HCCL_SOCKET_IFNAME':'ens0f0','GLOO_SOCKET_IFNAME':'ens0f0','TP_SOCKET_IFNAME':'ens0f0',
                 'ARCTIC_INFERENCE_ENABLED':'0','TORCH_DEVICE_BACKEND_AUTOLOAD':'0',
                 'HF_HUB_OFFLINE':'1','TRANSFORMERS_OFFLINE':'1','VLLM_NO_USAGE_STATS':'1',
                 'VLLM_USE_RUST_FRONTEND':'0'}
    arguments=[MODEL,'--host','127.0.0.1','--port','18082','--tensor-parallel-size','16',
               '--data-parallel-size','1','--nnodes','2','--node-rank',str(rank),
               '--master-addr',HOSTS[0]['ip'],'--master-port','29682',
               '--distributed-executor-backend','mp','--data-parallel-backend','mp',
               '--enable-expert-parallel','--served-model-name','glm-5.2',
               '--max-model-len','16384','--max-num-batched-tokens','8192','--max-num-seqs','1',
               '--gpu-memory-utilization','0.85','--no-enable-prefix-caching','--enforce-eager',
               '--load-format','auto','--trust-remote-code','--quantization','ascend',
               '--kv-cache-dtype','fp8','--attention_config.indexer_kv_dtype','fp8',
               '--additional-config',json.dumps({'enable_flashcomm1':True,'enable_cpu_binding':True,
                    'multistream_overlap_shared_expert':True,'enable_dsa_cp':True},separators=(',',':'))]
    arguments+=['--api-server-count','1'] if rank==0 else ['--headless']
    return {'rank':rank,**HOSTS[rank],'environment':environment,'arguments':arguments,
            'input_tokens':8192,'output_tokens':1,'warmup_requests':2,'measured_requests':5,
            'model_start_requested':False,'requires_download_pass':True,'requires_fresh_all_idle':True}

"""解析带唯一标识的E192 CPU布局结果；附加运行库日志不作为结果。"""
import json

PREFIX='E192_CPU_LAYOUT_RESULT='


def parse_cpu_layout_output(stdout,returncode):
    if returncode!=0:
        raise ValueError('CPU probe exited nonzero: '+str(returncode))
    selected=[line[len(PREFIX):] for line in stdout.splitlines() if line.startswith(PREFIX)]
    if len(selected)!=1:
        raise ValueError('expected exactly one CPU result marker, found '+str(len(selected)))
    result=json.loads(selected[0])
    if not (result.get('cpu_layout_status')=='PASS' and result.get('npu_initialized') is False
            and result.get('npu_workloads_started') is False):
        raise ValueError('CPU result does not establish no-NPU layout PASS')
    rows=result.get('rows',[])
    expected={(dispatch,bs) for dispatch in (False,True) for bs in (32,64,128,256,512,1024)}
    actual=set()
    if not isinstance(rows,list) or len(rows)!=12:raise ValueError('expected twelve layout rows')
    for row in rows:
        dispatch=row.get('dispatch_urma_write_layout');capacity=row.get('capacity')
        size=row.get('workspace_bytes');registration=row.get('planned_registration_bytes')
        if not (type(dispatch) is bool and type(capacity) is int and row.get('world_size')==32
                and row.get('num_experts')==192 and row.get('experts_per_rank')==6
                and type(size) is int and type(registration) is int
                and 0<size<registration<=2**32-1 and registration==size+(4<<20)
                and row.get('uint32_registration_bound_pass') is True):
            raise ValueError('invalid E192 layout row')
        actual.add((dispatch,capacity))
    if actual!=expected:raise ValueError('layout cases incomplete or duplicated')
    if not (isinstance(result.get('host_extension_sha256'),str) and len(result['host_extension_sha256'])==64):
        raise ValueError('missing Host extension identity')
    return result

"""在原解码器拒绝timer时记录CPU lane原值，保持原异常及全部校验。"""
import inspect
import json
from pathlib import Path


def install(module,output):
    original=module.summarize_combine_rows
    output=Path(output)
    def summarize(rows,rank=0):
        try:return original(rows,rank)
        except ValueError as error:
            invalid=[dict(lane=i,values=list(row)) for i,row in enumerate(rows)
                if row[0]!=module.TIMER_PROTOCOL_VERSION or not 0<row[1]<=row[2]]
            report=dict(status='FAIL',error=str(error),rank=rank,timer_protocol=module.TIMER_PROTOCOL_VERSION,
                invalid_lanes=invalid,total_lanes=len(rows),decoder_error_preserved=True)
            (output/f'combine-timer-invalid-rank{rank:04d}.json').write_text(json.dumps(report,indent=2)+'\n',encoding='utf-8')
            raise
    module.summarize_combine_rows=summarize


def inject_worker(worker):
    source='import json\nfrom pathlib import Path\n\n'+inspect.getsource(install)
    marker="    assert deep_gemm._C._tilexr_combine_protocol_version==2"
    assert worker.count(marker)==1
    setup="\n    from deep_gemm.mega import timer as timer_module\n    capture={}\n    exec(compile("+repr(source)+",'combine-timer-capture','exec'),capture)\n    capture['install'](timer_module,args.output)"
    result=worker.replace(marker,marker+setup);compile(result,'combine-diagnostic-worker','exec')
    return result

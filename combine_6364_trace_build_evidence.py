"""Read saved failed build evidence without replaying deployment or compilation."""
from concurrent.futures import ThreadPoolExecutor
import json
import combine_ep16_correctness as runner

CODE=r'''from pathlib import Path
import json,re
root=Path('/home/cyj/DeepGEMM-Ascend-combine-79e43c38a706/.build/pooled_combine_trace')
path=root/'trace-build.log'
lines=path.read_bytes()[-16384:].decode('utf-8',errors='replace').splitlines()
selected=[line.strip()[:220] for line in lines if re.search(r'error|warning|invalid|usage|not found|No such|unbound|syntax|Override|unsupported',line,re.I)]
if not selected:
    selected=[line.strip()[:180] for line in lines if line.strip()][-5:]
print('CZD_TRACE_BUILD_EVIDENCE '+json.dumps({'host':host,'log_exists':path.is_file(),'diagnostics':selected[-5:]}))
'''

with ThreadPoolExecutor(max_workers=2) as pool:
    results=list(pool.map(lambda host:runner.remote_program(host,'host='+repr(host)+'\n'+CODE,
                                                          'CZD_TRACE_BUILD_EVIDENCE ',40),
                          ['7.248.102.63','7.248.102.64']))
print(json.dumps({'hosts':results,'read_only':True,'npu_launched':False}))

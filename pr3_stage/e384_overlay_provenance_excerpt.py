# 固定第三轮失败窗收尾探针：宿主机资源与容器package分别读取，不导入Torch或启动NPU。
import subprocess,textwrap
helpers=types.ModuleType('helpers')
exec(compile(COMMON_CODE,'verified-runtime','exec'),helpers.__dict__)
helpers.HOST=HOST
execute,image=helpers.runtime()
assert image=='sha256:f8d97d2a40c1a3cc94c1f906d29e7ec26c81e7ee8d193508d1b64dcae1efe435'
probe=r'''
import hashlib,json
from pathlib import Path
base=Path('/run/pr3-ep32-build/venv/lib/python3.12/site-packages/deep_gemm')
header=base/'include/deep_gemm/mega_moe_timer_device.hpp'
samples=Path('/run/pr3-out')/RUN_ID/'samples'
rows=[]
for p in sorted(samples.glob('timer-store-drain-rank*.json')):
 assert p.stat().st_size<16384
 rows.append(json.loads(p.read_text()))
assert len(rows)<=8
overlay_header=samples/'timer-store-drain-overlay/deep_gemm/include/deep_gemm/mega_moe_timer_device.hpp'
overlay_sha=hashlib.sha256(overlay_header.read_bytes()).hexdigest() if overlay_header.is_file() else None
binaries=list(base.glob('_C*.so'))
extension_sha=hashlib.sha256(binaries[0].read_bytes()).hexdigest() if len(binaries)==1 else None
print(json.dumps(dict(header_exists=header.is_file(),
 installed_header_sha256=hashlib.sha256(header.read_bytes()).hexdigest() if header.is_file() else None,
 actual_overlay_header_sha256=overlay_sha,actual_extension_sha256=extension_sha,
 overlay_records=len(rows),ranks=[v['rank'] for v in rows],
 overlay_identities_match=overlay_sha=='e4d52b49a61227a87b0e7a43f1d766679539c2c3e652c3e17f66dc62efc63232' and extension_sha=='219437f600bfbc449ceb9a522c4899dcc2aca4cc95a193ff95546bad4f11370d' and bool(rows) and all(v['base_header_sha256']=='6e8b139e3e56f06d8819608e49cfce5f9a092ee2b1110330c3cb1962fe8bad7a' and
 v['overlay_header_sha256']=='e4d52b49a61227a87b0e7a43f1d766679539c2c3e652c3e17f66dc62efc63232' and
 v['host_extension_sha256']=='219437f600bfbc449ceb9a522c4899dcc2aca4cc95a193ff95546bad4f11370d' for v in rows))),flush=True)
'''
probe_result=subprocess.run(execute+['/run/pr3-ep32-build/venv/bin/python3','-B','-c','RUN_ID='+repr(RUN_ID)+'\n'+textwrap.dedent(probe)],capture_output=True,text=True,timeout=45)
r['container_overlay_provenance']=dict(container_image=image,query_exit_code=probe_result.returncode)
if probe_result.returncode==0:
    r['container_overlay_provenance'].update(json.loads(probe_result.stdout.splitlines()[-1]))
else:
    r['container_overlay_provenance']['error_tail']=[safe(line,240) for line in probe_result.stderr.splitlines()[-3:]]

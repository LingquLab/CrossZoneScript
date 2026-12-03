"""Compile the corrected Dispatch using the already built, unchanged runtime."""
import hashlib
import json
import pathlib
import subprocess
import sys
import tarfile

base = pathlib.Path(sys.argv[1])
manifest = json.loads((base/'inputs.json').read_text())
archive = base/'source.tar'
assert hashlib.sha256(archive.read_bytes()).hexdigest() == manifest['source_sha256']
source = base/'source'
source.mkdir()
with tarfile.open(archive) as packed:
    packed.extractall(source)
logs=base/'logs'
logs.mkdir()
runtime = pathlib.Path(manifest['runtime_install'])
assert (runtime/'lib/libtile-comm.so').is_file()

def step(argv,label):
    result=subprocess.run([str(x) for x in argv],capture_output=True,timeout=600)
    (logs/(label+'.stdout')).write_bytes(result.stdout)
    (logs/(label+'.stderr')).write_bytes(result.stderr)
    record={'stage':label,'exit_code':result.returncode}
    (logs/(label+'.json')).write_text(json.dumps(record))
    if result.returncode:
        text=(result.stdout+result.stderr).decode(errors='replace')
        record['errors']=[line for line in text.splitlines() if any(word in line for word in
            ('error:', 'fatal error:', 'undefined reference', 'Error', '错误'))][:40]
        record['tail']=text[-2500:]
    print(json.dumps(record),flush=True)
    if result.returncode:raise SystemExit(result.returncode)
step(['cmake','-S',source/'dispatch/dispatch-release','-B',base/'dispatch-build',
      '-DCMAKE_BUILD_TYPE=Release','-DTILEXR_INSTALL='+str(runtime),'-DUBX_BUILD_ASCEND=ON',
      '-DUBX_BUILD_HARDWARE_TESTS=ON','-DUBX_EP_SIZE=16','-DUBX_RDMA_DEBUG=OFF','-DBUILD_TESTING=OFF'],
      'dispatch-configure')
step(['cmake','--build',base/'dispatch-build','--target','ubx_ep16_first_hop','-j4'],'dispatch-build')
paths=[runtime/'lib/libtile-comm.so',*[base/'dispatch-build'/name for name in
    ('ubx_dispatch_ep16.o','ubx_dispatch_round_barrier.o','libubx_dispatch_host.so','ubx_ep16_first_hop')]]
report=dict(manifest,compiled=True,host='90.90.93.86',base=str(base),
    cann=pathlib.Path('/usr/local/Ascend/cann-9.3.0/compiler/version.info').read_text(),
    artifacts=[{'path':str(p),'bytes':p.stat().st_size,'sha256':hashlib.sha256(p.read_bytes()).hexdigest()} for p in paths],
    device_initialized=False,connections_attempted=False,kernel_launched=False,data_tested=False)
(base/'compile-result.json').write_text(json.dumps(report))
print(json.dumps(report),flush=True)

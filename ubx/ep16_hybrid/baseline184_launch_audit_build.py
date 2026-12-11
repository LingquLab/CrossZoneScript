"""Compile the task-audit Host while preserving the .184 baseline device binaries and runtime."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile

BASE='ccfe74629aad0a1dc612fec11df6ac2bca5269b6'
REVISION=sys.argv[2] if len(sys.argv)>2 else 'f74342cefbf62a21b4585dac83630189da4028d6'
assert REVISION in ('f74342cefbf62a21b4585dac83630189da4028d6','66f0ddf9bb7c76b4b171b8ba13f4781a13f92c47')
BASE_ROOT=Path('/root/ubx-ep16-urma-ccfe74629aad')
ROOT=Path('/root/ubx-ep16-task-audit-'+REVISION[:12])
SOURCE=ROOT/'source';BUILD=ROOT/'host-build'


def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def main():
    assert (BASE_ROOT/'build-revision').read_text().strip()==BASE
    assert (BASE_ROOT/'build-status.txt').read_text().strip()=='complete 0'
    archive=ROOT/'source.tar.gz';assert digest(archive)==sys.argv[1]
    SOURCE.mkdir();BUILD.mkdir()
    with tarfile.open(archive) as bundle:
        assert bundle.pax_headers['comment']==REVISION
        for member in bundle.getmembers():
            assert (member.isfile() or member.isdir()) and not Path(member.name).is_absolute() and '..' not in Path(member.name).parts
        bundle.extractall(SOURCE)
    (ROOT/'build-revision').write_text(REVISION+'\n')
    names=('ubx_dispatch_ep16.o','ubx_dispatch_round_barrier.o','ubx_clock_wait.o','ubx_clock_calibrate')
    retained={name:digest(BASE_ROOT/'dispatch-build'/name) for name in names}
    runtime=BASE_ROOT/'runtime-install'
    command=['cmake','-S',str(SOURCE/'dispatch/dispatch-release'),'-B',str(BUILD),
             '-DCMAKE_BUILD_TYPE=Release','-DBUILD_TESTING=OFF','-DUBX_EP_SIZE=16',
             '-DUBX_BUILD_HARDWARE_TESTS=ON','-DUBX_BUILD_CLOCK_CALIBRATOR=OFF',
             '-DTILEXR_INSTALL='+str(runtime),'-DUBX_EP16_TILEXR_SOURCE='+str(BASE_ROOT/'source')]
    with (BUILD/'host-build.log').open('x') as output:
        (ROOT/'build-status.txt').write_text('host configure\n')
        subprocess.run(command,stdout=output,stderr=subprocess.STDOUT,check=True,timeout=180)
        for name in names:
            shutil.copyfile(BASE_ROOT/'dispatch-build'/name,BUILD/name)
            shutil.copymode(BASE_ROOT/'dispatch-build'/name,BUILD/name)
        (ROOT/'build-status.txt').write_text('host compile\n')
        subprocess.run(['cmake','--build',str(BUILD),'--target','ubx_dispatch_hardware_ep16','-j8'],
                       stdout=output,stderr=subprocess.STDOUT,check=True,timeout=600)
    for name,sha in retained.items():assert digest(BUILD/name)==sha,'baseline artifact changed: '+name
    linked=subprocess.run(['ldd',str(BUILD/'ubx_dispatch_hardware_ep16')],capture_output=True,text=True,check=True,timeout=15)
    libraries=[line.split()[2] for line in linked.stdout.splitlines() if line.strip().startswith('libtile-comm.so =>')]
    assert len(libraries)==1 and runtime.resolve() in Path(libraries[0]).resolve().parents
    assert 'not found' not in linked.stdout,'unresolved Host dependency'
    provenance={'baseline_revision':BASE,'task_audit_revision':REVISION,'retained_artifacts':retained,
                'host_sha256':digest(BUILD/'ubx_dispatch_hardware_ep16'),
                'runtime_loader_resolution':libraries[0],'runtime_sha256':digest(Path(libraries[0]))}
    (BUILD/'baseline-host-provenance.json').write_text(json.dumps(provenance))
    (ROOT/'build-status.txt').write_text('complete 0\n')
    print(json.dumps({'built':True,'host_only':True,'revision':REVISION}))


if __name__=='__main__':main()

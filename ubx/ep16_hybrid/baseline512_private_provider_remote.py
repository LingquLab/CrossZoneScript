"""Build only Host components in a fresh directory, using retained baseline device binaries."""
import hashlib
import json
from pathlib import Path
import shutil
import subprocess

BASE='ccfe74629aad0a1dc612fec11df6ac2bca5269b6'
PROVIDER='3cd06b0f40d222adcddae35a2205113fde7219be'
ROOT=Path('/root/ubx-ep16-hybrid-ccfe74629aad')
CANDIDATE=Path('/root/ubx-ep16-urma-3cd06b0f40d2')
SOURCE=CANDIDATE/'source'
BUILD=CANDIDATE/'baseline-host-build'
RUNTIME=Path('/root/ubx-replicate4-rdma-two-groups-bs32-bc995a1-ab-188-79/runtime-install')


def digest(path):return hashlib.sha256(path.read_bytes()).hexdigest()


def verify_source(path,sha,line_endings):
    data=path.read_bytes()
    if hashlib.sha256(data).hexdigest()==sha:return
    # Git on Windows can export CRLF for text without an explicit eol attribute.
    # Accept only this exact text conversion; binary fixtures remain byte-exact.
    text=(path.suffix in {'.md','.h','.cpp','.json','.py','.html','.txt','.cmake','.profiling'} or
          path.name in {'.gitattributes','.gitignore','CMakeLists.txt'})
    if text and b'\0' not in data:
        data.decode('utf-8')
        if hashlib.sha256(data.replace(b'\r\n',b'\n')).hexdigest()==sha:
            line_endings.append(str(path));return
    raise AssertionError('source content mismatch: '+str(path)+'; sha256='+hashlib.sha256(data).hexdigest())


def main():
    assert (ROOT/'build-revision').read_text().strip()==BASE
    assert (ROOT/'build-status.txt').read_text().strip()=='complete 0'
    assert (CANDIDATE/'build-revision').read_text().strip()==PROVIDER
    assert (CANDIDATE/'build-status.txt').read_text().strip()=='complete 0'
    assert (CANDIDATE/'build-mode').read_text().strip()=='runtime'
    expected=json.loads(MANIFEST)
    line_endings=[];mismatches=[]
    checks=[(root/name,sha) for name,sha in expected['baseline_dispatch'].items() for root in (SOURCE,ROOT/'source')]
    checks.extend((SOURCE/name,sha) for name,sha in expected['provider'].items())
    for path,sha in checks:
        try:verify_source(path,sha,line_endings)
        except (AssertionError,UnicodeDecodeError,OSError) as error:
            mismatches.append({'path':str(path),'error':str(error)[:300]})
    audit={'files_checked':len(checks),'mismatch_count':len(mismatches),'mismatches':mismatches,
           'line_ending_only_files':line_endings}
    (CANDIDATE/'baseline-source-audit.json').write_text(json.dumps(audit))
    assert not mismatches,'source audit failed: '+json.dumps({'mismatch_count':len(mismatches),'first':mismatches[:6]})
    # Exclusive directory creation prevents replay over an earlier build or test.
    BUILD.mkdir()
    command=['cmake','-S',str(SOURCE/'dispatch/dispatch-release'),'-B',str(BUILD),
             '-DCMAKE_BUILD_TYPE=Release','-DBUILD_TESTING=OFF','-DUBX_EP_SIZE=16',
             '-DUBX_BUILD_HARDWARE_TESTS=ON','-DUBX_BUILD_CLOCK_CALIBRATOR=OFF',
             '-DTILEXR_INSTALL='+str(RUNTIME),'-DUBX_EP16_TILEXR_SOURCE='+str(SOURCE),
             '-DCMAKE_EXPORT_COMPILE_COMMANDS=ON']
    names=('ubx_dispatch_ep16.o','ubx_dispatch_round_barrier.o','ubx_clock_wait.o','ubx_clock_calibrate')
    retained={name:digest(ROOT/'dispatch-build'/name) for name in names}
    with (BUILD/'host-build.log').open('x') as log:
        subprocess.run(command,stdout=log,stderr=subprocess.STDOUT,check=True,timeout=180)
        # Seed declared device outputs after configure so building the Host target need not recompile kernels.
        for name in names:
            shutil.copyfile(ROOT/'dispatch-build'/name,BUILD/name)
            shutil.copymode(ROOT/'dispatch-build'/name,BUILD/name)
        subprocess.run(['cmake','--build',str(BUILD),'--target','ubx_dispatch_hardware_ep16','-j8'],
                       stdout=log,stderr=subprocess.STDOUT,check=True,timeout=600)
    for name,sha in retained.items():assert digest(BUILD/name)==sha,'retained device/clock artifact changed: '+name
    commands=json.loads((BUILD/'compile_commands.json').read_text())
    nda=[row for row in commands if Path(row['file']).name=='ep16_rdma_nda.cpp']
    verbs=[row for row in commands if row['file']==str(SOURCE/'src/comm/rdma/tilexr_rdma_verbs.cpp')]
    assert len(nda)==len(verbs)==1,'private provider was not compiled'
    assert '-DUBX_EP16_HAVE_NDA=1' in next(row['command'] for row in commands if Path(row['file']).name=='dispatch_hardware_ep16.cpp')
    assert '-I'+str(SOURCE/'src/comm') in nda[0]['command']
    linked=subprocess.run(['ldd',str(BUILD/'ubx_dispatch_hardware_ep16')],capture_output=True,text=True,check=True,timeout=15)
    libraries=[line.split()[2] for line in linked.stdout.splitlines() if line.strip().startswith('libtile-comm.so =>')]
    assert len(libraries)==1 and RUNTIME.resolve() in Path(libraries[0]).resolve().parents,'shared runtime differs from baseline'
    assert not any('not found' in line for line in linked.stdout.splitlines()),'unresolved Host dependency'
    provenance={'baseline_revision':BASE,'private_provider_revision':PROVIDER,
                'baseline_source_files_checked':len(expected['baseline_dispatch']),
                'line_ending_only_file_count':len(line_endings),'line_ending_only_examples':line_endings[:6],
                'provider_source_hashes':expected['provider'],'retained_artifacts':retained,
                'host_sha256':digest(BUILD/'ubx_dispatch_hardware_ep16'),
                'runtime_loader_resolution':libraries[0],'runtime_sha256':digest(Path(libraries[0]))}
    (BUILD/'baseline-host-provenance.json').write_text(json.dumps(provenance))
    print(json.dumps({'built':True,'build':str(BUILD),'baseline_revision':BASE,'private_provider_revision':PROVIDER}))


if __name__=='__main__':main()

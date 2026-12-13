"""Verify an isolated dependency artifact and existing kernels without NPU initialization."""
import hashlib,json,pathlib,subprocess,tarfile
ROOT=pathlib.Path(__file__).parent
CONTAINER='openeuler-vllm-ascend-26.3.0.B063'

def command(argv,timeout=60):
    p=subprocess.run(argv,capture_output=True,text=True,timeout=timeout);assert p.returncode==0,p.stderr[-1400:];return p.stdout

def main():
    cfg=json.loads((ROOT/'deployment-input.json').read_text());dep=json.loads((ROOT/'dependency-result.json').read_text())
    for name,digest in [('dependencies-prepared.tar.gz',dep['archive_sha256']),('dependency-manifest.json',dep['manifest_sha256'])]:
        assert hashlib.sha256((ROOT/name).read_bytes()).hexdigest()==digest
        command(['docker','cp',str(ROOT/name),CONTAINER+':'+str(ROOT/name)],60)
    for name,digest in cfg['script_hashes'].items():
        assert hashlib.sha256((ROOT/name).read_bytes()).hexdigest()==digest,name
        if name in ['launch.py','verify_server.py']:command(['docker','cp',str(ROOT/name),CONTAINER+':'+str(ROOT/name)],20)
    source='''import hashlib,json,pathlib,tarfile
root=pathlib.Path(ROOT_VALUE);manifest=json.loads((root/'dependency-manifest.json').read_text())
with tarfile.open(root/'dependencies-prepared.tar.gz') as archive:
 for m in archive:
  p=pathlib.Path(m.name);assert m.isfile() and not p.is_absolute() and '..' not in p.parts and p.parts[0]=='deps'
  assert p.relative_to('deps').as_posix() in manifest['files']
 archive.extractall(root,filter='data')
for name,digest in manifest['files'].items():assert hashlib.sha256((root/'deps'/name).read_bytes()).hexdigest()==digest,name
print(json.dumps(dict(pass_=True,dependency_files_verified=len(manifest['files']))))
'''.replace('ROOT_VALUE',repr(str(ROOT)))
    p=subprocess.run(['docker','exec','-i',CONTAINER,'python3','-'],input=source,capture_output=True,text=True,timeout=75);assert p.returncode==0,p.stderr[-1200:]
    r=json.loads(command(['docker','exec',CONTAINER,'bash','-c','. /usr/local/Ascend/cann-9.3.0.P257/set_env.sh >/dev/null 2>&1 && exec python3 '+str(ROOT/'verify_server.py')],100));r['dependency_files_verified']=dep['file_count'];print(json.dumps(r))
if __name__=='__main__':main()

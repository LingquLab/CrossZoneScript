"""Bounded, read-only host81 qualification inventory; never initialize ACL."""
import datetime, hashlib, json, pathlib, re, subprocess
base = pathlib.Path('/root/deepep-build-validation')
out = {'host': '90.90.93.81', 'candidate': '9d6e6e8508b3e37bd72222afb97aaf49dad077cf', 'utc': datetime.datetime.now(datetime.timezone.utc).isoformat(), 'no_signal_no_build_no_kernel_no_acl_init': True}
def run(args):
    p = subprocess.run(args, capture_output=True, text=True, timeout=15)
    return p.returncode, p.stdout
rc, raw = run(['npu-smi', 'info', '-m'])
rows = []
for line in raw.splitlines():
    a = line.split()
    if len(a) >= 5 and all(x.isdigit() for x in a[:4]):
        rows.append(dict(zip(['board','slot','chip','physical'], map(int,a[:4]))))
out['mapping_exit'] = rc
out['devices'] = []
for row in rows:
    args = ['npu-smi','info','-t','proc-mem','-i',str(row['board'])]
    if row['chip']: args += ['-c',str(row['chip'])]
    code, value = run(args)
    pids = [int(x) for x in re.findall(r'Process id\s*:\s*(\d+)',value,re.I)]
    recognized = bool(re.search(r'NPU ID\s*:',value))
    out['devices'].append({**row,'exit':code,'pids':pids,'state':'busy' if pids else 'idle' if code==0 and recognized else 'unknown','query_excerpt':value[:350] if code else None})
out['all16idle'] = len(rows)==16 and all(x['state']=='idle' for x in out['devices'])
out['cann'] = []
for root in ['/usr/local/Ascend/cann-9.3.0','/home/c00950756/CANN-9.3.0-B070/cann-9.3.0']:
    p = pathlib.Path(root)
    if p.is_dir():
        versions = {}
        for rel in ['version.info','compiler/version.info','runtime/version.info']:
            f=p/rel
            if f.is_file(): versions[rel]=f.read_text(errors='replace')[:900]
        out['cann'].append({'root':root,'realpath':str(p.resolve()),'versions':versions})
out['prior_builds']=[]
if base.exists():
    candidates=sorted(base.glob('*/build-result.json'),key=lambda p:p.stat().st_mtime,reverse=True)
    for f in candidates[:80]:
        try: d=json.loads(f.read_text())
        except (ValueError,OSError): continue
        selected={k:d.get(k) for k in ['revision','native_revision','status','cann_root','SHMEM_ROOT','python','wheel_sha256','root','source','sha','sdk_root','shmem_root','cann','build_python','runtime','sdk_manifest_sha256']}
        selected['receipt']=str(f)
        selected['available_keys']=sorted(d.keys())
        out['prior_builds'].append(selected)
        if len(out['prior_builds'])==5: break
out['python_paths']=[p for p in ['/root/ep8flow/bin/python','/home/test_d_c_tyf/DeepEP-LL/.venv-ll-rdma/bin/python','/usr/bin/python3'] if pathlib.Path(p).is_file()]
encoded=json.dumps(out,separators=(',',':'))
assert len(encoded.encode()) < 14000
print(encoded)

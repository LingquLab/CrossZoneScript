"""Resume verified prepared deployments after the recorded external overlap.
Run ownership A/B first, then credit attribution; preserve all failed run IDs.
"""
from pathlib import Path
import json

HERE=Path(__file__).resolve().parent
# No task is replayed while its previous execution remains live.
for task in ('ep64-pr40-aiv1-ownership-ab','ep64-pr40-shared-credit-ab','ep64-pr40-resume-prepared'):
    files=list((Path('runs')/task/'1').rglob('execution.json'))
    assert len(files)==1,('receipt missing or ambiguous',task)
    receipt=json.loads(files[0].read_text(encoding='utf-8'))
    assert receipt.get('status')=='EXITED' and receipt.get('exit_code')==1,('prior execution not terminal as expected',task)
recovery=json.loads(Path('pr40-aiv1-9ed05af-r2/ownership-failure-summary.json').read_text())
assert len(recovery['now'])==8 and all(n['probe_ok'] and n['owned_remaining']==0 for n in recovery['now'])

VERIFY=r'''
import hashlib,json,sys,tarfile
from pathlib import Path
stage=Path(sys.argv[1]); archive=Path(sys.argv[2]); expected=sys.argv[3]; manifest=json.loads(sys.argv[4])
assert hashlib.sha256(archive.read_bytes()).hexdigest()==expected
for name,digest in manifest.items():assert hashlib.sha256((stage/name).read_bytes()).hexdigest()==digest, name
with tarfile.open(archive) as tf:
    members=[m for m in tf.getmembers() if m.isfile() and m.name.endswith('.so') and '/_C.' in m.name]
    assert len(members)==1
    member=members[0]
    assert hashlib.sha256(tf.extractfile(member).read()).digest()==hashlib.sha256((stage/member.name).read_bytes()).digest()
print('VERIFIED')
'''

def replace_once(source,old,new):
    assert source.count(old)==1,('source boundary changed',old[:70])
    return source.replace(old,new,1)

ab=(HERE/'aiv1_ownership_ab.py').read_text(encoding='utf-8')
ab=replace_once(ab,"ROOT = Path('pr40-aiv1-' + REVISION[:7])", "ROOT = Path('pr40-aiv1-' + REVISION[:7] + '-r3')")
ab=replace_once(ab,"tag='pr40-aiv1-'+REVISION[:7]+'-'+str(idx)+'-'+label", "tag='pr40-aiv1-'+REVISION[:7]+'-r3-'+str(idx)+'-'+label")
a=ab.index(' blobs=download(REVISION,MANIFEST)'); b=ab.index(' with ThreadPoolExecutor(8) as pool,ThreadPoolExecutor(8) as monitors:',a)
ab=ab[:a]+''' manifests={'candidate':dict(MANIFEST),'parent':dict(MANIFEST,**{'deep_gemm/include/deep_gemm/mega_moe.hpp':PARENT_HPP})}
 (ROOT/'manifest.json').write_text(json.dumps({'candidate':REVISION,'parent':PARENT,'files':manifests,'decoder_revision':REVISION,'runtime':ARCHIVE_SHA,'resumed_after':'external_occupancy'}))
 def install(node):
  for kind in ('parent','candidate'):
   cmd='python3 -c '+shlex.quote(PREPARED_VERIFY)+' '+shlex.quote(STAGES[kind])+' '+shlex.quote(ARCHIVE)+' '+ARCHIVE_SHA+' '+shlex.quote(json.dumps(manifests[kind]))
   rc,body,_=container(node,cmd,60)
   assert rc==0 and 'VERIFIED' in body,('prepared_deployment_changed',node,kind)
  return node
'''+ab[b:]
ab=replace_once(ab,"print('DEPLOYED',REVISION", "print('PREPARED_VERIFIED',REVISION")

credit=(HERE/'credit_ab.py').read_text(encoding='utf-8')
credit=replace_once(credit,"ROOT = Path('pr40-credit-' + REVISION[:7])", "ROOT = Path('pr40-credit-' + REVISION[:7] + '-r3')")
credit=replace_once(credit,"tag = f'pr40-credit-{REVISION[:7]}-{idx}-{mode}-{backend}'", "tag = f'pr40-credit-{REVISION[:7]}-r3-{idx}-{mode}-{backend}'")
a=credit.index('def wait_for_prior_scan():'); b=credit.index('\n\nactive_tag = None',a)
credit=credit[:a]+credit[b:]
credit=replace_once(credit,'        wait_for_prior_scan()\n','')
a=credit.index("    url = 'https://codeload.github.com/");b=credit.index('    with ThreadPoolExecutor(8) as pool, ThreadPoolExecutor(8) as monitors:',a)
credit=credit[:a]+'''    def install(node):
        cmd='python3 -c '+shlex.quote(PREPARED_VERIFY)+' '+shlex.quote(STAGE)+' '+shlex.quote(ARCHIVE)+' '+ARCHIVE_SHA+' '+shlex.quote(json.dumps(MANIFEST))
        rc,body,_=container(node,cmd,60)
        assert rc==0 and 'VERIFIED' in body,('prepared_credit_deployment_changed',node)
        return node
'''+credit[b:]
credit=replace_once(credit,"print('SOURCE_DEPLOYED', REVISION", "print('PREPARED_CREDIT_VERIFIED', REVISION")

# Both programs are checked before opening SSH connections or starting any NPU work.
for name,source in [('ownership',ab),('credit',credit)]:compile(source,name,'exec')
print('RESUME_PREPARED_SEQUENCE ownership_then_credit',flush=True)
exec(compile(ab,'resume-prepared-ownership','exec'),{'PREPARED_VERIFY':VERIFY})
print('OWNERSHIP_COMPARISON_COMPLETE_START_CREDIT_ADMISSION',flush=True)
exec(compile(credit,'resume-prepared-credit','exec'),{'PREPARED_VERIFY':VERIFY})

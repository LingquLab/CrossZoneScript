import pathlib,json,os
R=pathlib.Path('/root/deepep-build-validation/smooth-bb0abb09-noprof-host79-20261206-v1/shared/group-BS32');s=json.loads((R/'dispatch-state.json').read_text());assert s['status']=='STOPPED' and len(s['runs'])==1 and s['runs'][0]['post_idle'] is True,'Original shared32 failure not released'
assert s['runs'][0]['native_revision']=='bb0abb09f743c3778d042455140f078c2ed47e6d' and s['runs'][0]['wheel_sha256']=='ede6c643e58aaa6030b43725b58aa03da222f0ec91ab87f18a4f0a31eabc41e7','Original failure identity changed'
for p in pathlib.Path('/proc').iterdir():
 if not p.name.isdigit() or int(p.name)==os.getpid():continue
 try:c=(p/'cmdline').read_bytes().replace(bytes([0]),b' ').decode(errors='replace')
 except OSError:continue
 assert str(R) not in c and 'smooth_noprof_entry.py' not in c and 'test_ep_low_latency.py' not in c,'Existing device validation still in flight'

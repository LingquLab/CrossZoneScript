
helper='include/deep_ep/impls/ep/ubx_dispatch_ep16_smooth_send.hpp'
assert sha(installed/helper)==sha(src/'deep_ep'/helper)=='8e2704cadffa823fbba16f606a3e7bb1b529fbf70e004a6146f702c4f93c7b64'
oracle=src/'tests/elastic/ep16_smooth_reference.py'
assert sha(oracle)=='bba8bd09974df600bf36608b98f6c951e9590cd6180faa72e072ea99643e5654'
assert 'dispatch_smooth_compact_jit' in (src/'tests/elastic/test_ep_low_latency.py').read_text()
s.update(smooth_helper_sha256=sha(installed/helper),oracle_sha256=sha(oracle),production_logic_revision=REV,test_revision=REV,source_branch='codex/ep16-smooth-recv-batched-probe',architecture='recv-batched-probe',device_launch=False)

for n in ['test_ep_low_latency.py','test_dispatch.py','ep16_smooth_reference.py','test_ep16_smooth_reference.py','test_notify.py','combine_cases.py','notify_profile.py']:
 assert (src/'tests/elastic'/n).is_file(), 'Missing same-pin ST dependency: '+n
compact_headers={'include/deep_ep/impls/ep/ubx_dispatch_ep16_smooth_compact.hpp': '96145ebf9228c994083ce5c677a711cb95982de97ed6636629ee55b86f6a527d', 'include/deep_ep/impls/ep/ubx_dispatch_ep16_smooth_compact_recv.hpp': '4e9077185ac484bbadb2f9ced1f4ab3ab6801f332af345223c52d8dc0415cf8b', 'include/deep_ep/impls/ep/ubx_dispatch_ep16_smooth_compact_send.hpp': '36468c832cd942425f65e45550c4a3b982bf698cc14496742fa90cf7ecc1c5d4', 'include/deep_ep/impls/ep/ubx_ep16/smooth_compact_layout.h': '8c07be289d7d906f28362fd54967fdcc6126a772cb260e696a66b48a282471a7', 'include/deep_ep/impls/ep/ubx_ep16/compact_receiver_engine.h': 'c32ecd35b9ca489385b6c9a02364135f1a0141446c5e8097b3efbe2bb865e29e'}
import zipfile
with zipfile.ZipFile(s['wheel']) as w:
 for name,digest in compact_headers.items():
  assert sha(installed/name)==sha(src/'deep_ep'/name)==digest
  assert hashlib.sha256(w.read('deep_ep/'+name)).hexdigest()==digest
assert subprocess.check_output(['git','-C',str(src),'rev-parse','HEAD^'],text=True).strip()=='00c508b0af8eadf915a0bfab2f079c47d905ca83'
s.update(compact_header_sha256=compact_headers,production_base_revision='00c508b0af8eadf915a0bfab2f079c47d905ca83',functional_revision=REV)
assert info['ll_reference_profile'] is False
probe="import torch,torch_npu;from deep_ep._native import require_native;n=require_native('OFF diagnostic identity');assert n.low_latency_reference_profile_enabled is False;assert not torch.npu.is_initialized();print('OFF_CPU_IDENTITY_PASS')"
assert 'OFF_CPU_IDENTITY_PASS' in run('cpu-OFF-identity',[s['python'],'-c',probe])
s['reference_profile_enabled']=False
save()
print(json.dumps({k:v for k,v in s.items() if k!='source_dirty_after'},separators=(',',':')))

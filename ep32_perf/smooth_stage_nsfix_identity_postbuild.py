
helper='include/deep_ep/impls/ep/ubx_dispatch_ep16_smooth_send.hpp'
assert sha(installed/helper)==sha(src/'deep_ep'/helper)=='8e2704cadffa823fbba16f606a3e7bb1b529fbf70e004a6146f702c4f93c7b64'
oracle=src/'tests/elastic/ep16_smooth_reference.py'
assert sha(oracle)=='bba8bd09974df600bf36608b98f6c951e9590cd6180faa72e072ea99643e5654'
assert 'dispatch_smooth_compact_jit' in (src/'tests/elastic/test_ep_low_latency.py').read_text()
s.update(smooth_helper_sha256=sha(installed/helper),oracle_sha256=sha(oracle),production_logic_revision=REV,test_revision=REV,source_branch='codex/ep16-smooth-compact-stage-profile',architecture='smooth-stage-profile-diagnostic',device_launch=False)

for n in ['test_ep_low_latency.py','test_dispatch.py','ep16_smooth_reference.py','test_ep16_smooth_reference.py','test_notify.py','combine_cases.py','notify_profile.py']:
 assert (src/'tests/elastic'/n).is_file(), 'Missing same-pin ST dependency: '+n
profile_package_sha256={'include/deep_ep/impls/ep/ubx_dispatch_ep16_smooth_compact.hpp': '38d405ec41df75c69dc3afc7797344e1872e89e7f0468ff3c304467ba9a21dd1', 'include/deep_ep/impls/ep/ubx_dispatch_ep16_smooth_compact_recv.hpp': '807f321ef1e11e599123102b78ae0b71f308999be7c9889635d4b83f2b3d5bef', 'include/deep_ep/impls/ep/ubx_dispatch_ep16_smooth_compact_send.hpp': '901ddf10eda039019d422a526687d043512e66859f3b1d9854190d559c0ad1a2', 'include/deep_ep/impls/ep/ubx_ep16/smooth_compact_layout.h': '8c07be289d7d906f28362fd54967fdcc6126a772cb260e696a66b48a282471a7', 'include/deep_ep/impls/ep/ubx_ep16/smooth_stage_profile.h': '88a59afaa597891d255036a85f2616de3728fa8204ea5ae152c6581a5c39e1c1', 'utils/ep16_smooth_profile_parse.py': 'dcf74418a433465fd1a1a06c800b0104d1cd7f99097f63b632bba764f417441f', 'utils/ll_reference_profile.py': '8dd7a8e7ea7177faa20bceef334e021b7dad2c81a1c408aead7c07b2609fbedb', 'utils/ll_reference_profile_parse.py': 'e75fc7066994bc4542a52d7ccbff9ab6521e1149bf83526e464636fd73ebe92a', 'backends/mesh_clos/elastic.py': 'aefdb0398c999f028766db28d2555a75f7f6646c057cdc00ada5ebedd36c1dbd'}
import zipfile
with zipfile.ZipFile(s['wheel']) as w:
 for name,digest in profile_package_sha256.items():
  assert sha(installed/name)==sha(src/'deep_ep'/name)==digest
  assert hashlib.sha256(w.read('deep_ep/'+name)).hexdigest()==digest
assert info['ll_reference_profile'] is True
assert subprocess.check_output(['git','-C',str(src),'rev-parse','HEAD^'],text=True).strip()=='b8c2f426fe0b0add9e7157eef4e815d6ba1d4739'
on_probe="import torch,torch_npu;assert not torch.npu.is_initialized();from deep_ep._native import require_native;n=require_native('profile CPU identity');assert n.low_latency_reference_profile_enabled is True;v=n.low_latency_reference_profile_layout();assert v['schema']==4 and v['slots']==80 and v['fields']==8;assert not torch.npu.is_initialized();print('ON_SCHEMA4_CPU_PASS')"
assert 'ON_SCHEMA4_CPU_PASS' in run('cpu-profile-capability',[s['python'],'-c',on_probe])
s.update(reference_profile_enabled=True,profile_format='ep16-smooth-stage-profile-v1',profile_package_sha256=profile_package_sha256,production_base_revision='00c508b0af8eadf915a0bfab2f079c47d905ca83',diagnostic_only=True,device_launch=False,diagnostic_parent_revision='b8c2f426fe0b0add9e7157eef4e815d6ba1d4739')
save()
print(json.dumps({k:v for k,v in s.items() if k!='source_dirty_after'},separators=(',',':')))


helper='include/deep_ep/impls/ep/ubx_dispatch_ep16_smooth_send.hpp'
assert sha(installed/helper)==sha(src/'deep_ep'/helper)=='8e2704cadffa823fbba16f606a3e7bb1b529fbf70e004a6146f702c4f93c7b64'
oracle=src/'tests/elastic/ep16_smooth_reference.py'
assert sha(oracle)=='bba8bd09974df600bf36608b98f6c951e9590cd6180faa72e072ea99643e5654'
assert 'dispatch_smooth_compact_jit' in (src/'tests/elastic/test_ep_low_latency.py').read_text()
s.update(smooth_helper_sha256=sha(installed/helper),oracle_sha256=sha(oracle),production_logic_revision=REV,test_revision=REV,source_branch='codex/ep16-smooth-core16x40',architecture='core16x40',device_launch=False)

for n in ['test_ep_low_latency.py','test_dispatch.py','ep16_smooth_reference.py','test_ep16_smooth_reference.py','test_notify.py','combine_cases.py','notify_profile.py']:
 assert (src/'tests/elastic'/n).is_file(), 'Missing same-pin ST dependency: '+n
compact_headers={'include/deep_ep/impls/ep/ubx_dispatch_ep16_smooth_compact.hpp': 'b2e88417719f62223bfdafc7d98b408fa6a0751c901d655b8c80587ca284c23f', 'include/deep_ep/impls/ep/ubx_dispatch_ep16_smooth_quant_pipeline_recv.hpp': '359a706a2344e749dc9e0b04b2f9a6002d61465ed8896aa2884df1d3a6d1a425', 'include/deep_ep/impls/ep/ubx_ep16/quant_pipeline_receiver_engine.h': '0feaccab161ea70ccc75f65b2300caa5d383977ee333de8cfa8e3ebd7acf738e', 'include/deep_ep/impls/ep/ubx_ep16/smooth_quant_fused.h': '941056cc68a6b0538cbcf00eae5bb3e1b9e0707b58fcbde8f32ab6ffbd9cebee', 'include/deep_ep/impls/ep/ubx_dispatch_ep16_smooth_compact_recv.hpp': '4e9077185ac484bbadb2f9ced1f4ab3ab6801f332af345223c52d8dc0415cf8b', 'include/deep_ep/impls/ep/ubx_dispatch_ep16_smooth_compact_send.hpp': '4459593a568c6243b0d19bedfc0ee7a696b17848d4a6d3719b5c5286ef588823', 'include/deep_ep/impls/ep/ubx_ep16/smooth_compact_layout.h': '8c07be289d7d906f28362fd54967fdcc6126a772cb260e696a66b48a282471a7', 'include/deep_ep/impls/ep/ubx_ep16/compact_receiver_engine.h': 'c32ecd35b9ca489385b6c9a02364135f1a0141446c5e8097b3efbe2bb865e29e', 'include/deep_ep/impls/ep/ubx_ep16/smooth_quant.hpp': '5170cf553d23a38f90157e581f7939168155e0b5f58c77456b8966a74621e208', 'include/deep_ep/impls/ep/ubx_ep16/smooth_core_split.h': 'bde9d96755257671d442af27ca0b88e26d189c0f0bc6c776e4e0eb139efb3aa4'}
unchanged_parent_headers={'include/deep_ep/impls/ep/ubx_ep16/quant_pipeline_receiver_engine.h': '0feaccab161ea70ccc75f65b2300caa5d383977ee333de8cfa8e3ebd7acf738e', 'include/deep_ep/impls/ep/ubx_ep16/smooth_quant_fused.h': '941056cc68a6b0538cbcf00eae5bb3e1b9e0707b58fcbde8f32ab6ffbd9cebee', 'include/deep_ep/impls/ep/ubx_dispatch_ep16_smooth_compact_recv.hpp': '4e9077185ac484bbadb2f9ced1f4ab3ab6801f332af345223c52d8dc0415cf8b', 'include/deep_ep/impls/ep/ubx_ep16/smooth_compact_layout.h': '8c07be289d7d906f28362fd54967fdcc6126a772cb260e696a66b48a282471a7', 'include/deep_ep/impls/ep/ubx_ep16/compact_receiver_engine.h': 'c32ecd35b9ca489385b6c9a02364135f1a0141446c5e8097b3efbe2bb865e29e', 'include/deep_ep/impls/ep/ubx_ep16/smooth_quant.hpp': '5170cf553d23a38f90157e581f7939168155e0b5f58c77456b8966a74621e208'}
import zipfile
with zipfile.ZipFile(s['wheel']) as w:
 for name,digest in compact_headers.items():
  assert sha(installed/name)==sha(src/'deep_ep'/name)==digest
  assert hashlib.sha256(w.read('deep_ep/'+name)).hexdigest()==digest
assert subprocess.check_output(['git','-C',str(src),'rev-parse','HEAD^'],text=True).strip()=='c93976d418b96ab41a710fe754ca38509233dd95'
for n,digest in unchanged_parent_headers.items():
 assert hashlib.sha256(subprocess.check_output(['git','-C',str(src),'show','c93976d418b96ab41a710fe754ca38509233dd95:deep_ep/'+n])).hexdigest()==digest,'Parent BF16 IO/global quant changed: '+n
s.update(compact_header_sha256=compact_headers,production_base_revision='c93976d418b96ab41a710fe754ca38509233dd95',functional_revision=REV,unchanged_parent_header_sha256=unchanged_parent_headers)
assert info['ll_reference_profile'] is False
probe="import torch,torch_npu;from deep_ep._native import require_native;n=require_native('OFF diagnostic identity');assert n.low_latency_reference_profile_enabled is False;assert not torch.npu.is_initialized();print('OFF_CPU_IDENTITY_PASS')"
assert 'OFF_CPU_IDENTITY_PASS' in run('cpu-OFF-identity',[s['python'],'-c',probe])
s['reference_profile_enabled']=False
save()
print(json.dumps({k:v for k,v in s.items() if k!='source_dirty_after'},separators=(',',':')))

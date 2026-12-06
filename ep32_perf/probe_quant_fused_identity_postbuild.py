
helper='include/deep_ep/impls/ep/ubx_dispatch_ep16_smooth_send.hpp'
assert sha(installed/helper)==sha(src/'deep_ep'/helper)=='8e2704cadffa823fbba16f606a3e7bb1b529fbf70e004a6146f702c4f93c7b64'
oracle=src/'tests/elastic/ep16_smooth_reference.py'
assert sha(oracle)=='bba8bd09974df600bf36608b98f6c951e9590cd6180faa72e072ea99643e5654'
assert 'dispatch_smooth_compact_jit' in (src/'tests/elastic/test_ep_low_latency.py').read_text()
s.update(smooth_helper_sha256=sha(installed/helper),oracle_sha256=sha(oracle),production_logic_revision=REV,test_revision=REV,source_branch='codex/ep16-smooth-probe-quant-fused',architecture='probe-quant-fused',device_launch=False)

for n in ['test_ep_low_latency.py','test_dispatch.py','ep16_smooth_reference.py','test_ep16_smooth_reference.py','test_notify.py','combine_cases.py','notify_profile.py']:
 assert (src/'tests/elastic'/n).is_file(), 'Missing same-pin ST dependency: '+n
compact_headers={'include/deep_ep/impls/ep/ubx_dispatch_ep16_smooth_compact.hpp': '59d82789e2c50204fdaa7f479c2ad26e4aa377db2ac4b21ec4b46b37093d22b0', 'include/deep_ep/impls/ep/ubx_dispatch_ep16_smooth_quant_pipeline_recv.hpp': '4d0b478b469fc297af277303a92cab72dae1b16a363496752da42eb0f98439b9', 'include/deep_ep/impls/ep/ubx_ep16/quant_pipeline_receiver_engine.h': '0feaccab161ea70ccc75f65b2300caa5d383977ee333de8cfa8e3ebd7acf738e', 'include/deep_ep/impls/ep/ubx_ep16/smooth_quant_fused.h': '941056cc68a6b0538cbcf00eae5bb3e1b9e0707b58fcbde8f32ab6ffbd9cebee', 'include/deep_ep/impls/ep/ubx_dispatch_ep16_smooth_compact_recv.hpp': '4e9077185ac484bbadb2f9ced1f4ab3ab6801f332af345223c52d8dc0415cf8b', 'include/deep_ep/impls/ep/ubx_dispatch_ep16_smooth_compact_send.hpp': '36468c832cd942425f65e45550c4a3b982bf698cc14496742fa90cf7ecc1c5d4', 'include/deep_ep/impls/ep/ubx_ep16/smooth_compact_layout.h': '8c07be289d7d906f28362fd54967fdcc6126a772cb260e696a66b48a282471a7', 'include/deep_ep/impls/ep/ubx_ep16/compact_receiver_engine.h': 'c32ecd35b9ca489385b6c9a02364135f1a0141446c5e8097b3efbe2bb865e29e', 'include/deep_ep/impls/ep/ubx_ep16/smooth_quant.hpp': '5170cf553d23a38f90157e581f7939168155e0b5f58c77456b8966a74621e208'}
unchanged_parent_headers={'include/deep_ep/impls/ep/ubx_dispatch_ep16_smooth_compact_recv.hpp': '4e9077185ac484bbadb2f9ced1f4ab3ab6801f332af345223c52d8dc0415cf8b', 'include/deep_ep/impls/ep/ubx_dispatch_ep16_smooth_compact_send.hpp': '36468c832cd942425f65e45550c4a3b982bf698cc14496742fa90cf7ecc1c5d4', 'include/deep_ep/impls/ep/ubx_ep16/smooth_compact_layout.h': '8c07be289d7d906f28362fd54967fdcc6126a772cb260e696a66b48a282471a7', 'include/deep_ep/impls/ep/ubx_ep16/compact_receiver_engine.h': 'c32ecd35b9ca489385b6c9a02364135f1a0141446c5e8097b3efbe2bb865e29e', 'include/deep_ep/impls/ep/ubx_ep16/smooth_quant.hpp': '5170cf553d23a38f90157e581f7939168155e0b5f58c77456b8966a74621e208'}
import zipfile
with zipfile.ZipFile(s['wheel']) as w:
 for name,digest in compact_headers.items():
  assert sha(installed/name)==sha(src/'deep_ep'/name)==digest
  assert hashlib.sha256(w.read('deep_ep/'+name)).hexdigest()==digest
assert subprocess.check_output(['git','-C',str(src),'rev-parse','HEAD^'],text=True).strip()=='2b5499497f761d3100d1f9f0c5eeb1298e591635'
for n,digest in unchanged_parent_headers.items():
 assert hashlib.sha256(subprocess.check_output(['git','-C',str(src),'show','2b5499497f761d3100d1f9f0c5eeb1298e591635:deep_ep/'+n])).hexdigest()==digest,'Parent BF16 IO/global quant changed: '+n
s.update(compact_header_sha256=compact_headers,production_base_revision='2b5499497f761d3100d1f9f0c5eeb1298e591635',functional_revision=REV,unchanged_parent_header_sha256=unchanged_parent_headers)
assert info['ll_reference_profile'] is False
probe="import torch,torch_npu;from deep_ep._native import require_native;n=require_native('OFF diagnostic identity');assert n.low_latency_reference_profile_enabled is False;assert not torch.npu.is_initialized();print('OFF_CPU_IDENTITY_PASS')"
assert 'OFF_CPU_IDENTITY_PASS' in run('cpu-OFF-identity',[s['python'],'-c',probe])
s['reference_profile_enabled']=False
save()
print(json.dumps({k:v for k,v in s.items() if k!='source_dirty_after'},separators=(',',':')))

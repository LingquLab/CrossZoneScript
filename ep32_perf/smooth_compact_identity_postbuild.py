
helper='include/deep_ep/impls/ep/ubx_dispatch_ep16_smooth_send.hpp'
assert sha(installed/helper)==sha(src/'deep_ep'/helper)=='8e2704cadffa823fbba16f606a3e7bb1b529fbf70e004a6146f702c4f93c7b64'
oracle=src/'tests/elastic/ep16_smooth_reference.py'
assert sha(oracle)=='bba8bd09974df600bf36608b98f6c951e9590cd6180faa72e072ea99643e5654'
assert 'dispatch_smooth_compact_jit' in (src/'tests/elastic/test_ep_low_latency.py').read_text()
s.update(smooth_helper_sha256=sha(installed/helper),oracle_sha256=sha(oracle),production_logic_revision=REV,test_revision=REV,source_branch='codex/ep16-smooth-compact-receiver',architecture='compact-receiver',device_launch=False)

for n in ['test_ep_low_latency.py','test_dispatch.py','ep16_smooth_reference.py','test_ep16_smooth_reference.py','test_notify.py','combine_cases.py','notify_profile.py']:
 assert (src/'tests/elastic'/n).is_file(), 'Missing same-pin ST dependency: '+n
compact_headers={'include/deep_ep/impls/ep/ubx_dispatch_ep16_smooth_compact.hpp': '96145ebf9228c994083ce5c677a711cb95982de97ed6636629ee55b86f6a527d', 'include/deep_ep/impls/ep/ubx_dispatch_ep16_smooth_compact_recv.hpp': 'adda599010c56e756039e565e0f6afea28435ea980de514070ac6fbb7d8d66e3', 'include/deep_ep/impls/ep/ubx_dispatch_ep16_smooth_compact_send.hpp': 'de21e05656cf37c26885c8cace74797c5b3b5a5f63df90f4985591f106b14a69', 'include/deep_ep/impls/ep/ubx_ep16/smooth_compact_layout.h': '8c07be289d7d906f28362fd54967fdcc6126a772cb260e696a66b48a282471a7'}
import zipfile
with zipfile.ZipFile(s['wheel']) as w:
 for name,digest in compact_headers.items():
  assert sha(installed/name)==sha(src/'deep_ep'/name)==digest
  assert hashlib.sha256(w.read('deep_ep/'+name)).hexdigest()==digest
assert subprocess.check_output(['git','-C',str(src),'rev-parse','HEAD^^'],text=True).strip()=='8c1e35fac8c1da0b6ca3d4dbcc95e68d5ae4ec1a'
s.update(compact_header_sha256=compact_headers,production_base_revision='8c1e35fac8c1da0b6ca3d4dbcc95e68d5ae4ec1a',functional_revision='82b696a76c47d1ab06932c6e70209ba80714045d')
save()
print(json.dumps({k:v for k,v in s.items() if k!='source_dirty_after'},separators=(',',':')))

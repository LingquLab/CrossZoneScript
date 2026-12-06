
helper='include/deep_ep/impls/ep/ubx_dispatch_ep16_smooth_send.hpp'
assert sha(installed/helper)==sha(src/'deep_ep'/helper)=='8e2704cadffa823fbba16f606a3e7bb1b529fbf70e004a6146f702c4f93c7b64'
oracle=src/'tests/elastic/ep16_smooth_reference.py'
assert sha(oracle)=='bba8bd09974df600bf36608b98f6c951e9590cd6180faa72e072ea99643e5654'
assert 'dispatch_smooth_expert_bucket_jit' in (src/'tests/elastic/test_ep_low_latency.py').read_text()
s.update(smooth_helper_sha256=sha(installed/helper),oracle_sha256=sha(oracle),production_logic_revision='eac9827e6ba2fc646377de0ab41ba2c8f7bb9668',test_revision=REV,source_branch='codex/ep16-smooth-expert-buckets',architecture='expert-buckets',device_launch=False)

bucket='include/deep_ep/impls/ep/ubx_ep16/smooth_expert_buckets.h'
assert sha(installed/bucket)==sha(src/'deep_ep'/bucket)=='5c6db1f64c0d6bdd13bad1cab0f507fc3e7d8e80d461eb0fbb950a4092806b20'
import zipfile
with zipfile.ZipFile(s['wheel']) as w:
 assert hashlib.sha256(w.read('deep_ep/'+bucket)).hexdigest()==sha(installed/bucket)
s['expert_bucket_helper_sha256']=sha(installed/bucket)
for n in ['test_ep_low_latency.py','test_dispatch.py','ep16_smooth_reference.py','test_ep16_smooth_reference.py','test_notify.py','combine_cases.py','notify_profile.py']:
 assert (src/'tests/elastic'/n).is_file(), 'Missing same-pin ST dependency: '+n
save()
print(json.dumps({k:v for k,v in s.items() if k!='source_dirty_after'},separators=(',',':')))

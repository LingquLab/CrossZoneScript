"""Dispatch one authorized matrix cell from previously installed immutable files."""
import pathlib,hashlib,json,runpy,sys
PIN='0f1cc4fa09186bebdbe01a54566c1d8b5ea23b11'
FILES=[('run_c939_full9.py', '1915bdf3ee8dc2a5db232e569f3321062714cd40f2d86fa816eddd3eb7862b1f'), ('c939_full9_remote.py', 'ba1953c1a052441c1954f5503c53133c34a2fad20f0c32a49a8052e39f862666'), ('resources/c939_matrix_entry.py', '4b0a597fc0726cb929562112d00aca47b2ca3c8437c2fd9e9016e13bef18bfe0'), ('resources/c939_matrix_inputs.py', '4918a49a2ef4eefa4526dd2f3c9c0fc2b7ca25391c2ed571726e42e3c701144a'), ('resources/c939_matrix_expected.json', 'b73da4cdd3a27da7d55836851b56fb2c8c13b760022cf5214b826da7f4a47f92'), ('artifact_release_policy.py', '39c5870b44da2f7dbf1c89957719b60d9d1e3f9ee409fffc9c8202fdee43539a'), ('host79_authorized_cleanup_remote.py', '4d0f8984f506e685f111b644d714d188781e40c4f8e12ae4e4d80ebb7cd068f1'), ('resources/s2a_clock_observer.py', '53cde8627d80cad30827b0cefd87a54205e88be5b2616ad7fcaf437402df0520'), ('resources/c939-full9/test_ep_low_latency.py', '17e605c9773c84d6b52cbcc85388632261009fa18e412f4c5b7d240bc27ccfda'), ('resources/c939-full9/test_dispatch.py', '111961fe74ef54455675714422ca5889e3e2ee9642db6a004cde1b42d749391b'), ('resources/c939-full9/ep16_smooth_reference.py', 'bba8bd09974df600bf36608b98f6c951e9590cd6180faa72e072ea99643e5654'), ('resources/c939-full9/test_ep16_smooth_reference.py', '1923aedd081a0721c3020ff43c7ceec6165a44e8c019cc66ff54e6bc99aa5e39'), ('resources/c939-full9/test_notify.py', 'ff2be8b1969dcab0ad5abbb84a1c812e3c80c16809fb23a5cd1b1cf7d4df1466'), ('resources/c939-full9/combine_cases.py', '3e9764b97efe33b696e570914dca43a11b16ee08a051adec258f59ab79323f55'), ('resources/c939-full9/notify_profile.py', '5b7185c7452bfef991beab54229bd025fb146bd8fe21fe7670a4d952b59df16f')]
def run_group(batch,mode,task_tag):
 assert batch in [32,64,128] and mode in ['mxfp8','shared','expert']
 assert task_tag and all(c.isalnum() or c in '-_' for c in task_tag)
 base=pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/6473bca2-ed0c-42ed-84f2-fd3ded11f60b')
 source=base/'c939-full9-bs32-mxfp8-hcclfix-0f1cc4f'
 for name,digest in FILES:assert hashlib.sha256((source/name).read_bytes()).hexdigest()==digest,'Pinned matrix dependency mismatch: '+name
 folder=base/task_tag;assert not folder.exists(),'Existing dispatch identity; inspect effects before resume';folder.mkdir()
 config=folder/'args.json';config.write_text(json.dumps({'batch':batch,'mode':mode}))
 sys.argv=[str(source/'run_c939_full9.py'),'--args-file',str(config)]
 runpy.run_path(str(source/'run_c939_full9.py'),run_name='__main__')

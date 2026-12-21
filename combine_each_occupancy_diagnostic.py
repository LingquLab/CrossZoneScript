"""Explain the failed .61/.62 process-occupancy gate without launching work."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import ast
import hashlib
import json
import sys
import combine_ep16_correctness as runner

REMOTE = r'''import hashlib,json,os,re,shutil,subprocess,sys
from pathlib import Path
config={'version':1,'defaults':{'devices':list(range(8)),'probe_timeout_seconds':12},
        'environments':[{'name':'ep16-local','ssh':'local'}]}
result={'host':host,'read_only':True,'npu_launched':False,
        'checker_sha256':hashlib.sha256(checker.encode()).hexdigest(),
        'executables':{name:shutil.which(name) for name in ('npu-smi','timeout','bash')},
        'tmp_free_bytes':shutil.disk_usage('/tmp').free,'tmp_writable':os.access('/tmp',os.W_OK)}
probe=subprocess.run([sys.executable,'-c',checker,'-'],input=json.dumps(config),capture_output=True,text=True,timeout=30)
result['checker_exit_code']=probe.returncode
try:
    data=json.loads(probe.stdout);env=data['environments'][0]
    result.update(occupancy=data['status'],safe_to_use=data['safe_to_use'],devices=env['devices'])
    error=env.get('error',{})
    result['checker_error_code']=error.get('code')
    error_text=error.get('message','')
    signals={'no_space':'No space left on device','permission_denied':'Permission denied',
             'read_only_fs':'Read-only file system','command_missing':'not found',
             'quota_exceeded':'Disk quota exceeded'}
    result['checker_error_signals']=[key for key,value in signals.items() if value.lower() in error_text.lower()]
except (ValueError,KeyError,IndexError):
    result.update(occupancy='indeterminate',safe_to_use=False,checker_error_code='INVALID_CHECKER_JSON')
# Query only authorized devices 0 and 1 for bounded format/error diagnostics;
# the authoritative checker above still checks all devices 0..7.
queries=[]
for device in (0,1):
    row={'device':device}
    try:
        proc=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(device)],capture_output=True,text=True,timeout=8)
        text=proc.stdout+'\n'+proc.stderr
        row.update(exit_code=proc.returncode,stdout_bytes=len(proc.stdout.encode()),stderr_bytes=len(proc.stderr.encode()),
                   npu_ids=[int(x) for x in re.findall(r'NPU ID\s*:\s*(\d+)',proc.stdout)],
                   process_ids=sorted(set(int(x) for x in re.findall(r'Process id\s*:\s*(\d+)',proc.stdout))))
        row['signals']=[key for key,pattern in {'no_device':r'no device|device.*not.*exist',
              'permission':r'permission|denied','driver':r'driver|drv','unsupported':r'not support|unsupported',
              'failed':r'fail|error','no_process':r'no.*process','no_space':r'No space left'}.items() if re.search(pattern,text,re.I)]
        # Only fixed diagnostic labels and numeric error codes leave Green.
        row['error_numbers']=re.findall(r'(?:error(?:no|Code| code)?|ret(?:urn)?(?:code| code)?)[ :=]+(-?(?:0x[0-9a-fA-F]+|\d+))',text,re.I)[:6]
    except (OSError,subprocess.TimeoutExpired) as exc:
        row.update(category=type(exc).__name__)
    queries.append(row)
result['format_queries']=queries
print('CZD_EACH_OCCUPANCY_DIAGNOSTIC '+json.dumps(result,sort_keys=True))
'''


def main():
    prepared=json.loads(Path('combine-pod3-57665ca-each-prepared.json').read_text(encoding='utf-8'))
    assert prepared['status']=='PASS' and prepared['revision']=='57665cac19a30792517a14469317aa35250eff8a'
    hosts=tuple(prepared['hosts']);assert hosts==('7.248.102.61','7.248.102.62')
    checker=Path(__file__).with_name('combine_npu_status.py').read_text(encoding='utf-8')
    def inspect(host):
        return runner.remote_program(host,'host='+repr(host)+'\nchecker='+repr(checker)+'\n'+REMOTE,
                                     'CZD_EACH_OCCUPANCY_DIAGNOSTIC ',65)
    with ThreadPoolExecutor(max_workers=2) as pool:observations=list(pool.map(inspect,hosts))
    assert all(row.get('read_only') and row.get('npu_launched') is False for row in observations)
    result={'status':'PASS','subject':'57665ca each-mode pre-launch occupancy gate',
            'subject_task':'combine-pod3-57665ca-each-profile-20261221','read_only':True,
            'npu_launched':False,'hosts':observations}
    Path('combine-each-occupancy-diagnostic-20261221.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    text=json.dumps(result,sort_keys=True);assert len(text.encode())<16000
    print(text)
    return 0


if __name__=='__main__':
    try:sys.exit(main())
    except Exception as exc:
        print(json.dumps({'status':'BLOCKED','category':type(exc).__name__,'npu_launched':False}),file=sys.stderr)
        sys.exit(1)

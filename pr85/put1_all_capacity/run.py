import hashlib,json,pathlib,runpy,subprocess,sys
here=pathlib.Path(__file__).parent
payload=(here/'payload.tar.gz').read_bytes()
expected='30f965fdb5b41bf7a10b3b2e22bc443912c222b65aace1c7f52413d21cfc08b8'
assert hashlib.sha256(payload).hexdigest()==expected
helper=pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py');assert helper.is_file()
h=runpy.run_path(str(helper))
# Pass code and binary payload over stdin; no nested command quoting.
import base64
code='PAYLOAD_SHA='+repr(expected)+chr(10)+(here/'build_remote.py').read_text()
bootstrap='import sys,base64,io; code=base64.b64decode('+repr(base64.b64encode(code.encode()).decode())+'); payload=base64.b64decode('+repr(base64.b64encode(payload).decode())+'); sys.stdin=io.TextIOWrapper(io.BytesIO(payload)); exec(compile(code,"pr85-put1-1cf505d","exec"))'
p=subprocess.run(list(h['PRE'])+['-o','ConnectTimeout=10','-o','ServerAliveInterval=10','root@90.90.93.188','/usr/bin/python3 -'],input=bootstrap.encode(),capture_output=True,timeout=3300)
pathlib.Path('pr85-all-capacity.transport.log').write_bytes(p.stdout+p.stderr)
objects=[]
for line in p.stdout.decode(errors='replace').splitlines():
 try:objects.append(json.loads(line))
 except ValueError:pass
def compact(x):
    keys=['revision','root','status','B','M','stage','wheel_sha256','sdk_manifest_sha256','installed_identity','loaded_native_identity','jit_sdk_header_count','summary','summary_sha256','jit_committed_entries','first_error','compiler_errors','exception_messages','error','device_test_launched','resource_release_status','combine_kernel','weights_poisoned_before_combine']
    out={k:x[k] for k in keys if k in x}
    if 'rank_contracts' in x:
        out['rank_count']=len(x['rank_contracts'])
        out['all_rank_tables_pass']=all(r['six_tables'] and r['checks']>=4 and r['banks_reused'] for r in x['rank_contracts'])
    return out
result={'exit':p.returncode,'build':compact(objects[0]) if objects else None,'groups':[compact(x) for x in objects[1:]],'no_automatic_replay':True,'equivalence':objects[-1] if objects and 'capacity_task_equivalence' in objects[-1] else None}
pathlib.Path('all-capacity-result.json').write_text(json.dumps(result,indent=2));print(json.dumps(result,separators=(',',':')))
sys.exit(p.returncode)

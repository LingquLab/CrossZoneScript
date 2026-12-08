import base64,hashlib,json,pathlib,runpy,subprocess,sys
here=pathlib.Path(__file__).parent
qual=(here/'latency_retry_remote.py').read_text()
helper=pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829/productfa10-performance-driver.py')
assert helper.is_file()
h=runpy.run_path(str(helper))
code='''import hashlib,pathlib
root=pathlib.Path('/root/deepep-build-validation/pr85-put1-1cf505d-host188-v2')
w=(root/'payload/run_put1.py').read_bytes()
assert hashlib.sha256(w).hexdigest()=='66716e4c22274e43810340a9b52905e8cd2c520680718951f89496787cd310ad'
for batch in [32,64,128]:
    for operation in ['combine']:
        scope={'__name__':'__main__','REVISION':'1cf505d61a87ea69b7db94cf8bed5cc44d4d9e82','TEST_WRAPPER':w.decode(),'BATCH':batch,'OPERATION':operation}
        try:exec(compile(QUAL,'put1-latency','exec'),scope)
        except SystemExit as exc:
            if exc.code:raise
'''
code='QUAL='+repr(qual)+'\n'+code
bootstrap='import base64;exec(compile(base64.b64decode('+repr(base64.b64encode(code.encode()).decode())+'),"latency-matrix","exec"))'
p=subprocess.run(list(h['PRE'])+['-o','ConnectTimeout=10','-o','ServerAliveInterval=10','root@90.90.93.188','/usr/bin/python3 -'],input=bootstrap.encode(),capture_output=True,timeout=4800)
(here/'latency-retry-transport.log').write_bytes(p.stdout+p.stderr)
rows=[]
keys=['revision','host','root','B','operation','status','stage','statistics','statistics_scope','st_statistics_scope','tail_samples','clock_acceptance','test_artifact_acceptance','resource_release_status','wheel_sha256','summary_sha256','error','first_error','device_test_launched']
for line in p.stdout.decode(errors='replace').splitlines():
    try:x=json.loads(line)
    except ValueError:continue
    rows.append({k:x[k] for k in keys if k in x})
result={'exit':p.returncode,'rows':rows,'no_build_no_source_change':True,'batches':[32,64,128]}
(here/'latency-retry-result.json').write_text(json.dumps(result,indent=2))
print(json.dumps(result,separators=(',',':')))
sys.exit(p.returncode if p.returncode else (0 if len(rows)==3 and all(x['status']=='LATENCY_ARTIFACT_PASS' for x in rows) else 1))

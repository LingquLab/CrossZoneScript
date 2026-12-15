"""Record other occupants after launch while retaining worker deadlines and cleanup."""


def record_only_host(source):
    old = """   if any(x in ['external','unknown'] for x in states):
    # Ask the in-container supervisor's own deadline to clean the tagged workers.
    stop='CFG='+repr(CFG)+'\\n'+SUPERVISOR.split('env=dict(os.environ)')[0]+'\\ncleanup()\\n'
    subprocess.run(['docker','exec','-i','deepep_test','python3','-'],input=stop,text=True,capture_output=True,timeout=15)
    break"""
    new = """   if any(x in ['external','unknown'] for x in states):
    observed=states
    event={'elapsed_seconds':round(time.monotonic()-monitor_started,3),'states':states}
    interference_events.append(event)
    with log.with_suffix('.interference.jsonl').open('a') as stream:stream.write(json.dumps(event)+'\\n')"""
    assert source.count(old) == 1, 'MONITOR_SOURCE_CHANGED'
    source = source.replace(old, new)
    assert source.count('states=external();observed=states') == 1
    source = source.replace('states=external();observed=states', 'states=external()')
    source = source.replace('observed=[];end=', 'observed=[];interference_events=[];monitor_started=time.monotonic();end=')
    source = source.replace('print(json.dumps(r))', "r['monitor_policy']='record_only_after_launch'\nr['interference_events']=interference_events\nprint(json.dumps(r))")
    compile(source, 'record-only-host', 'exec')
    return source

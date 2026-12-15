"""Execute the already prepared nine-case campaign and preserve its evidence."""
import json
import common


def source():
    return r'''import json,pathlib,subprocess
root=pathlib.Path(ROOT_VALUE)
ready=json.loads((root/'offline-state.json').read_text())
assert ready['pass_'] and ready['commits']==COMMITS_VALUE and ready['world']==64
assert not (root/'once.json').exists(),'Campaign already accepted; inspect instead of replay'
p=subprocess.run(['python3','-B',str(root/'runtime/campaign_server.py')],capture_output=True,text=True,timeout=6600)
assert p.stdout.strip(),'No campaign summary; inspect saved effects before retry: '+p.stderr[-1800:]
result=json.loads(p.stdout);assert (p.returncode==0)==bool(result['pass_'])
print(json.dumps(result))
'''.replace('ROOT_VALUE', repr(common.ROOT)).replace('COMMITS_VALUE', repr(common.COMMITS))


def archive_source():
    raise RuntimeError('Disabled by user: raw server data must not be gathered automatically.')
    old = common.load('repeat_archive_v2', common.REPO / 'm128_bs256_repeat_20261215/run.py')
    code = old.ARCHIVE.replace(
        '/home/hzy/test-runs/pr43-m128-bs256-repeat-20261215-evidence',
        '/home/hzy/test-runs/pr43-faststart-32c881e-64p-20261215-evidence')
    code = code.replace('64*1024*1024', '512*1024*1024')
    code = code.replace("pool.map(one,state['selected_hosts'])", "pool.map(one,list(dict.fromkeys([h for c in state.get('cases',[]) for h in c['selected_hosts']]+state.get('selected_hosts',[]))))")
    return code.replace('ROOT_VALUE', repr(common.ROOT)).replace('PORTS_VALUE', repr(common.PORTS))


if __name__ == '__main__':
    result = common.jump(source(), 6650)
    common.save('benchmark-result.json', result)
    result['raw_data_retention'] = 'Server-side originals; only Rank0 profiling may be sent separately.'
    common.save('benchmark-result.json', result)
    print(json.dumps(result))
    raise SystemExit(0 if result['pass_'] else 1)

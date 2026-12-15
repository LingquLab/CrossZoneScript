"""Verify and merge each saved 64-rank profile using its actual host mapping."""
import contextlib
import io
import json
from pathlib import Path
import subprocess
import sys
import types

import common


def main():
    raise RuntimeError('Disabled by user: never gather or merge all-rank profiling; collect only Rank0.')
    source = 'import json,pathlib;print((pathlib.Path('+repr(common.ROOT)+')/"benchmark-state.json").read_text())'
    state = common.jump(source, 30)
    assert state['commits'] == common.COMMITS
    assert state['stage'] in ['benchmark_complete','group_complete','stopped_case_failure','cleanup_unconfirmed']
    profiles = [c for c in state['cases'] if c['branch']=='faststart' and c['mode']=='profile']
    assert profiles, 'No completed profile cases to collect'
    sys.modules['config'].ROOT = common.ROOT
    sys.modules['config'].COMMITS = common.COMMITS
    # The established collector imports run_group only for this output directory.
    group = types.ModuleType('run_group');group.WORK = common.WORK
    sys.modules['run_group'] = group
    path=common.REPO/'podc_faststart_profile64/collect_profiles.py'
    collector=types.ModuleType('v2_profile_collector');collector.__file__=str(path)
    code=path.read_text().replace('faststart-a627e73-64p-', 'faststart-32c881e-64p-')
    exec(compile(code,str(path),'exec'),collector.__dict__)
    collector.WORK = common.WORK
    original_ssh = collector.ssh_command
    containers = common.CONTAINERS

    def command(host, argv):
        if argv[:3] == ['docker','exec','deepep_test']:
            argv = ['docker','exec',containers[host],*argv[3:]]
        return original_ssh(host, argv)

    collector.ssh_command = command
    # rpc resolves ssh_command from its defining module, so it uses the same mapping.
    result = dict(stage='faststart_v2_profiles_collected',pass_=False,
                  test_relaunched=False,remote_files_written=False,commits=common.COMMITS,cases=[])
    for case in sorted(profiles,key=lambda c:c['bs']):
        assert case['trace_rank_count']==64 and case['observed_fast_packets_final_round']>0
        hosts=case['selected_hosts'];assert len(hosts)==8 and len(set(hosts))==8
        collector.config.HOSTS=hosts
        collector.WORK=common.WORK/('bs'+str(case['bs']))
        selected=dict(state)
        selected['cases']=[c for c in state['cases'] if c['mode']!='profile' or c['run_id']==case['run_id']]
        collector.jump=lambda code,timeout=45:selected
        capture=io.StringIO()
        with contextlib.redirect_stdout(capture):
            collector.main()
        item=json.loads(capture.getvalue())
        assert item['pass_'] and item['total_rank_profiles']==64
        item['fast_start_parameters']=common.FAST_CONFIG
        item['first_packet_semantics']='MTE prefix copy through ready publication, separate from later URMA continuation'
        result['cases'].append(item)
    result.update(pass_=True,total_rank_profiles=64*len(profiles),
                  benchmark_complete=state['stage']=='benchmark_complete' and state['pass_'],
                  performance=[{k:c[k] for k in ['branch','commit','bs','mode','metrics','aggregate_tokens_per_second','run_id']} for c in state['cases']],
                  comparisons=state['comparisons'])
    common.save('profile-collection.json',result)
    payload=json.dumps(result);assert len(payload.encode())<60000
    print(payload)
    return 0


if __name__ == '__main__':
    raise SystemExit(main())

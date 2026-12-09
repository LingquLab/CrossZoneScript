"""Run pinned EP32 comparisons and final trace checks; clean NPU occupiers only when explicitly authorized."""
import argparse
import concurrent.futures
import hashlib
import json
from pathlib import Path
import re
import shutil
import subprocess
import sys


def select_bootstrap_port(hosts,bs,mode,revision_index,directory):
    # Keep listeners below both hosts' ephemeral ranges; inspect socket state instead of changing sysctl.
    code=r"""import json,re,subprocess
from pathlib import Path
low=int(Path('/proc/sys/net/ipv4/ip_local_port_range').read_text().split()[0])
p=subprocess.run(['ss','-H','-tan'],capture_output=True,text=True,timeout=10)
assert p.returncode==0,'Cannot inspect bootstrap socket state'
ports=set()
for line in p.stdout.splitlines():
 fields=line.split()
 if len(fields)<5: continue
 match=re.search(r':(\d+)$',fields[3])
 if match and 8000<=int(match.group(1))<=25050: ports.add(int(match.group(1)))
print(json.dumps({'ephemeral_low':low,'occupied_ports':sorted(ports)},separators=(',',':')))
"""
    def inspect(host):
        result=subprocess.run(['ssh','-o','BatchMode=yes','-o','ConnectTimeout=8','root@'+host,'python3 -'],
            input=code.encode(),capture_output=True,timeout=25)
        assert result.returncode==0,'Bootstrap port inspection failed'
        return dict(host=host,**json.loads(result.stdout))
    with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
        snapshots=list(pool.map(inspect,hosts))
    group=((32,64,128,256).index(bs)*4+int(mode=='core-total')*2+revision_index)%6
    selected=None
    for advance in range(6):
        port=8000+((group+advance)%6)*3000
        if all(port+2050<row['ephemeral_low'] and not any(port<=p<=port+2050 for p in row['occupied_ports'])
               for row in snapshots):
            selected=port
            break
    (directory/'bootstrap-port-state.json').write_text(json.dumps(dict(selected=selected,hosts=snapshots),indent=2),encoding='utf-8')
    assert selected is not None,'No idle bootstrap port group below the ephemeral ranges'
    return selected


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    cfg = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    candidate = cfg['candidate']
    assert re.fullmatch('[0-9a-f]{40}', candidate)
    namespace = Path('ep32-planning-' + candidate[:7]).resolve()
    preparation = json.loads((namespace / 'prepare-state.json').read_text(encoding='utf-8'))
    assert preparation['stage'] == 'build-finished' and preparation['revisions'][1] == candidate
    scripts = Path(__file__).resolve().parent
    inventory = json.loads((scripts / 'planning_env_list.json').read_text())
    assert inventory['version'] == 1 and inventory['defaults']['devices'] == list(range(16))
    hosts = [row['host'] for row in inventory['environments']]
    assert hosts == ['90.90.93.188', '90.90.93.79']
    for build in preparation['builds']:
        assert set(build['hosts']) == set(hosts) and all(r['exit'] == 0 for r in build['results'])
    attempt=cfg.get('attempt',1)
    assert type(attempt) is int and attempt>=1
    if cfg.get('harness'):
        assert preparation.get('test_harness_revision')==cfg['harness']
        assert all(b.get('test_harness_revision')==cfg['harness'] for b in preparation['builds'])
    requested = cfg['cases']
    assert requested and all(set(row) == {'bs', 'mode'} and row['bs'] in (32,64,128,256)
                             and row['mode'] in ('full','core-total') for row in requested)
    state_file = namespace / 'matrix-state.json'
    state = json.loads(state_file.read_text()) if state_file.is_file() else dict(candidate=candidate,cases=[])
    assert state['candidate'] == candidate and state.get('status') != 'RUNNING', 'Inspect active batch before replaying'
    state.update(status='RUNNING',stage='starting')
    state.pop('error',None)

    def save():
        state_file.write_text(json.dumps(state,indent=2),encoding='utf-8')

    def invoke(entry, arguments, directory, label, timeout):
        args = directory / (label + '-args.json')
        args.write_text(json.dumps(arguments),encoding='utf-8')
        with (directory/(label+'.stdout')).open('wb') as out, (directory/(label+'.stderr')).open('wb') as err:
            result = subprocess.run([sys.executable,str(scripts/entry),'--args-file',str(args)],
                    cwd=directory,stdout=out,stderr=err,timeout=timeout)
        assert result.returncode == 0, label + ' failed; inspect retained receipt and logs before retrying'

    save()
    try:
        for request in requested:
            bs, mode = request['bs'], request['mode']
            pair = []
            for revision_index, build in enumerate(preparation['builds']):
                revision = build['revision']
                label = revision[:7] + '-bs' + str(bs) + '-' + mode + (('-attempt'+str(attempt)) if attempt>1 else '')
                directory = namespace / 'cases' / label
                assert not directory.exists(), 'Inspect existing case instead of replaying: ' + label
                directory.mkdir(parents=True)
                (directory/'single-active-state.json').write_text(json.dumps(build),encoding='utf-8')
                state['stage'] = 'run-' + label
                save()
                if cfg.get('cleanup_occupied',False):
                    invoke('planning_clear_occupancy.py',dict(authorized=True),directory,'cleanup',100)
                physical_port=select_bootstrap_port(hosts,bs,mode,revision_index,directory)
                # The remote runner adds BS_index*1000; retain its established argument interface.
                base_port=physical_port-(32,64,128,256).index(bs)*1000
                arguments = dict(bs=bs,profile_mode=mode,attempt=attempt,port_base=base_port)
                invoke('planning_run_case.py',arguments,directory,'run',1000)
                state['stage'] = 'collect-' + label
                save()
                invoke('planning_collect_case.py',arguments,directory,'collect',450)
                summary_path = directory/'ep32-single-results'/revision/('bs'+str(bs))/'verified-summary.json'
                result = json.loads(summary_path.read_text(encoding='utf-8'))
                assert result['passed'] and result['revision']==revision and result['profile_mode']==mode
                assert (result['warmup'],result['measured'],result['trace_count'],result['last_trace_round']) == (10,50,32,59)
                assert result['clock_aligned'] and all(result['matching_device_binaries'].values())
                traffic = []
                mte = []
                for archive in result['archives']:
                    target = Path(archive['target'])
                    if not target.is_absolute(): target = directory/target
                    remote = json.loads((target/'case-summary.json').read_text())
                    assert remote['profile_mode'] == mode
                    if mode=='full':
                        assert remote['mte_counts_verified']
                        mte.extend(remote['mte_issue_counts'])
                    for rank_dir in sorted(target.glob('rank*')):
                        if not rank_dir.is_dir(): continue
                        rank = int(rank_dir.name[4:])
                        payload = json.loads((rank_dir/'rdma-queues.json').read_text())
                        counts = json.loads((rank_dir/'count-rdma-queues.json').read_text())
                        routes = json.loads((rank_dir/'route-rdma-queue.json').read_text())
                        assert len(payload)==len(counts)==16 and len(routes)==4
                        assert all(q['producer']==q['completed'] and q['error']==0 for q in payload+counts+routes)
                        traffic.append(dict(rank=rank,tokens=sum(q['payload_tokens'] for q in payload),
                            wqes=sum(q['payload_wqes'] for q in payload),bytes=sum(q['payload_bytes'] for q in payload),
                            count_writes=sum(q['producer'] for q in counts),route_writes=sum(q['producer'] for q in routes)))
                assert sorted(t['rank'] for t in traffic)==list(range(32))
                if mode=='full': assert len(mte)==32*24*2
                record = {key:result[key] for key in ('revision','bs','profile_mode','slowest_rank','global_model_span',
                          'rank_entry_skew','acl','collection','matching_device_binaries','trace_count','last_trace_round')}
                record.update(passed=True,test_harness_revision=build.get('test_harness_revision'),traffic=sorted(traffic,key=lambda t:t['rank']),mte_issue_counts=mte)
                parent = Path(r'D:\ChenBohao\09-Tackle\01-BUX-disp-comb\result-trace')
                assert parent.is_dir()
                destination = parent/('ep32-planning-'+candidate[:7]+'-round59')/revision[:7]/mode/('bs'+str(bs))
                assert not destination.exists(), 'Inspect existing trace bundle before copying'
                destination.mkdir(parents=True)
                manifest=[]
                for trace in result['traces']:
                    source=Path(trace['file']);raw=source.read_bytes();data=json.loads(raw)
                    assert hashlib.sha256(raw).hexdigest()==trace['sha256']
                    assert data['metadata']['revision']==revision and data['metadata']['round']==59
                    target=destination/('rank'+str(trace['rank']))/'dispatch.last.trace.json'
                    target.parent.mkdir();shutil.copy2(source,target)
                    assert hashlib.sha256(target.read_bytes()).hexdigest()==trace['sha256']
                    manifest.append(dict(rank=trace['rank'],file=str(target.relative_to(destination)),sha256=trace['sha256']))
                (destination/'manifest.json').write_text(json.dumps(dict(revision=revision,profile_mode=mode,bs=bs,
                    round=59,traces=manifest,verified=True,clock_aligned=True),indent=2),encoding='utf-8')
                record['trace_destination']=str(destination)
                (destination/'summary.json').write_text(json.dumps(record,indent=2),encoding='utf-8')
                state['cases'].append(record);pair.append(record)
                save()
            assert pair[0]['traffic']==pair[1]['traffic'], 'Baseline/candidate RDMA traffic differs'
            if mode=='full': assert pair[0]['mte_issue_counts']==pair[1]['mte_issue_counts'], 'Baseline/candidate per-core MTE traffic differs'
        state.update(status='EXITED',stage='batch-complete')
        state.pop('error',None)
        save()
    except Exception as error:
        state.update(status='FAILED',error=str(error))
        save()
    report=dict(status=state['status'],stage=state['stage'],cases=[{key:case[key] for key in
        ('revision','bs','profile_mode','slowest_rank','trace_count','trace_destination')} for case in state['cases']])
    if 'error' in state: report['error']=state['error']
    output=json.dumps(report,separators=(',',':'))
    if len(output.encode())>5800:
        report['cases']=report['cases'][-4:];report['total_completed_cases']=len(state['cases'])
        output=json.dumps(report,separators=(',',':'))
    assert len(output.encode())<6000
    print(output)
    return 0 if state['status']=='EXITED' else 1


if __name__=='__main__':
    try:
        raise SystemExit(main())
    except Exception as error:
        print(json.dumps(dict(error=str(error)),separators=(',',':')))
        raise SystemExit(1)

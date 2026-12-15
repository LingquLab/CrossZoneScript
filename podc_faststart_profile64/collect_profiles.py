"""Stream and verify all rank profiles on green PC, then merge calibrated traces."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
import csv
import gzip
import hashlib
import io
import json
from pathlib import Path
import shutil
import subprocess
import sys
import tarfile
import uuid
import zipfile

import config
from run_group import WORK
sys.path.append(str(Path(__file__).parent.parent / 'podc_dataflag_compare'))
from transport import jump
from stream_fault import ssh_command, file_sha


def rpc(host, source, timeout=70):
    p = subprocess.run(ssh_command(host, ['docker', 'exec', 'deepep_test', 'python3', '-B', '-c', source]),
        capture_output=True, text=True, encoding='utf-8', errors='replace', timeout=timeout)
    assert p.returncode == 0, host + ': profile inspection failed: ' + p.stderr[-600:]
    return json.loads(p.stdout)


def inspect_source(node, profiles):
    return '''import hashlib,json,pathlib
root=pathlib.Path(ROOT_VALUE)/'runtime';items=[];node=NODE_VALUE
for case in CASES_VALUE:
 folder=root/'results'/case['run_id'];prefix='faststart-bs'+str(case['bs'])
 for rank in range(node*8,(node+1)*8):
  record=folder/f'rank{rank:04d}.json';row=json.loads(record.read_text())
  assert row['pass_'] and row['stage']=='complete' and row['commit']==COMMIT_VALUE and row['mode']=='profile'
  assert row['profile']['timer_protocol']==11 and row['megamoe_kernel_completed'] and row['trace_events']>0
  trace=pathlib.Path(row['trace_zip']);assert trace.is_relative_to(folder) and trace.is_file()
  assert hashlib.sha256(trace.read_bytes()).hexdigest()==row['trace_zip_sha256']
  for path,name in [(trace,'profiles/'+prefix+'/'+trace.name),(record,'records/'+prefix+'/'+record.name)]:
   assert path.is_relative_to(root) and path.is_file() and not path.is_symlink()
   items.append(dict(path=str(path),name=name,bytes=path.stat().st_size,sha256=hashlib.sha256(path.read_bytes()).hexdigest()))
print(json.dumps(dict(items=items,files=len(items),bytes=sum(i['bytes'] for i in items))))
'''.replace('ROOT_VALUE', repr(config.ROOT)).replace('NODE_VALUE', str(node)).replace('COMMIT_VALUE', repr(config.COMMITS['faststart'])).replace('CASES_VALUE', repr([dict(bs=c['bs'], run_id=c['run_id']) for c in profiles]))


def stream_source(node, profiles):
    return '''import gzip,hashlib,json,pathlib,sys,tarfile
root=pathlib.Path(ROOT_VALUE)/'runtime';node=NODE_VALUE;cases=CASES_VALUE
with gzip.GzipFile(fileobj=sys.stdout.buffer,mode='wb',compresslevel=3) as compressed:
 with tarfile.open(fileobj=compressed,mode='w|',dereference=True) as archive:
  for case in cases:
   folder=root/'results'/case['run_id'];prefix='faststart-bs'+str(case['bs'])
   for rank in range(node*8,(node+1)*8):
    record=folder/f'rank{rank:04d}.json';row=json.loads(record.read_text());trace=pathlib.Path(row['trace_zip'])
    assert row['pass_'] and trace.is_relative_to(folder) and not trace.is_symlink() and not record.is_symlink()
    assert hashlib.sha256(trace.read_bytes()).hexdigest()==row['trace_zip_sha256']
    archive.add(trace,arcname='profiles/'+prefix+'/'+trace.name,recursive=False)
    archive.add(record,arcname='records/'+prefix+'/'+record.name,recursive=False)
'''.replace('ROOT_VALUE', repr(config.ROOT)).replace('NODE_VALUE', str(node)).replace('CASES_VALUE', repr([dict(bs=c['bs'], run_id=c['run_id']) for c in profiles]))


def verify_component(path, metadata):
    expected = {item['name']: item for item in metadata['items']}
    assert len(expected) == metadata['files']
    with tarfile.open(path, 'r:gz') as incoming:
        members = incoming.getmembers()
        assert len(members) == len(expected) and {m.name for m in members} == set(expected)
        for member in members:
            assert member.isfile() and not member.name.startswith('/') and '..' not in Path(member.name).parts
            payload = incoming.extractfile(member).read()
            assert len(payload) == expected[member.name]['bytes']
            assert hashlib.sha256(payload).hexdigest() == expected[member.name]['sha256']


def merge_case(case, components, output, archive):
    prefix = 'faststart-bs' + str(case['bs'])
    merged = output / (prefix + '-rank64-trace.json.gz')
    ranks = set()
    reference = None
    events = 0
    native_events = 0
    with gzip.open(merged, 'wt', encoding='utf-8', compresslevel=3) as dest:
        dest.write('{"traceEvents":[')
        comma = False
        for node, component in enumerate(components):
            with tarfile.open(component, 'r:gz') as incoming:
                for rank in range(node*8, (node+1)*8):
                    profile_name = 'profiles/' + prefix + f'/rank{rank:04d}_profile.zip'
                    record_name = 'records/' + prefix + f'/rank{rank:04d}.json'
                    payload = incoming.extractfile(profile_name).read()
                    record = incoming.extractfile(record_name).read()
                    row = json.loads(record)
                    assert row['rank'] == rank and row['bs'] == case['bs'] and row['pass_']
                    assert row['commit'] == config.COMMITS['faststart'] and row['mode'] == 'profile'
                    assert hashlib.sha256(payload).hexdigest() == row['trace_zip_sha256']
                    with zipfile.ZipFile(io.BytesIO(payload)) as rank_zip:
                        assert rank_zip.testzip() is None
                        assert set(rank_zip.namelist()) == {f'rank{rank:04d}_timer.json', f'rank{rank:04d}_timer.csv'}
                        trace = json.loads(rank_zip.read(f'rank{rank:04d}_timer.json'))
                    metadata = trace['metadata']
                    ref = metadata['clock_alignment']['reference_cycle']
                    assert metadata['clock'] == 'rank0-calibrated' and metadata['timer_protocol'] == 11
                    assert ref == row['clock_samples'][-1]['reference_cycle']
                    if reference is None:
                        reference = ref
                    assert ref == reference, 'Ranks do not belong to the same aligned launch'
                    assert abs(metadata['kernel_span_us'] - row['profile']['kernel_span_us']) < 1e-6
                    archive.writestr(profile_name, payload)
                    archive.writestr(record_name, record)
                    for event in trace['traceEvents']:
                        if comma:
                            dest.write(',')
                        json.dump(event, dest, separators=(',', ':'))
                        comma = True
                        events += 1
                    native_events += row['trace_events']
                    ranks.add(rank)
        assert ranks == set(range(64)) and native_events == case['total_native_events']
        dest.write('],"metadata":')
        json.dump(dict(branch='faststart', commit=config.COMMITS['faststart'], bs=case['bs'], world=64,
            timer_protocol=11, trace_iteration=50, clock='rank0-calibrated', reference_cycle=reference,
            trace_event_count=events, raw_native_event_count=native_events), dest, separators=(',', ':'))
        dest.write('}')
    archive.write(merged, arcname='merged/' + merged.name)
    return dict(bs=case['bs'], run_id=case['run_id'], ranks=64, trace_iteration=50,
        native_events=native_events, merged_events=events, merged_trace=str(merged),
        merged_bytes=merged.stat().st_size, merged_sha256=file_sha(merged),
        observed_fast_packets=case['observed_fast_packets_final_round'])


def write_tables(state, output):
    paths = []
    performance = output / 'performance.csv'
    fields = ['branch', 'commit', 'bs', 'mode', 'mean_us', 'median_us', 'p95_us', 'aggregate_tokens_per_second']
    with performance.open('w', newline='', encoding='utf-8') as handle:
        writer = csv.DictWriter(handle, fields)
        writer.writeheader()
        for case in state['cases']:
            writer.writerow({**{key: case[key] for key in ['branch', 'commit', 'bs', 'mode', 'aggregate_tokens_per_second']},
                **{key: case['metrics'][key] for key in ['mean_us', 'median_us', 'p95_us']}})
    paths.append(performance)
    points = output / 'native-family-summary.csv'
    fields = ['bs', 'family', 'events', 'median_rank_union_us', 'max_rank_union_us']
    with points.open('w', newline='', encoding='utf-8') as handle:
        writer = csv.DictWriter(handle, fields)
        writer.writeheader()
        for case in state['cases']:
            if case['mode'] != 'profile':continue
            for row in case['family_summary']:
                writer.writerow(dict(bs=case['bs'], **row))
    paths.append(points)
    fast = output / 'reference-fast-start-cores.csv'
    fields = ['bs', 'reference_rank', 'core', 'routes_ready_us', 'metadata_release_us',
              'first_packet_begin_us', 'first_packet_end_us', 'first_packet_composite_us',
              'fast_packets', 'fast_rows', 'fast_payload_bytes', 'same_core_pre_wqe_composite_us', 'pure_packet_packing_us']
    with fast.open('w', newline='', encoding='utf-8') as handle:
        writer = csv.DictWriter(handle, fields)
        writer.writeheader()
        for case in state['cases']:
            if case['mode'] != 'profile':continue
            for row in case['native_reference_details']['fast_by_core']:
                writer.writerow(dict(bs=case['bs'], reference_rank=case['reference_measured_call']['rank'],
                    **{key: row.get(key) for key in fields if key not in ('bs', 'reference_rank')}))
    paths.append(fast)
    return paths


def main():
    raise RuntimeError('Disabled by user: never gather or merge all-rank profiling; collect only Rank0.')
    source = 'import json,pathlib\np=pathlib.Path(' + repr(config.ROOT) + ')/"benchmark-state.json"\nstate=json.loads(p.read_text());assert state["stage"] in ["benchmark_complete","group_complete","stopped_case_failure","cleanup_unconfirmed"]\nprint(json.dumps(state))'
    state = jump(source, 45)
    assert state['commits'] == config.COMMITS
    profiles = sorted([case for case in state['cases'] if case['mode']=='profile'], key=lambda case: case['bs'])
    assert 1 <= len(profiles) <= 3 and all(case['trace_rank_count']==64 and case['observed_fast_packets_final_round']>0 for case in profiles)
    output = WORK / 'profiling'
    output.mkdir(parents=True, exist_ok=True)
    def inspect(node):
        return rpc(config.HOSTS[node], inspect_source(node, profiles))
    with ThreadPoolExecutor(max_workers=8) as pool:
        metadata = list(pool.map(inspect, range(8)))
    assert all(item['files']==16*len(profiles) for item in metadata)
    assert shutil.disk_usage(output).free > 2*sum(item['bytes'] for item in metadata)+1024**3
    components = []
    for node, item in enumerate(metadata):
        target = output / f'node{node}-profiles.tar.gz'
        if not target.is_file():
            part = output / (target.name + '.' + uuid.uuid4().hex + '.part')
            with part.open('xb') as handle:
                p = subprocess.run(ssh_command(config.HOSTS[node], ['docker', 'exec', 'deepep_test', 'python3', '-B', '-c', stream_source(node, profiles)]),
                    stdout=handle, stderr=subprocess.PIPE, timeout=240)
            assert p.returncode == 0, 'Profile stream failed; source files retained'
            verify_component(part, item)
            part.replace(target)
        verify_component(target, item)
        components.append(target)
    archive_path = output / ('faststart-a627e73-64p-' + '-'.join('bs'+str(case['bs']) for case in profiles) + '-profiles.zip')
    part = output / (archive_path.name + '.' + uuid.uuid4().hex + '.part')
    summaries = []
    with zipfile.ZipFile(part, 'w', compression=zipfile.ZIP_STORED, allowZip64=True) as archive:
        for case in profiles:
            summaries.append(merge_case(case, components, output, archive))
        for path in write_tables(state, output):
            archive.write(path, arcname=path.name)
        archive.writestr('benchmark-state.json', json.dumps(state, indent=2))
        archive.writestr('collection-summary.json', json.dumps(summaries, indent=2))
    with zipfile.ZipFile(part) as archive:
        assert archive.testzip() is None and len(archive.namelist()) == 129*len(profiles)+5
    part.replace(archive_path)
    result = dict(stage='faststart_profile64_artifacts_collected', pass_=True,
        observed_at_utc=datetime.now(timezone.utc).isoformat(), profile_cases=summaries,
        trace_rank_count_per_case=64, total_rank_profiles=64*len(profiles),
        total_native_events=sum(case['total_native_events'] for case in profiles),
        pc_archive=str(archive_path), archive_bytes=archive_path.stat().st_size, archive_sha256=file_sha(archive_path),
        comparisons=state['comparisons'], test_relaunched=False, npu_operator_launched=False, remote_files_written=False)
    result['benchmark_complete'] = state['stage']=='benchmark_complete' and state['pass_'] and set(state['completed_bs'])=={256,512,1024}
    result['performance'] = [dict(branch=case['branch'], commit=case['commit'], bs=case['bs'], mode=case['mode'],
        metrics=case['metrics'], aggregate_tokens_per_second=case['aggregate_tokens_per_second']) for case in state['cases']]
    result['native_summary'] = [dict(bs=case['bs'], fixed_timer_50_rounds=case['fixed_timer_50_rounds'],
        observed_fast_packets=case['observed_fast_packets_final_round'],
        reference_rank=case['reference_measured_call']['rank'],
        reference_core0=next(item for item in case['native_reference_details']['fast_by_core'] if item['core']==0)) for case in profiles]
    (output/'collection-state.json').write_text(json.dumps(result, indent=2), encoding='utf-8')
    payload=json.dumps(result);assert len(payload.encode())<60000
    print(payload)


if __name__ == '__main__':
    main()

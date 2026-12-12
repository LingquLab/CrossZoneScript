"""Pinned PR40 diagnostics; all full artifacts stay in the current green session."""
from pathlib import Path
from concurrent.futures import ThreadPoolExecutor
import hashlib
import io
import json
import re
import shlex
import statistics
import tarfile
import time
import urllib.request

REVISION = 'c0aaad4c25ae01a707c1e6f7b7e212118819fa7b'
MANIFEST = {
    'deep_gemm/include/deep_gemm/mega_moe.hpp': '2623c51dd46664ac5875e3f457c6907710af1d69a69d960ad2c104a57258559e',
    'deep_gemm/include/deep_gemm/mega_moe_timer_device.hpp': '105ded93ed494653fa9af8e7abcd706251c5c9e155b1db465454a8e0eb50bad2',
    'deep_gemm/mega/timer.py': '91f31171e5c6ec2fcd428b46da4f11adef541eef198481064638c2d0a8a9a972',
    'tests/test_mega_moe.py': 'c6f558c81c0e015c24bc2daa7676be7b39fb8dde698133cf19a629da026e9a1e',
}
STAGE = '/tmp/megamoe-pr40-full-' + REVISION[:7] + '/candidate'
ARCHIVE = '/tmp/megamoe-pr40-arrival-f6bfd7f/candidate-runtime.tar.gz'
ARCHIVE_SHA = 'e8fa71e81b0243af8669f324d6e0d7313945509824f2348cb1cf071377647031'
ROOT = Path('pr40-full-' + REVISION[:7])
ROOT.mkdir(exist_ok=True)

# Read only this session's established SSH/inventory helper.
source = Path('ep64-ab/base-small-controller.py').read_text(encoding='utf-8')
separator = 'try:\n for step in range(2):'
assert separator in source
scope = {}
exec(source.split(separator)[0], scope)
clients = scope['clients']


def remote(node, command, timeout=30, payload=None):
    stdin, stdout, stderr = clients[node].exec_command(command, timeout=timeout)
    if payload is not None:
        stdin.channel.sendall(payload)
        stdin.channel.shutdown_write()
    body = stdout.read().decode(errors='replace')
    errors = stderr.read().decode(errors='replace')
    return stdout.channel.recv_exit_status(), body, errors


def container(node, shell, timeout=30, payload=None):
    return remote(node, 'docker exec ' + ('-i ' if payload is not None else '') +
                  'deepep_test bash -lc ' + shlex.quote(shell), timeout, payload)


# Inspect NPU host PIDs from host /proc, never from container PID namespace.
OWNER_PROBE = r'''
import json,os,sys
from pathlib import Path
rows=[]
for pid in json.loads(sys.argv[1]):
 p=Path('/proc')/str(pid)
 try:
  env=dict(entry.split(b'=',1) for entry in (p/'environ').read_bytes().split(b'\0') if b'=' in entry)
  rows.append(dict(pid=pid,tag=env.get(b'MEGAMOE_TEST_RUN_ID',b'').decode(errors='replace'),cwd=os.readlink(p/'cwd')))
 except FileNotFoundError:rows.append(dict(pid=pid,gone=True))
 except (PermissionError,OSError):rows.append(dict(pid=pid,unknown=True))
print(json.dumps(rows))
'''
# Cleanup only exact run marker + cwd, rechecking process start time before signal.
CLEANUP = r'''
import json,os,signal,sys,time
from pathlib import Path
tag,stage=sys.argv[1:]
def owned():
 result={}
 for p in Path('/proc').iterdir():
  if not p.name.isdigit():continue
  try:
   env=dict(x.split(b'=',1) for x in (p/'environ').read_bytes().split(b'\0') if b'=' in x)
   if env.get(b'MEGAMOE_TEST_RUN_ID',b'').decode()!=tag or os.readlink(p/'cwd')!=stage:continue
   result[int(p.name)]=(p/'stat').read_text().rsplit(')',1)[1].split()[19]
  except (OSError,ValueError,UnicodeError):pass
 return result
initial=owned()
for sig in (signal.SIGTERM,signal.SIGKILL):
 now=owned()
 for pid,start in initial.items():
  if now.get(pid)==start:
   try:os.kill(pid,sig)
   except ProcessLookupError:pass
 if sig==signal.SIGTERM and initial:time.sleep(3)
print(json.dumps(dict(owned_before=len(initial),owned_remaining=len(owned()))))
'''


def audit(node, tag):
    gate = scope['gate'](node)
    if gate.get('exit') or gate.get('error'):
        return dict(node=node, valid=False, reason='occupancy_probe_failed')
    pids = sorted({int(pid) for pid in re.findall(r'Process id:\s*(\d+)', gate.get('detail', ''))})
    if not pids:
        return dict(node=node, valid=True, owned=0)
    rc, body, _ = remote(node, 'python3 -c ' + shlex.quote(OWNER_PROBE) + ' ' + shlex.quote(json.dumps(pids)))
    if rc:
        return dict(node=node, valid=False, reason='host_pid_probe_failed')
    rows = json.loads(body)
    foreign = [r for r in rows if not r.get('gone') and
               (r.get('tag') != tag or r.get('cwd') != STAGE)]
    return dict(node=node, valid=not foreign, owned=sum(r.get('tag') == tag for r in rows),
                foreign_count=len(foreign))


def cleanup(node, tag):
    rc, body, _ = remote(node, 'python3 -c ' + shlex.quote(CLEANUP) + ' ' +
                         shlex.quote(tag) + ' ' + shlex.quote(STAGE), 20)
    if rc:
        return dict(node=node, failed=True)
    return dict(node=node, **json.loads(body))


def median(values):
    values = [v for v in values if v is not None]
    return round(statistics.median(values), 3) if values else None


def lane_for(row, token):
    return row['lanes'][f'AIV{token % 2}:{(token % 64)//2}']


def summary_json(value):
    def compact(v):
        if isinstance(v, float): return round(v, 3)
        if isinstance(v, dict): return {k:compact(x) for k,x in v.items()}
        if isinstance(v, (list, tuple)): return [compact(x) for x in v]
        return v
    return json.dumps(compact(value), separators=(',', ':'))


def summarize(rows, mode, backend):
    selected = ['kernel_anchor', 'weight_exit', 'scheduler_exit', 'send_loop_exit', 'reduce_enter',
                'reduce_poll_enter', 'poll_epilogue_enter', 'poll_epilogue_complete', 'shared_gate_enter',
                'shared_gate_first_miss', 'shared_gate_ready', 'metadata_wait_enter', 'metadata_wait_complete',
                'initial_reduce_credit_issue', 'first_payload_attempt', 'first_output_store_issue', 'output_drain_complete']
    print('STAGES', mode, backend, summary_json({name: median(lane_for(r, 0)['stages'][name] for r in rows)
                                             for name in selected}), flush=True)
    print('TOKENS', mode, backend, summary_json({str(token): dict(
        attempt=median(r['tokens'][str(token)][0] for r in rows),
        confirmed=median(r['tokens'][str(token)][3] for r in rows),
        first_attempt=median(r['tokens'][str(token)][4] for r in rows)) for token in (0, 127)}), flush=True)
    dst = rows[0]
    for sample in range(12):
        senders = [(r, name, lane) for r in rows for name, lane in r['lanes'].items()
                   if str(sample) in lane['rows']]
        assert len(senders) == 1, ('sender_identity', sample, len(senders))
        sender, lane_name, lane = senders[0]
        print('ROW', mode, backend, summary_json(dict(token=0 if sample < 6 else 127, slot=sample % 6,
            src_rank=sender['rank'], lane=lane_name, selected_submit=sender['sends'][str(sample)],
            send=lane['rows'][str(sample)], probe=dst['probes'][str(sample)],
            cross_rank_error_bound_us=round(sender['error_us'] + dst['error_us'], 3))), flush=True)
    print('RANK0_CORE0', mode, backend, summary_json({k: dict(stages={n:dst['lanes'][k]['stages'][n] for n in selected}, shared=dst['lanes'][k]['blocks']['6'], token=dst['lanes'][k]['tokens']['0' if k=='AIV0:0' else '1']) for k in ('AIV0:0', 'AIV1:0')}), flush=True)


def compare(mem, urma, mode):
    assert all(a['inputs'] == b['inputs'] for a, b in zip(mem, urma)), 'input or routing fingerprint mismatch'
    print('PAIRED_INPUTS_VERIFIED', mode, 64, flush=True)
    for token in (0, 127):
        intervals = [('weight_exit', 'reduce_poll_enter'), ('reduce_poll_enter', 'shared_gate_ready'),
                     ('poll_epilogue_enter', 'poll_epilogue_complete'),
                     ('metadata_wait_enter', 'metadata_wait_complete'),
                     ('shared_gate_ready', 'first_payload_attempt'), ('first_payload_attempt', 'first_output_store_issue')]
        out = {}
        for begin, end in intervals:
            m, u = [], []
            for a, b in zip(mem, urma):
                sa, sb = lane_for(a, token)['stages'], lane_for(b, token)['stages']
                if all(x is not None for x in (sa[begin], sa[end], sb[begin], sb[end])):
                    m.append(sa[end] - sa[begin]); u.append(sb[end] - sb[begin])
            out[begin + '_to_' + end] = dict(n=len(m), mem=median(m), urma=median(u),
                                             paired_delta=median(x-y for x,y in zip(m,u)))
        out['token_attempt_to_confirmed'] = dict(
            mem=median(r['tokens'][str(token)][3]-r['tokens'][str(token)][0] for r in mem),
            urma=median(r['tokens'][str(token)][3]-r['tokens'][str(token)][0] for r in urma))
        print('PAIRED_INTERVALS', mode, token, summary_json(out), flush=True)


active_tag = None
try:
    url = 'https://codeload.github.com/WUHUastronaut/DeepGEMM-Ascend-public/tar.gz/' + REVISION
    with urllib.request.urlopen(url, timeout=90) as response:
        data = response.read()
    with tarfile.open(fileobj=io.BytesIO(data)) as source_tar:
        blobs = {p: source_tar.extractfile('DeepGEMM-Ascend-public-'+REVISION+'/'+p).read() for p in MANIFEST}
    assert all(hashlib.sha256(data).hexdigest() == MANIFEST[p] for p,data in blobs.items())
    packed = io.BytesIO()
    with tarfile.open(fileobj=packed, mode='w:gz') as output:
        for p,data in blobs.items():
            item = tarfile.TarInfo(p); item.size = len(data); output.addfile(item, io.BytesIO(data))
    def install(node):
        checks = '\n'.join('test "$(sha256sum '+shlex.quote(p)+' | cut -d " " -f1)" = '+h for p,h in MANIFEST.items())
        shell = f'''set -e
mkdir -p {STAGE}
cd {STAGE}
test "$(sha256sum {ARCHIVE} | cut -d ' ' -f1)" = {ARCHIVE_SHA}
tar xzf {ARCHIVE}
tar xzf -
{checks}
source /usr/local/Ascend/cann/set_env.sh
PYTHONPATH="$PWD${{PYTHONPATH:+:$PYTHONPATH}}" python3 -c 'import deep_gemm; print("IMPORT_OK")'
'''
        rc, body, error = container(node, shell, 150, packed.getvalue())
        if rc or 'IMPORT_OK' not in body:
            raise RuntimeError('deployment failed node '+str(node)+' '+error[-300:])
        return node
    with ThreadPoolExecutor(8) as pool, ThreadPoolExecutor(8) as monitors:
        print('SOURCE_DEPLOYED', REVISION, list(pool.map(install, range(8))), flush=True)
        cases = {}
        for idx,(mode,backend) in enumerate([('normal','urma'),('normal','mem'),('released','mem'),('released','urma')]):
            tag = f'pr40-full-{REVISION[:7]}-{idx}-{mode}-{backend}'
            folder = '/dev/shm/'+tag
            save = ROOT/(tag+'.json')
            assert not save.exists(), 'Do not replay completed arm: '+tag
            clean = 0; deadline = time.monotonic()+1200
            while clean < 2:
                gates = list(monitors.map(scope['gate'], range(8)))
                idle = [g.get('idle', -1) if g.get('exit') == 0 else -1 for g in gates]
                clean = clean+1 if idle == [8]*8 else 0
                if clean == 1 or time.monotonic() >= deadline:
                    print('ADMISSION', tag, idle, flush=True)
                if time.monotonic() >= deadline:
                    raise RuntimeError('idle window unavailable '+tag)
                if clean < 2: time.sleep(5)
            active_tag = tag
            print('START', tag, flush=True)
            def worker(node):
                shell = f'''set -e
source /usr/local/Ascend/cann/set_env.sh
cd {STAGE}
export PYTHONPATH="$PWD${{PYTHONPATH:+:$PYTHONPATH}}"
export MASTER_ADDR={shlex.quote(scope['nodes'][0])} MASTER_PORT={49130+idx} WORLD_SIZE=8 RANK={node}
export DG_BENCH_TOKEN_TIMELINE=1 DG_BENCH_LL_BACKEND={backend} DG_BENCH_ARRIVAL={mode} MEGAMOE_TEST_RUN_ID={tag}
export DG_JIT_CACHE_DIR={STAGE}/jit ASCEND_PROCESS_LOG_PATH={folder}/ascend
mkdir -p {folder}
timeout -k 20s 550s python3 -u tests/test_mega_moe.py --num-processes 8 --hidden 5120 --intermediate-hidden 2304 --num-experts 384 --num-topk 6 --num-shared-experts 1 --activation-clamp 10 --routing balanced --num-tokens 128 --num-correctness-tests 1 --skip-prof --clock-align 1 --timer-warmups 1 --timer-dir {folder} >{folder}/worker.log 2>&1
'''
                rc,_,error = container(node, shell, 620)
                if rc:
                    _,tail,_ = container(node, 'tail -n 150 '+folder+'/worker.log')
                    lines = [line[:350] for line in tail.splitlines() if any(k in line.lower() for k in ('error:', 'failed', 'exception:', 'timeout', 'assertionerror'))]
                    return node,rc,lines[:3] or error[-300:]
                collect = '''import json,sys
from pathlib import Path
rows=[]
for p in Path(sys.argv[1]).glob('case*/rank*_timeline.json'):
 r=json.loads(p.read_text());r['inputs']=json.loads(p.with_name(p.name.replace('_timeline.json','_inputs.json')).read_text());rows.append(r)
print(json.dumps(rows))
'''
                rc,body,error = container(node, 'python3 -c '+shlex.quote(collect)+' '+shlex.quote(folder), 90)
                return node,rc,json.loads(body) if rc == 0 else error[-300:]
            futures = [pool.submit(worker, node) for node in range(8)]
            audits = []; began = time.monotonic()
            while not all(f.done() for f in futures):
                snapshot = list(monitors.map(lambda node: audit(node, tag), range(8)))
                audits.append(dict(elapsed=round(time.monotonic()-began, 2), nodes=snapshot))
                if any(not a['valid'] for a in snapshot):
                    (ROOT/(tag+'-occupancy.json')).write_text(json.dumps(audits))
                    print('CONTENDED_OR_UNVERIFIED', tag, snapshot, flush=True)
                    print('OWNED_CLEANUP', list(monitors.map(lambda node: cleanup(node,tag), range(8))), flush=True)
                    raise RuntimeError('diagnostic invalidated by concurrent or unverified NPU ownership')
                if any(f.done() and (f.exception() is not None or f.result()[1]) for f in futures):
                    print('OWNED_CLEANUP', list(monitors.map(lambda node: cleanup(node,tag), range(8))), flush=True)
                    break
                time.sleep(5)
            (ROOT/(tag+'-occupancy.json')).write_text(json.dumps(audits))
            results = [f.result() for f in futures]
            bad = [r for r in results if r[1]]
            if bad:
                print('FAILED', bad[:2], flush=True)
                raise RuntimeError('incomplete arm '+tag)
            rows = sorted([r for _,_,part in results for r in part], key=lambda r:r['rank'])
            assert [r['rank'] for r in rows] == list(range(64))
            assert len({r['origin'] for r in rows}) == 1
            assert all(r['backend'] == backend and len(r['lanes']) == 64 for r in rows)
            assert all(l['backend'] == (2 if backend == 'urma' else 1) for r in rows for l in r['lanes'].values())
            save.write_text(json.dumps(rows))
            cleanups = list(monitors.map(lambda node: cleanup(node,tag), range(8)))
            assert all(not c.get('failed') and c['owned_remaining'] == 0 for c in cleanups)
            active_tag = None
            print('FINISHED', tag, 'seconds', round(time.monotonic()-began,1), 'ownership_samples', len(audits), flush=True)
            summarize(rows, mode, backend)
            cases[(mode,backend)] = rows
            if (mode,'mem') in cases and (mode,'urma') in cases:
                compare(cases[(mode,'mem')], cases[(mode,'urma')], mode)
finally:
    if active_tag is not None:
        with ThreadPoolExecutor(8) as pool:
            print('FINAL_OWNED_CLEANUP', list(pool.map(lambda node: cleanup(node,active_tag), range(8))), flush=True)
    for client in clients: client.close()
    scope['j'].close()

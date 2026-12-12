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

REVISION = 'b1f0a9c357cd6d1bda698865c9f3892d946f71e9'
MANIFEST = {
    'deep_gemm/include/deep_gemm/mega_moe.hpp': '31eb64eb22079cb9f5cc084ffac26da2b91590697480e02dfbe602b0d32622c6',
    'deep_gemm/include/deep_gemm/mega_moe_timer_device.hpp': 'e3c82ccdabc3cfe97b990f0f49a5fc9aaa3b84dc80ab7bbeceea5a1d310c7911',
    'deep_gemm/mega/timer.py': '0d667bd5e7dbff49be585eae09f39d9f5f5ff19ee5e7cda07aa0cf3ac1f6fc6c',
    'tests/test_mega_moe.py': 'c6f558c81c0e015c24bc2daa7676be7b39fb8dde698133cf19a629da026e9a1e',
}
STAGE = '/tmp/megamoe-pr40-credit-' + REVISION[:7] + '/candidate'
ARCHIVE = '/tmp/megamoe-pr40-arrival-f6bfd7f/candidate-runtime.tar.gz'
ARCHIVE_SHA = 'e8fa71e81b0243af8669f324d6e0d7313945509824f2348cb1cf071377647031'
ROOT = Path('pr40-credit-' + REVISION[:7])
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
    metrics = {}
    def add(name, value): metrics.setdefault(name, []).append(value)
    late = 0
    for r in rows:
        assert set(r['aic_fix']) == set(r['fix_credits']) and r['aic_fix']
        for core, a in r['aic_fix'].items():
            c = r['fix_credits'][core]
            assert (a['task_sequence'], a['stage']) == (c['task_sequence'], c['stage'])
            assert c['returned_by_task'] < c['task_sequence']
            block = r['lanes']['AIV1:'+core]['blocks']['6']
            add('credit_return_to_aic_wait_issue', a['credit_wait_issue'] - c['return_issue'])
            add('aic_full_issue_to_fix_observed', block['last_fix_complete'] - a['full_event_issue'])
            add('aiv1_native_fix_wait', block['last_fix_complete'] - block['first_fix_wait'])
            add('credit_return', c['return_issue'])
            add('aic_credit_wait_issue', a['credit_wait_issue'])
            add('aic_last_store_issue', a['last_store_issue'])
            late += c['return_issue'] > a['credit_wait_issue'] + .5
    stages = ['weight_exit','reduce_enter','shared_gate_ready','metadata_wait_enter','metadata_wait_complete','first_payload_attempt','first_output_store_issue']
    report = {'backend':backend,'matched_cores':len(metrics['credit_return']),
              'credit_issued_over_0_5us_after_aic_wait':late,
              'core_medians_us':{k:median(v) for k,v in metrics.items()},
              'aiv0_core0_rank_medians_us':{k:median(r['lanes']['AIV0:0']['stages'][k] for r in rows) for k in stages},
              'first_confirm_us':median(r['first_marks'][3] for r in rows)}
    print('CREDIT_SUMMARY',summary_json(report),flush=True)


def wait_for_prior_scan():
    root = Path('runs/ep64-pr40-aiv1-ownership-ab/1')
    deadline = time.monotonic()+2400
    announced = False
    while True:
        receipts = list(root.rglob('execution.json'))
        assert len(receipts)==1, 'prior scan receipt missing or ambiguous'
        receipt = json.loads(receipts[0].read_text(encoding='utf-8'))
        state = receipt.get('status')
        if state != 'RUNNING':
            assert state == 'EXITED' and receipt.get('exit_code') == 0, 'prior scan incomplete; inspect its saved evidence before more NPU work'
            break
        if not announced:
            print('WAIT_PRIOR_SCAN',state,flush=True);announced=True
        if time.monotonic()>deadline:raise RuntimeError('prior scan still active; no new NPU run launched')
        time.sleep(10)
    saved=Path('pr40-aiv1-9ed05af')
    for label in ('mem64','mem32','urma'):
        assert len(list(saved.glob('pr40-aiv1-9ed05af-*-'+label+'.json')))==1, ('prior evidence incomplete',label)
    print('PRIOR_SCAN_COMPLETE',flush=True)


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
        wait_for_prior_scan()
        cases = {}
        for idx,(mode,backend) in enumerate([('normal','urma'),('normal','mem')]):
            tag = f'pr40-credit-{REVISION[:7]}-{idx}-{mode}-{backend}'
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
export MASTER_ADDR={shlex.quote(scope['nodes'][0])} MASTER_PORT={49340+idx} WORLD_SIZE=8 RANK={node}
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
                assert all(a['inputs']==b['inputs'] for a,b in zip(cases[(mode,'mem')],cases[(mode,'urma')]))
                print('PAIRED_INPUTS_VERIFIED',64,flush=True)
finally:
    if active_tag is not None:
        with ThreadPoolExecutor(8) as pool:
            print('FINAL_OWNED_CLEANUP', list(pool.map(lambda node: cleanup(node,active_tag), range(8))), flush=True)
    for client in clients: client.close()
    scope['j'].close()

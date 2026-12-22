"""Resume the two requested exchanges using verified build and topology; bounded output.
"""
import json
import subprocess
import tempfile
import shlex
import argparse
from pathlib import Path

REMOTE = r'''
import hashlib,json,os,re,signal,statistics,subprocess,sys,tempfile,time
from pathlib import Path
from decimal import localcontext
BASE=Path(sys.argv[1])
assert BASE.is_dir() and BASE.name.startswith('urma-rootinfo79-')
MODE=sys.argv[2]
TOKENS=tuple(int(x) for x in sys.argv[3:])
assert MODE in ('within_4p','same_zone_across_4p') and TOKENS and all(x in (8,16,32) for x in TOKENS)
PREVIOUS=Path('/root/urma-bandwidth79-qRT7tD')
SOURCE=PREVIOUS/'source/dispatch/dispatch-release'
BUILD=PREVIOUS/'build'
URMA=Path('/root/ubx-sixpeer-e5c3f2fc/urma-compat-install-09da782')
CLOCK=Path('/root/ubx-replicate4-rdma-two-groups-bs32-bc995a1-ab-188-79/clock-install')
ROUTE=Path('/root/ubx-ep16-urma-79-topology/same_zone_across_4p-rootinfo.json')
result={'directory':str(BASE),'revision':'74a12b68dd199f8116328608b641586f61231299',
        'phase':'preflight','passed':False,'workload_launched':False,'cases':[],
        'controller_pid':os.getpid(),'selected_path':MODE}
def checkpoint():
    temp=BASE/'receipt.next.json'
    temp.write_text(json.dumps(result,indent=2))
    temp.replace(BASE/'receipt.json')
checkpoint()
def stopped(signum,frame):
    result['termination_signal']=signum
    result['termination_unix']=time.time()
    checkpoint()
    raise RuntimeError('controller received signal '+str(signum))
signal.signal(signal.SIGTERM,stopped)
signal.signal(signal.SIGHUP,stopped)
def digest(p):return hashlib.sha256(p.read_bytes()).hexdigest()
def occupancy():
    busy=[]
    for dev in range(16):
        p=subprocess.run(['npu-smi','info','-t','proc-mem','-i',str(dev)],capture_output=True,text=True,timeout=10)
        assert p.returncode==0,'occupancy query failed on device '+str(dev)
        pids=sorted({int(v) for v in re.findall(r'Process id\s*:\s*(\d+)',p.stdout,re.I)})
        if pids:busy.append({'device':dev,'pids':pids})
    return busy
def short_logs(out):
    rows=[]
    for p in sorted(out.rglob('rank*.log'))[:4]:
        lines=p.read_text(errors='replace').splitlines()
        rows.append({'path':str(p.relative_to(BASE)),'tail':[x[:260] for x in lines[-7:]]})
    return rows
def dist(v):return {'min':min(v),'mean':statistics.mean(v),'median':statistics.median(v),'max':max(v)}
try:
    bindings={
        'tests/hardware/run_ep16_first_hop.py':('4098a4abaa858c32b9a906e9d382019cb5cd29953fbe661142be71d83cd1289f','243a1f9cc38055ff244a1d1f58bd80572eaf35ec3a4707b4782fbf707444328f'),
        'tests/hardware/ep16_first_hop.cpp':('68223e1b72f9bdcabee70e12b6fbfb82303d87944b644a01fb4c00884f9235b8','97fd012f21334671724a274029db41ebfbcf85bf3bc3311f9002d6690bf5bdf3')}
    result['source_bindings']=[]
    for name,(expected_raw,expected_lf) in bindings.items():
        raw=(SOURCE/name).read_bytes();actual=hashlib.sha256(raw).hexdigest()
        assert actual==expected_raw,'source raw hash mismatch: '+name
        assert hashlib.sha256(raw.replace(bytes([13,10]),bytes([10]))).hexdigest()==expected_lf,'source LF hash mismatch: '+name
        result['source_bindings'].append({'file':name,'raw_sha256':actual,'lf_sha256':expected_lf,'crlf_count':raw.count(bytes([13,10]))})
    prior=json.loads((PREVIOUS/'receipt.json').read_bytes())
    for name,sha in prior['binaries'].items():assert digest(BUILD/name)==sha,'binary changed: '+name
    assert prior['dependencies']['urma_install']==str(URMA),'URMA install mismatch'
    raw=ROUTE.read_bytes()
    assert hashlib.sha256(raw).hexdigest()=='07013a0da7c743dce5110e62a0e96ec4a6c386d89a90901289e17ea39bcd3068','RootInfo hash mismatch'
    copy=BASE/'rootinfo.json';copy.write_bytes(raw)
    result['rootinfo_sha256']=digest(copy)
    result['binaries']=prior['binaries']
    result['occupancy_before']=occupancy()
    assert not result['occupancy_before'],'external occupancy detected; no tests launched'
    sys.path.insert(0,str(SOURCE/'tests/hardware'))
    import run_ep16_first_hop as runner
    from clock_results import correct
    for path,devices,route in [('within_4p',[0,1,2,3],'topology'),('same_zone_across_4p',[0,4,8,12],'port_count_exact:4')]:
        if path!=MODE:continue
        result['phase']=path
        checkpoint()
        assert not occupancy(),'occupancy changed before path launch'
        out=BASE/path
        env=os.environ.copy()
        for key in ('ASCEND_VISIBLE_DEVICES','ASCEND_RT_VISIBLE_DEVICES'):env.pop(key,None)
        env['LD_LIBRARY_PATH']=':'.join([str(URMA/'lib'),str(URMA/'lib64'),env.get('LD_LIBRARY_PATH','')])
        env['TILEXR_UDMA_ROOTINFO_PATH']=str(copy)
        env['UBX_EP16_URMA_QP_ROUTE']=route
        cmd=['python3',str(SOURCE/'tests/hardware/run_ep16_first_hop.py'),'--build',str(BUILD),'--output',str(out),
             '--exchange','--forwarders','8','--urma','--clock-install',str(CLOCK),'--path',path,
             '--tokens','8','16','32','--token-bytes','4096','--warmup','10','--measured','50','--tick-hz','1000000000','--port','21000']
        result['workload_launched']=True
        checkpoint()
        log=BASE/(path+'.log')
        with log.open('wb') as stream:
            p=subprocess.Popen(cmd,env=env,stdout=stream,stderr=subprocess.STDOUT,start_new_session=True)
            result['active_launcher_pid']=p.pid
            checkpoint()
            deadline=time.monotonic()+1000
            try:
                while True:
                    try:
                        code=p.wait(timeout=10)
                        break
                    except subprocess.TimeoutExpired:
                        result['last_heartbeat_unix']=time.time()
                        checkpoint()
                        print(json.dumps({'heartbeat':True,'path':path,'directory':str(BASE)}),flush=True)
                        if time.monotonic()>=deadline:raise RuntimeError('path execution timed out')
            except BaseException:
                try:os.killpg(p.pid,signal.SIGTERM)
                except ProcessLookupError:pass
                try:p.wait(timeout=5)
                except subprocess.TimeoutExpired:
                    try:os.killpg(p.pid,signal.SIGKILL)
                    except ProcessLookupError:pass
                    p.wait(timeout=5)
                raise
            if code:
                try:os.killpg(p.pid,signal.SIGTERM)
                except ProcessLookupError:pass
                result['worker_logs']=short_logs(out)
                result['controller_tail']=[x[:240] for x in log.read_text(errors='replace').splitlines()[-5:]]
                raise RuntimeError(path+' worker/controller exit '+str(code))
        for tokens in TOKENS:
            case=out/path/('tokens'+str(tokens));s=json.loads((case/'summary.json').read_bytes())
            assert s['passed'] and s['backend']=='urma' and s['measured']==50 and s['warmup']==10
            assert list(s['devices'])==devices and s['clock_aligned']
            item={'path':path,'tokens_per_peer':tokens,'token_bytes':4096,'valid':50,'warmup':10,
                  'route':route,'bytes_per_rank':s['bytes_per_rank'],'per_rank':[],'start_skew_us':s['start_skew_us']}
            starts=[];ends=[]
            for rank,dev in enumerate(devices):
                rows=runner.read_timings(case/f'rank{rank}.timings.jsonl',60)[10:]
                models=json.loads((case/f'rank{rank}.timings.jsonl.clock.json').read_bytes())
                duration=[(r['drain_end']-r['issue_begin'])/1000 for r in rows]
                item['per_rank'].append({'device':dev,'duration_us':dist(duration),
                    'payload_GBs':dist([s['bytes_per_rank']/t/1000 for t in duration]),
                    'wqe_to_doorbell':s['per_rank'][str(dev)]['wqe_to_doorbell'],
                    'doorbell_to_cqe':s['per_rank'][str(dev)]['doorbell_to_cqe']})
                with localcontext() as c:
                    c.prec=40
                    starts.append([correct(models,r['issue_begin']) for r in rows])
                    ends.append([correct(models,r['drain_end']) for r in rows])
            window=[float(max(e)-min(b))/1000 for b,e in zip(zip(*starts),zip(*ends))]
            item['system_duration_us']=dist(window)
            item['system_payload_GBs']=dist([s['total_bytes_per_round']/t/1000 for t in window])
            result['cases'].append(item)
        result.pop('active_launcher_pid',None)
        checkpoint()
    result['occupancy_after']=occupancy()
    result['phase']='complete';result['passed']=True
except Exception as exc:
    result['error']=type(exc).__name__+': '+str(exc)
finally:
    checkpoint()
# Full evidence remains local. Return selected statistics, with a strict cap including escaping.
report=json.dumps(result,ensure_ascii=True,separators=(',',':'))
if len(report.encode())>20000:
    report=json.dumps({k:result[k] for k in ('directory','revision','phase','passed','workload_launched')},separators=(',',':'))
print(report)
raise SystemExit(0 if result['passed'] else 1)
'''
parser=argparse.ArgumentParser()
parser.add_argument('--args-file',type=Path,required=True)
args=json.loads(parser.parse_args().args_file.read_text())
mode=args['path'];tokens=tuple(args.get('tokens',[8]))
assert mode in ('within_4p','same_zone_across_4p') and all(x in (8,16,32) for x in tokens)
host='root@90.90.93.79'
opts=['-o','BatchMode=yes','-o','ConnectTimeout=10','-o','ServerAliveInterval=10']
work=Path(tempfile.mkdtemp(prefix='urma-resume-green-'))
script=work/'remote_resume.py';script.write_bytes(REMOTE.encode())
report={'passed':False,'stage':'prepare'}
exit_code=1
try:
    p=subprocess.run(['ssh',*opts,host,'mktemp -d /root/urma-rootinfo79-XXXXXX'],capture_output=True,text=True,timeout=40)
    assert p.returncode==0,'directory creation failed: '+p.stderr[-300:]
    directory=p.stdout.strip()
    assert directory.startswith('/root/urma-rootinfo79-') and '/' not in directory[len('/root/'):]
    report['directory']=directory
    p=subprocess.run(['scp',*opts,str(script),host+':'+directory+'/remote_resume.py'],capture_output=True,text=True,timeout=60)
    assert p.returncode==0,'script upload failed: '+p.stderr[-300:]
    command='source /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null 2>&1; python3 '+directory+'/remote_resume.py '+directory+' '+mode+' '+' '.join(map(str,tokens))
    p=subprocess.run(['ssh',*opts,host,'bash -lc '+shlex.quote(command)],capture_output=True,timeout=2300)
    (work/'ssh.stdout').write_bytes(p.stdout);(work/'ssh.stderr').write_bytes(p.stderr)
    exit_code=p.returncode
    try:report=json.loads(p.stdout.decode().splitlines()[-1])
    except Exception:
        report.update(stage='ssh_or_output',ssh_exit=p.returncode,ssh_error=p.stderr.decode(errors='replace')[-600:])
except Exception as exc:
    report['error']=type(exc).__name__+': '+str(exc)
output=json.dumps(report,ensure_ascii=True,separators=(',',':'))
if len(json.dumps({'summary':'Direct EXEC (no AI review):'+output,'envelope':'x'*1500},ensure_ascii=True).encode())>29000:
    output=json.dumps({k:report.get(k) for k in ('directory','phase','passed','error','ssh_exit')},separators=(',',':'))
Path('urma-rootinfo-resume-summary.json').write_text(output)
print(output)
raise SystemExit(exit_code)

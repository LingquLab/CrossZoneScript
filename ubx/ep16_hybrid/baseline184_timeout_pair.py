"""Compare only first BS512 warmups with effective QP timeouts 18 and 19 on .184."""
import argparse
import hashlib
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess
import sys
import tempfile

BASE='ccfe74629aad0a1dc612fec11df6ac2bca5269b6'
REVISION='66f0ddf9bb7c76b4b171b8ba13f4781a13f92c47'
ROOT='/root/ubx-ep16-task-audit-'+REVISION[:12]
HOST='root@90.90.93.184'
OPTIONS=['-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes']


def main(reverse=False,path_warm=False,clean_path=False):
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    supplied=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    assert supplied=={'host':HOST,'bs':512,'revision':BASE,'task_audit_revision':REVISION}
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(win) if win.exists() else shutil.which('ssh')
    scp=str(win.with_name('scp.exe')) if win.exists() else shutil.which('scp')
    assert ssh and scp
    assert not clean_path or path_warm
    assert not (reverse and path_warm)
    if clean_path:
        case_order=((13,18),(14,18));label='path-clean'
    elif path_warm:
        case_order=((11,18),(12,18));label='path-warm'
    elif reverse:
        case_order=((9,19),(10,18));label='timeout-reverse'
    else:
        case_order=((7,18),(8,19));label='timeout-pair'
    reuse=reverse or path_warm
    log=Path('ep16-baseline184-'+label+'-prepare.green.log')
    def call(command,payload=None,timeout=180):
        completed=subprocess.run(command,input=payload,capture_output=True,timeout=timeout)
        with log.open('ab') as stream:stream.write(completed.stdout+completed.stderr)
        assert completed.returncode==0,'timeout comparison preparation/collection failed; saved '+str(log)
        return completed.stdout
    def remote(command,payload=None,timeout=180):
        return call([ssh,*OPTIONS,HOST,shlex.join(command)],payload,timeout)
    if reuse:
        validate='''import hashlib,json,pathlib,sys
root=pathlib.Path(sys.argv[1]);build=root/'host-build'
assert (root/'build-revision').read_text().strip()==sys.argv[2]
assert (root/'build-status.txt').read_text().strip()=='complete 0'
assert hashlib.sha256((build/'ubx_dispatch_hardware_ep16').read_bytes()).hexdigest()=='99148dd2292c893e48be02b466d5e98885024cb93d836c6ecc0c02b2f91c5def'
provenance=json.loads((build/'baseline-host-provenance.json').read_text())
assert provenance['task_audit_revision']==sys.argv[2]
assert hashlib.sha256(pathlib.Path(provenance['runtime_loader_resolution']).read_bytes()).hexdigest()==provenance['runtime_sha256']
for attempt in json.loads(sys.argv[3]):
 assert not (pathlib.Path('/root/ubx-ep16-urma-ccfe74629aad')/('bs512-full-rdma31.5-'+str(attempt))).exists(),'new evidence directory already exists'
'''
        remote(['python3','-c',validate,ROOT,REVISION,json.dumps([attempt for attempt,_ in case_order])])
    else:
        remote(['python3','-c','import pathlib,sys;assert not pathlib.Path(sys.argv[1]).exists(),"diagnostic directory exists; inspect saved effects before replay"',ROOT])
    cases=[]
    with tempfile.TemporaryDirectory(prefix='ep16-timeout-pair-',dir=Path.cwd(),ignore_cleanup_errors=True) as tmp:
        work=Path(tmp).resolve()
        if not reuse:
            repo=work/'candidate';archive=work/'source.tar.gz'
            call(['git','init','--quiet',str(repo)])
            call(['git','-c','http.version=HTTP/1.1','-c','http.https://github.com/.sslVerify=false','-C',str(repo),
                  'fetch','--no-tags','--depth=1','https://github.com/LingquLab/TileXR.git',REVISION],timeout=240)
            assert call(['git','-C',str(repo),'rev-parse','FETCH_HEAD']).decode().strip()==REVISION
            call(['git','-C',str(repo),'archive','--format=tar.gz','-o',str(archive),REVISION,'dispatch/dispatch-release'])
            digest=hashlib.sha256(archive.read_bytes()).hexdigest()
            remote(['mkdir',ROOT]);call([scp,*OPTIONS,str(archive),HOST+':'+ROOT+'/source.tar.gz'],timeout=240)
            setup='set -e\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null 2>&1\nexec '+shlex.join(['python3','-',digest,REVISION])+'\n'
            remote(['bash','-lc',setup],Path(__file__).with_name('baseline184_launch_audit_build.py').read_bytes(),timeout=900)
        for attempt,timeout in case_order:
            args={**supplied,'audit_attempt':attempt,'query_qp_attributes':True,
                  'capture_nic_counters':True,'qp_timeout_probe':timeout}
            if path_warm:args['path_warmup']=attempt==case_order[0][0]
            if clean_path:args['occupancy_guard']=True
            args_file=work/('timeout-'+str(timeout)+'.json');args_file.write_text(json.dumps(args))
            completed=subprocess.run([sys.executable,str(Path(__file__).with_name('baseline512.py')),
                                      '--args-file',str(args_file)],capture_output=True,timeout=1200 if path_warm else 720)
            Path('ep16-baseline184-timeout-'+str(timeout)+'-attempt'+str(attempt)+'.green.log').write_bytes(completed.stdout+completed.stderr)
            collected=remote(['python3','-',str(attempt)],
                Path(__file__).with_name('baseline184_launch_audit_results.py').read_bytes(),timeout=90)
            row=json.loads(collected)
            snapshots=row['round0_sync_snapshots']
            case={'timeout':timeout,'attempt':attempt,'evidence':row['evidence'],
                  'runner_exit_code':completed.returncode,'full_baseline_test_passed':row['baseline_test_passed'],
                  'phase':row['baseline_phase'],'runner_error':row['baseline_error'],
                  'collection_complete':row['collection_complete'],'first_warmup_only':row['first_warmup_only'],
                  'captured_ranks':len(snapshots),'output_matches_ranks':sum(s['output_matches'] for s in snapshots),
                  'sync_success_ranks':sum(s['sync_rc']==0 for s in snapshots),
                  'duration_clock_frequency_hz':1000000000,
                  'dispatch_duration_us_by_rank':{str(s['rank']):round((s['last_core_end']-s['first_core_start'])/1000,3) for s in snapshots},
                  'barrier_duration_us_by_rank':{str(s['rank']):round((s['barrier'][1]-s['barrier'][0])/1000,3) for s in snapshots},
                  'qp_query_count':row['qp_query_count'],'qp_query_status_counts':row['qp_query_status_counts'],
                  'qp_submitted_timeouts':row['qp_submitted_timeouts'],'qp_observed_timeouts':row['qp_observed_timeouts'],
                  'qp_effective_parameters':row['qp_effective_parameters'],
                  'qp_peer_psn_mismatch_count':row.get('qp_peer_psn_mismatch_count'),
                  'queue_error_counts':row['queue_error_counts'],'queue_cq_boundaries':row['queue_cq_boundaries'],
                  'profile_status_counts':row['profile_status_counts'],
                  'nic_mac_packet_deltas':row.get('nic_mac_packet_deltas'),
                  'nic_relevant_deltas':row.get('nic_counters',{}).get('nic_relevant_deltas'),
                  'provenance':row['provenance'],
                  'later_rounds_submitted':any(any(index>0 for index in rounds) for rounds in row['submitted_rounds_per_rank'])}
            if path_warm:
                case.update(path_warmup=row['path_warmup'],cooldown=row['cooldown'],path_warmup_enabled=args['path_warmup'])
            if clean_path:case['occupancy_observations']=row['occupancy_observations']
            cases.append(case)
            Path('ep16-baseline184-'+label+'-partial.json').write_text(json.dumps(cases))
            if not row['collection_complete'] or len(snapshots)!=16:
                detail={'attempt':attempt,'captured_ranks':len(snapshots),'phase':row['baseline_phase'],
                        'error':row['baseline_error'],'occupancy':row.get('occupancy_observations')}
                raise RuntimeError('incomplete first-warmup capture; later case not launched; '+json.dumps(detail,separators=(',',':')))
            assert row['first_warmup_only'] and not case['later_rounds_submitted']
            assert row['qp_query_count']==384 and row['qp_query_status_counts']=={'0':384}
            assert row['qp_submitted_timeouts']=={str(timeout):384} and row['qp_observed_timeouts']=={str(timeout):384}
            assert row.get('qp_peer_psn_mismatch_count')==0
            if path_warm:
                assert row['cooldown']['age_before_calibration_seconds']>=360
                if args['path_warmup']:assert row['path_warmup']['successful_paths']==24
                else:assert row['path_warmup']['control_delay_ms']==cases[0]['path_warmup']['elapsed_ms']
            if clean_path:
                observations=row['occupancy_observations']
                assert set(observations)=={'initialized','round0_snapshot_captured'}
                assert all(record['clean'] and record['worker_count']==16 for record in observations.values()),'concurrent or unidentified activity invalidated the control'
    output={'experiment_completed':True,'diagnostic_only':True,'host':HOST,'bs':512,
            'occupancy_guard_enabled':clean_path,
            'timeout_order':[case['timeout'] for case in cases],
            'baseline_revision':BASE,'host_diagnostic_revision':REVISION,'cases':cases,
            'scope':'one initial BS512 warmup per case; intentional stop, no full 10+50 baseline qualification'}
    assert cases[0]['provenance']==cases[1]['provenance']
    maxima=[max(case['dispatch_duration_us_by_rank'].values()) for case in cases]
    if path_warm:
        output['max_dispatch_us_by_path_warmup']={'enabled':maxima[0],'disabled':maxima[1]}
        output['duration_max_ratio_unwarmed_to_warmed']=maxima[1]/maxima[0] if maxima[0]>0 else None
    else:
        output['max_dispatch_us_by_timeout']={str(case['timeout']):value for case,value in zip(cases,maxima)}
        by_timeout=output['max_dispatch_us_by_timeout']
        output['duration_max_ratio_19_to_18']=by_timeout['19']/by_timeout['18'] if by_timeout['18']>0 else None
    text=json.dumps(output,separators=(',',':'));assert len(text.encode())<30000
    print(text)


if __name__=='__main__':main()

"""Execute the retained EP16 BS512 baseline once and report its original outcome."""
import argparse
import json
import os
from pathlib import Path
import shlex
import shutil
import subprocess


def main():
    parser=argparse.ArgumentParser();parser.add_argument('--args-file',type=Path,required=True)
    args=json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    assert args['host'] in ('root@90.90.93.188','root@90.90.93.184')
    assert args['revision']=='ccfe74629aad0a1dc612fec11df6ac2bca5269b6' and args['bs']==512
    if args['host'].endswith('.184'):
        config={'host':args['host'],'root':'/root/ubx-ep16-urma-ccfe74629aad',
                'clock_install':'/root/ubx-ep32-source-00ed054.iNcRKRtv/clock-install','attempt':1}
        toolkit='/usr/local/Ascend/cann-9.3.0/set_env.sh'
        runtime=config['root']+'/runtime-install'
    else:
        config={'host':args['host'],'root':'/root/ubx-ep16-hybrid-ccfe74629aad',
                'clock_install':'/root/ubx-replicate4-rdma-two-groups-bs32-bc995a1-ab-188-79/clock-install','attempt':11}
        toolkit='/usr/local/Ascend/cann-9.2.T101/set_env.sh'
        runtime='/root/ubx-replicate4-rdma-two-groups-bs32-bc995a1-ab-188-79/runtime-install'
    if 'compat_runtime_revision' in args:
        import re
        revision=args['compat_runtime_revision'];assert re.fullmatch('[0-9a-f]{40}',revision)
        assert args['host']=='root@90.90.93.188'
        config['runtime_revision']=revision
        config['runtime_root']='/root/ubx-ep16-urma-'+revision[:12]
        config['attempt']=12
        runtime=config['runtime_root']+'/runtime-install'
    if 'private_provider_revision' in args:
        assert 'compat_runtime_revision' not in args and args['host']=='root@90.90.93.188'
        assert args['private_provider_revision']=='3cd06b0f40d222adcddae35a2205113fde7219be'
        config['private_provider_revision']=args['private_provider_revision']
        config['build']='/root/ubx-ep16-urma-3cd06b0f40d2/baseline-host-build'
        config['attempt']=args.get('baseline_attempt',13)
        assert config['attempt'] in (13,14)
    if 'task_audit_revision' in args:
        assert args['host']=='root@90.90.93.184' and 'private_provider_revision' not in args
        assert (args['task_audit_revision'],args.get('audit_attempt',2)) in (
            ('b299cc8a9e0bb0a1ac936e504794dab22f64adbd',2),
            ('5577b76027980fce523ee868e2221e62aed6a1be',3),
            ('44fd4add3bed52f91c7ef5206e0ea8efbccb60db',4),
            ('44fd4add3bed52f91c7ef5206e0ea8efbccb60db',5),
            ('f74342cefbf62a21b4585dac83630189da4028d6',6),
            ('66f0ddf9bb7c76b4b171b8ba13f4781a13f92c47',7),
            ('66f0ddf9bb7c76b4b171b8ba13f4781a13f92c47',8),
            ('66f0ddf9bb7c76b4b171b8ba13f4781a13f92c47',9),
            ('66f0ddf9bb7c76b4b171b8ba13f4781a13f92c47',10),
            ('66f0ddf9bb7c76b4b171b8ba13f4781a13f92c47',11),
            ('66f0ddf9bb7c76b4b171b8ba13f4781a13f92c47',12),
            ('66f0ddf9bb7c76b4b171b8ba13f4781a13f92c47',13),
            ('66f0ddf9bb7c76b4b171b8ba13f4781a13f92c47',14))
        config['task_audit_revision']=args['task_audit_revision']
        config['build']='/root/ubx-ep16-task-audit-'+args['task_audit_revision'][:12]+'/host-build'
        config['attempt']=args.get('audit_attempt',2)
        if args.get('capture_nic_counters'):
            assert config['attempt'] in (5,6,7,8,9,10,11,12,13,14)
            config['capture_nic_counters']=True
        if args.get('query_qp_attributes'):
            assert config['attempt'] in (6,7,8,9,10,11,12,13,14)
            config['query_qp_attributes']=True
        if 'qp_timeout_probe' in args:
            assert (config['attempt'],args['qp_timeout_probe']) in ((7,18),(8,19),(9,19),(10,18),(11,18),(12,18),(13,18),(14,18))
            config['qp_timeout_probe']=args['qp_timeout_probe']
        if 'path_warmup' in args:
            assert (config['attempt'],args['path_warmup']) in ((11,True),(12,False),(13,True),(14,False))
            config['path_warmup']=args['path_warmup']
        if config['attempt'] in (13,14):
            assert args.get('occupancy_guard') is True and 'path_warmup' in config
            config['occupancy_guard']=True
    win=Path(os.environ.get('WINDIR','C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh=str(win) if win.exists() else shutil.which('ssh')
    setup='set -e\nsource '+shlex.quote(toolkit)+' >/dev/null 2>&1\n'
    setup+='export LD_LIBRARY_PATH='+shlex.quote(runtime+'/lib:'+runtime+'/lib64:'+config.get('build',config['root']+'/dispatch-build'))+':"${LD_LIBRARY_PATH:-}"\n'
    setup+='exec '+shlex.join(['python3','-',json.dumps(config,separators=(',',':'))])+'\n'
    payload=Path(__file__).with_name('baseline512_remote.py').read_bytes()
    if config.get('path_warmup'):
        payload=Path(__file__).with_name('baseline184_path_warm_helper.py').read_bytes()+b'\n'+payload
    if config.get('occupancy_guard'):
        payload=Path(__file__).with_name('baseline184_occupancy_observation.py').read_bytes()+b'\n'+payload
    result=subprocess.run([ssh,'-o','BatchMode=yes','-o','ConnectTimeout=12','-o','StrictHostKeyChecking=yes',args['host'],shlex.join(['bash','-lc',setup])],
                          input=payload,capture_output=True,timeout=1100 if 'path_warmup' in config else 650)
    log=Path('ep16-baseline-bs512-ccfe746-'+args['host'].rsplit('.',1)[1]+'-'+str(config['attempt'])+'.green.log');log.write_bytes(result.stdout+result.stderr)
    if result.returncode:
        try:
            row=json.loads(result.stdout)
            detail=json.dumps({k:row[k] for k in ('phase','error','verified_rounds_per_rank','worker_error_patterns','clock_models')},separators=(',',':'))
        except (ValueError,KeyError):detail=result.stderr.decode(errors='replace')[-1600:]
        raise RuntimeError('BS512 baseline failed; saved '+str(log)+'; '+detail)
    row=json.loads(result.stdout);assert row['test_passed'] and row['revision']==args['revision']
    row['cann_environment_script']=toolkit;row['runtime_install']=runtime
    print(json.dumps(row,separators=(',',':')))


if __name__=='__main__':main()

# Copyright (c) 2026 TileXR Project.
# 复用已通过的 AllGather 环境资格，独立测量 Fullmesh 和混合模式并立即在绿区保存每项原始证据。
import argparse
import datetime
import json
from pathlib import Path
import re
import shlex
import subprocess
import sys

parser=argparse.ArgumentParser();parser.add_argument('--args-file',required=True)
args=json.loads(Path(parser.parse_args().args_file).read_text(encoding='utf-8'))
job=args['job_id'];revision='5f16f81befb34e08111852e2a9532929a0f0db4b'
assert job=='447a1b93-5793-4e51-9ee3-e2ed3d0a3af5'
stamp=datetime.datetime.now(datetime.timezone.utc).strftime('%Y%m%dT%H%M%SZ')
local=Path('D:/work/TileXR-results')/job/('ports-'+stamp);local.mkdir(parents=True)
key=Path('D:/work/盘古训练关键问题/pem/public_huabei3_fp8.pem');assert key.is_file()
ssh=['ssh','-T','-o','BatchMode=yes','-o','IdentitiesOnly=yes','-o','StrictHostKeyChecking=yes','-o','ConnectTimeout=10',
     '-i',str(key),'-p','30784','root@csbjupyter.siye.cn-north-12g.console-his.huaweicloud.com']

def call(tag,fields):
    child=dict(revision=revision,job_id=job,ssh_port=30784,run_tag=tag,**fields)
    request=local/(tag+'-request.json');request.write_text(json.dumps(child),encoding='utf-8')
    result=subprocess.run([sys.executable,str(Path(__file__).with_name('bridge.py')),'--args-file',str(request)],
                          capture_output=True,text=True,timeout=fields['timeout']+60)
    (local/(tag+'-stdout.log')).write_text(result.stdout,encoding='utf-8')
    (local/(tag+'-stderr.log')).write_text(result.stderr,encoding='utf-8')
    values=[]
    for line in result.stdout.splitlines():
        try:value=json.loads(line)
        except ValueError:continue
        if isinstance(value,dict) and value.get('task')=='urma8p':values.append(value)
    if not values:
        print(json.dumps(dict(stage='port_measure_stop',case=tag,status='UNKNOWN',exit_code=result.returncode,green_directory=str(local))),flush=True)
        return None,result.returncode
    return values[-1],result.returncode


def snapshot(mode,tag=None):
    tag=tag or 'j447-ports-'+mode
    worker=Path(__file__).with_name('job447a_allgather_remote.py').read_text(encoding='utf-8')
    payload=dict(job_id=job,action='snapshot_current_ports',mode=mode,tag=tag)
    result=subprocess.run(ssh+['python3 - '+shlex.quote(json.dumps(payload))],input=worker,capture_output=True,text=True,timeout=60)
    (local/(mode+'-download-stdout.log')).write_text(result.stdout,encoding='utf-8')
    (local/(mode+'-download-stderr.log')).write_text(result.stderr,encoding='utf-8')
    values=[]
    for line in result.stdout.splitlines():
        try:value=json.loads(line)
        except ValueError:continue
        if isinstance(value,dict) and 'files' in value:values.append(value)
    if result.returncode or len(values)!=1:
        print(json.dumps(dict(stage='port_raw_save',operator_mode=mode,status='FAIL',green_directory=str(local))),flush=True)
        return None
    saved=local/mode;saved.mkdir()
    for name,content in values[0]['files'].items():
        path=Path(name);assert not path.is_absolute() and '..' not in path.parts
        target=saved/path;target.parent.mkdir(parents=True,exist_ok=True);target.write_text(content,encoding='utf-8')
    summary_path=saved/('ports-'+mode+'-'+tag)/'summary.json'
    report=json.loads(summary_path.read_text(encoding='utf-8'))
    errors=[]
    for path in summary_path.parent.glob('rank*.log'):
        lines=[line[:650] for line in path.read_text(encoding='utf-8',errors='replace').splitlines() if ' FAIL ' in line]
        if lines:errors.append(dict(file=path.name,error=lines[0]))
    sample_groups={}
    for row in report.get('samples',[]):
        if row.get('active_window'):sample_groups.setdefault(row['role'],[]).append(row)
    groups=[];per_device=[]
    for role,rows in sample_groups.items():
        groups.append(dict(role=role,endpoints=len({(r['device'],r['udie'],r['port']) for r in rows}),
             TX_min=min(r['TX'] for r in rows),TX_mean=sum(r['TX'] for r in rows)/len(rows),TX_max=max(r['TX'] for r in rows),
             RX_min=min(r['RX'] for r in rows),RX_mean=sum(r['RX'] for r in rows)/len(rows),RX_max=max(r['RX'] for r in rows)))
        for device in range(8):
            ports=[r for r in rows if r['device']==device]
            if ports:per_device.append(dict(device=device,role=role,sampled_endpoints=len(ports),
                 sum_sampled_TX_MBps=sum(r['TX'] for r in ports),sum_sampled_RX_MBps=sum(r['RX'] for r in ports)))
    measured=dict(stage='port_measurement_saved',operator_mode=mode,functional_check=report.get('functional_check'),
        bandwidth_qualification=report.get('status'),unit=report.get('unit'),active_samples=sum(len(r) for r in sample_groups.values()),
        groups=groups,per_device=per_device,first_rank_errors=errors,raw_data_pushed_to_tilexr=False,green_directory=str(saved),
        aggregate_note='逐口采样数值求和，并非同步瞬时计数或 AllGather 算法带宽')
    (saved/'measurement-summary.json').write_text(json.dumps(measured,ensure_ascii=False,indent=2),encoding='utf-8')
    print(json.dumps(measured),flush=True)
    return report

if __name__=='__main__':
    setup=[('j447-reuse',dict(action='reuse_existing_build',timeout=60,archive_sha256='a6118117a8802b54feb47d0633b079bd59bafb7300d65835d4191db61a0dc195')),
           ('j447-exec',dict(action='restore_test_executable_modes',timeout=60))]
    for mode,size in [('fullmesh',512),('hybrid',65540)]:
        setup.append(('j447-smoke-'+mode,dict(action='run_smoke',operator_mode=mode,peer_bytes=size,checks=8,warmup=2,iterations=3,batches=1,
               run_seconds=120,chunk_kib=2048,payload_batch=8 if mode=='fullmesh' else 4,require_device_status=True,timeout=180)))
    for tag,fields in setup:
        value,code=call(tag,fields)
        if value is None:raise SystemExit(0)
        print(json.dumps(dict(stage='port_measure_prerequisite',case=tag,status='PASS' if code==0 else 'FAIL',
              errors=value.get('errors',[]),validated_ranks=sum(r['validated'] for r in value.get('ranks',[])))),flush=True)
        if code:raise SystemExit(0)
    for mode,iterations in [('fullmesh',4000),('hybrid',20000)]:
        state,code=call('j447-idle-'+mode,dict(action='inspect_device_availability',timeout=45))
        if state is None or code or state.get('idle_device_count')!=8 or state.get('processes'):
            print(json.dumps(dict(stage='port_measure_stop',case=mode,status='BUSY_OR_UNKNOWN')),flush=True);break
        value,code=call('j447-ports-'+mode,dict(action='run_port_screen',operator_mode=mode,screen_iterations=iterations,
                      screen_samples=1,screen_workers=16,screen_timeout=240,timeout=350))
        if value is None:break
        report=snapshot(mode)
        if report is None:break
        # 两个独立 kernel 分别保留结果；只有确认设备已空闲，才允许下一项测量。
        state,query_code=call('j447-after-'+mode,dict(action='inspect_device_availability',timeout=45))
        if state is None or query_code or state.get('idle_device_count')!=8 or state.get('processes'):
            print(json.dumps(dict(stage='port_measure_stop',case=mode,status='NOT_IDLE_AFTER_TEST')),flush=True);break

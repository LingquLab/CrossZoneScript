"""独立容器构建并运行TileXR memory EP2；只使用0/1卡，不执行HCCL或RDMA测试。"""
import datetime
import hashlib
import json
import os
from pathlib import Path
import signal
import socket
import subprocess
import sys

RUNTIME = '8b395cbbbc3ac57cb6d6cd8ab869338238e3efaa'
TOOLING = '379942e479be956b79e2e309ab0db573f60315bf'
TILEXR = '3ce0285df164abbb52beff5a320ce52452964310'
ROOT = Path('/home/c00996840/ai/ArcVexa')


def main():
    state = ROOT / '.arcvexa/docker-validation' / RUNTIME
    receipt = state / 'tilexr-memory-probe.json'
    name = 'arc-vexa-docker-' + RUNTIME[:12] + '-tilexr-memory'
    data = ROOT / 'run/docker' / (RUNTIME[:12] + '-tilexr-memory')
    tooling = ROOT / '.arcvexa/docker-tooling' / TOOLING
    launcher = tooling / 'tools/docker/container.sh'
    result = dict(status='failed', phase='tilexr-memory-probe', runtime_candidate=RUNTIME, host_tooling_commit=TOOLING,
                  tilexr_gitlink=TILEXR, container=name, image_rebuilt=False, npu_tests_run=False,
                  workload='tilexr', implementation='memory', operation='dispatch-combine',
                  fixture=dict(world_size=2,devices=[0,1],bs=4,hidden=256,topk=2,experts=2,loops=1))
    stage = 'validate_scope'
    claimed = False
    owned = False
    log = None

    def run(argv, timeout=60, capture=False, allowed=(0,)):
        p = subprocess.Popen(list(map(str, argv)), cwd=ROOT, stdin=subprocess.DEVNULL,
                             stdout=subprocess.PIPE if capture else log, stderr=log, start_new_session=True)
        try:
            out, _ = p.communicate(timeout=timeout)
        except subprocess.TimeoutExpired:
            os.killpg(p.pid, signal.SIGTERM)
            try:
                p.communicate(timeout=15)
            except subprocess.TimeoutExpired:
                os.killpg(p.pid, signal.SIGKILL)
                p.communicate(timeout=15)
            raise
        if p.returncode not in allowed:
            raise subprocess.CalledProcessError(p.returncode, 'scoped-tilexr-memory-command')
        return p.returncode, out.decode().strip() if capture else ''

    def occupancy():
        inventory = dict(version=1, defaults=dict(devices=[0,1],probe_timeout_seconds=15),
                         environments=[dict(name='tilexr-memory-local',ssh='local')])
        checker = ROOT / '.arcvexa/packages/docker' / RUNTIME[:12] / 'unpacked/check_npu_status.py'
        p = subprocess.run([sys.executable,str(checker),'-'],input=json.dumps(inventory).encode(),
                           stdout=subprocess.PIPE,stderr=log,timeout=60)
        assert p.returncode in (0,1,3)
        report = json.loads(p.stdout)
        devices = [dict(id=item['id'],state=item['state']) for item in report['environments'][0]['devices']]
        return p.returncode == 0 and report['safe_to_use'], devices

    try:
        assert os.geteuid() == 0 and state.is_dir() and not state.is_symlink()
        assert not receipt.exists() and not data.exists(), 'memory_probe_already_attempted_requires_inspection'
        previous = json.loads((state / 'rdma-hrn5-probe.json').read_text())
        assert previous['owned_container_stopped'] and previous['devices_passed'] == [0,1]
        assert previous['host_tooling_commit'] == TOOLING
        for path, digest in previous['host_tooling_sha256'].items():
            assert path in ('tools/docker/container.sh','tools/common/tool_logging.sh')
            assert hashlib.sha256((tooling/path).read_bytes()).hexdigest() == digest
        stamp = datetime.datetime.now().strftime('%Y%m%d_%H%M%S')
        log_path = ROOT / 'run/scripts' / ('green-docker-tilexr-memory_' + stamp + '.log')
        log = log_path.open('xb')
        result['logs'] = str(log_path)
        _, text = run(['docker','container','inspect',previous['container']],capture=True)
        assert json.loads(text)[0]['State']['Status'] == 'exited'
        code, _ = run(['docker','container','inspect',name],capture=True,allowed=(0,1))
        assert code == 1
        stage = 'occupancy_before_build'
        idle, observed = occupancy()
        result['pre_build_occupancy'] = observed
        assert idle, 'selected_devices_not_idle'
        with receipt.open('x',encoding='utf-8') as output:
            json.dump(dict(result,status='started'),output)
        claimed = True
        stage = 'create_memory_container'
        owned = True
        run(['bash',launcher,'run','--image',previous['image_id'],'--name',name,'--devices','0,1',
             '--data-dir',data,'--urma-lib-dir','/usr/lib64','--urma-devices'],timeout=90)
        _, text = run(['docker','container','inspect',name],capture=True)
        container = json.loads(text)[0]
        assert container['Image'] == previous['image_id'] and container['State']['Running']
        assert not container['HostConfig']['Privileged'] and not container['HostConfig'].get('CapAdd')
        assert not any(item['PathOnHost'].startswith('/dev/infiniband/') for item in container['HostConfig']['Devices'])
        result['image_id'] = container['Image']
        execute = ['bash',launcher,'exec','--name',name,'--','timeout','--signal=TERM','--kill-after=30s']
        run(execute+['60','python','-c',"from pathlib import Path; assert Path('REVISION').read_text().strip()=="+repr(RUNTIME)],timeout=90)
        source = '/opt/arcvexa/third_party/TileXR'
        build = '/opt/arcvexa/run/tilexr-memory-build'
        prefix = source + '/install'
        demo_build = '/opt/arcvexa/run/tilexr-memory-demo-build'
        stage = 'configure_tilexr_memory'
        run(execute+['180','cmake','-S',source,'-B',build,'-DCMAKE_INSTALL_PREFIX='+prefix,'-DCMAKE_INSTALL_LIBDIR=lib',
            '-DTILEXR_BUILD_EP=ON','-DTILEXR_EP_ENABLE_PROFILING=OFF','-DTILEXR_BUILD_UNITEST=OFF',
            '-DTILEXR_BUILD_RDMA=OFF','-DTILEXR_BUILD_TESTS=OFF','-DBUILD_TESTING=OFF',
            '-DTILEXR_DIAGNOSTICS_SOC_TYPE=Ascend950'],timeout=210)
        stage = 'build_tilexr_memory'
        run(execute+['1500','cmake','--build',build,'--parallel','4'],timeout=1540)
        run(execute+['120','cmake','--install',build],timeout=150)
        stage = 'configure_memory_demo'
        run(execute+['120','cmake','-S',source+'/tests/ep','-B',demo_build,'-DBUILD_TILEXR_EP_DEMO=ON',
            '-DTILEXR_INSTALL_PREFIX='+prefix,'-DTILEXR_INSTALL_LIBDIR=lib','-DARCH=aarch64',
            '-DCMAKE_INSTALL_PREFIX='+source+'/tests/ep/install'],timeout=150)
        stage = 'build_memory_demo'
        run(execute+['600','cmake','--build',demo_build,'--parallel','4'],timeout=640)
        run(execute+['120','cmake','--install',demo_build],timeout=150)
        result['native_build_passed'] = True
        stage = 'verify_runtime_library_provenance'
        binary = source + '/tests/ep/install/bin/tilexr_ep_dispatch_demo'
        _, dynamic = run(execute+['30','readelf','-d',binary],capture=True)
        assert '(RPATH)' not in dynamic and '(RUNPATH)' not in dynamic
        loader = 'LD_LIBRARY_PATH="'+prefix+'/lib:'+prefix+'/lib64:$LD_LIBRARY_PATH" ldd "'+binary+'"'
        _, linked = run(execute+['30','bash','-c',loader],capture=True)
        assert 'not found' not in linked
        hal = next(line.strip() for line in linked.splitlines() if 'libascend_hal.so' in line)
        assert '/usr/local/Ascend/driver/' in hal and '/devlib/' not in hal
        result['hal_library'] = hal
        stage = 'occupancy_before_memory_test'
        idle, observed = occupancy()
        result['pre_test_occupancy'] = observed
        assert idle, 'selected_devices_not_idle'
        for port in (29861,29862):
            with socket.socket() as probe: probe.bind(('127.0.0.1',port))
        stage = 'tilexr_memory_ep2_correctness'
        result['npu_tests_run'] = True
        run(execute+['360','python','arcvexa','run','tilexr','dispatch-combine','--mode','upstream-debug',
            '--timeout','300','--output','/opt/arcvexa/run/memory-smoke','--','--impl','memory',
            '--nproc-per-node','2','--first-npu','0','--master-port','29861','--loop','1',
            '--bs','4','--hidden','256','--topk','2','--experts','2'],timeout=400)
        ranks=[]
        for rank in (0,1):
            paths=list((data/'arcvexa').rglob('rank-'+str(rank)+'.log'))
            assert len(paths)==1, 'memory_rank_log_missing'
            text=paths[0].read_text(errors='replace')
            dispatch='rank '+str(rank)+' dispatch validation PASS' in text
            combine='rank '+str(rank)+' combine validation PASS' in text
            ranks.append(dict(rank=rank,dispatch_validation=dispatch,combine_validation=combine))
            assert dispatch and combine, 'memory_validation_incomplete'
        result.update(status='passed',rank_results=ranks,memory_correctness_passed=True)
    except Exception as error:
        result.update(status='failed',failed_stage=stage,error_type=type(error).__name__,
                      exit_code=getattr(error,'returncode',None),partial_work_preserved=True)
    finally:
        if owned:
            try:
                run(['docker','stop','--time','30',name],timeout=60)
                result['owned_container_stopped']=True
            except Exception as error:
                result.update(status='failed',owned_container_stopped=False,cleanup_error_type=type(error).__name__)
        if log:
            try:
                idle,observed=occupancy()
                result['post_test_occupancy']=observed
                if not idle: result.update(status='failed',occupancy_after_failed=True)
            except Exception as error:
                result.update(status='failed',occupancy_error_type=type(error).__name__)
        if claimed:
            temp=receipt.with_suffix('.tmp')
            temp.write_text(json.dumps(result,indent=2),encoding='utf-8')
            os.replace(temp,receipt)
        if log:
            log.close()
            (ROOT/'run/scripts/green-docker-tilexr-memory_final.log').write_bytes(log_path.read_bytes())
        print(json.dumps(result,ensure_ascii=True))
    return 0 if result['status']=='passed' else 1


if __name__ == '__main__':
    raise SystemExit(main())

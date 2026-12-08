"""在用户指定容器的独立目录验证 Host/AIV 工具链，不启动设备任务。"""
import json
import subprocess


QUERY = r'''
import ctypes, glob, json, os, pathlib, shutil, subprocess, tempfile

root = pathlib.Path(tempfile.mkdtemp(prefix='tilexr-env-86d5-', dir='/workspace'))
sdk = pathlib.Path('/usr/local/Ascend/cann-9.3.0')
report = {'container': 'deepep_test_zzy', 'workdir': str(root), 'selected_cann': str(sdk), 'npu_initialized': False, 'checks': {}}
assert (sdk / 'set_env.sh').is_file()
setup = root / 'env.sh'
setup.write_text('#!/usr/bin/env bash\nsource /usr/local/Ascend/cann-9.3.0/set_env.sh\nexport ASCEND_HOME_PATH=/usr/local/Ascend/cann-9.3.0\nexport ASCEND_OPP_PATH="$ASCEND_HOME_PATH/opp"\nexport ASCEND_DRIVER_PATH=/usr/local/Ascend/driver\nexport LD_LIBRARY_PATH="$ASCEND_DRIVER_PATH/lib64/driver:$ASCEND_DRIVER_PATH/lib64/common:$ASCEND_HOME_PATH/lib64:$ASCEND_HOME_PATH/aarch64-linux/lib64:${LD_LIBRARY_PATH:-}"\n')
setup.chmod(0o700)

def shell_step(name, script, timeout=35):
    try:
        p = subprocess.run(['bash', '-c', 'source "$1" > /dev/null 2>&1\n' + script, 'env-check', str(setup)], cwd=root, capture_output=True, text=True, timeout=timeout)
        (root / (name + '.stdout.log')).write_text(p.stdout)
        (root / (name + '.stderr.log')).write_text(p.stderr)
        report['checks'][name] = {'exit': p.returncode, 'pass': p.returncode == 0}
        return p
    except subprocess.TimeoutExpired:
        report['checks'][name] = {'pass': False, 'error': 'TIMEOUT'}
        return None

configured = shell_step('configured_environment', "python3 - <<'PY'\nimport json, os, pathlib, shutil\nnames=('bisheng','ccec','cmake','g++','python3')\nout={'ascend_home':os.environ.get('ASCEND_HOME_PATH'),'opp':os.environ.get('ASCEND_OPP_PATH'),'tools':{name:shutil.which(name) for name in names}}\nassert pathlib.Path(out['ascend_home']).resolve()==pathlib.Path('/usr/local/Ascend/cann-9.3.0').resolve()\nassert pathlib.Path(out['tools']['bisheng']).resolve().is_relative_to(pathlib.Path(out['ascend_home']).resolve())\nprint(json.dumps(out))\nPY")
if configured and configured.returncode == 0:
    report['configured_environment'] = json.loads(configured.stdout)
    (root / 'host.cpp').write_text('#include <acl/acl.h>\n#include <cstdint>\nint main(){ auto volatile function = &aclrtSetDevice; return function == nullptr; }\n')
    host = shell_step('host_compile_link', 'g++ -std=c++17 host.cpp -I"$ASCEND_HOME_PATH/include" -L"$ASCEND_HOME_PATH/lib64" -Wl,-rpath,"$ASCEND_HOME_PATH/lib64" -lascendcl -o host_probe')
    if host and host.returncode == 0:
        shell_step('host_loader', './host_probe')
    (root / 'device.cpp').write_text('#include "kernel_operator.h"\n#include "simt_api/device_functions.h"\nextern "C" __global__ __aicore__ void EnvProbe(__gm__ uint32_t *output) { output[0] = 1; }\n')
    device = shell_step('aiv_compile', 'bisheng -xcce -O2 --cce-aicore-only --cce-auto-sync --cce-aicore-arch=dav-c310-vec -std=gnu++17 -I"$ASCEND_HOME_PATH/compiler/tikcpp" -I"$ASCEND_HOME_PATH/compiler/tikcpp/tikcfw" -I"$ASCEND_HOME_PATH/compiler/tikcpp/tikcfw/interface" -I"$ASCEND_HOME_PATH/compiler/tikcpp/tikcfw/impl" -I"$ASCEND_HOME_PATH/aarch64-linux/ascendc/include" -I"$ASCEND_HOME_PATH/aarch64-linux/asc/include" -I"$ASCEND_HOME_PATH/aarch64-linux/include" -c device.cpp -o device_rel.o', timeout=55)
    if device and device.returncode == 0:
        shell_step('aiv_link', '"$ASCEND_HOME_PATH/tools/bisheng_compiler/bin/ld.lld" -m aicorelinux -Ttext=0 device_rel.o --static --allow-multiple-definition -o device_probe.o')
    loaded = shell_step('comm_library_loader', "python3 - <<'PY'\nimport ctypes, json\nresult={}\nfor name in ('libascendcl.so','libruntime.so','liburma.so','liburma_common.so','libhrn5.so'):\n try:\n  ctypes.CDLL(name)\n  result[name]={'loaded':True}\n except OSError:\n  result[name]={'loaded':False}\nprint(json.dumps(result))\nraise SystemExit(0 if all(item['loaded'] for item in result.values()) else 1)\nPY")
    if loaded and loaded.stdout.strip():
        report['library_loader'] = json.loads(loaded.stdout)
    report['urma_header_candidates'] = sorted(set(glob.glob('/usr/include/urma*.h') + glob.glob('/usr/include/urma/*.h') + glob.glob('/usr/local/Ascend/cann-9.3.0/include/ub/urma/*.h')))[:12]
    report['tilexr_library_candidates'] = sorted(set(glob.glob('/usr/local/lib*/libtile*') + glob.glob('/usr/lib64/libtile*') + glob.glob('/workspace/*/install/lib*/libtile*') + glob.glob('/mnt/share/*/install/lib*/libtile*')))[:12]
    report['device_access'] = {name: {'exists': pathlib.Path(name).exists(), 'read_write': os.access(name, os.R_OK | os.W_OK)} for name in ['/dev/davinci'+str(i) for i in range(8)] + ['/dev/davinci_manager','/dev/uburma','/dev/devmm_svm','/dev/hisi_hdc']}
report['compile_environment_pass'] = all(report['checks'].get(name, {}).get('pass') for name in ('configured_environment','host_compile_link','host_loader','aiv_compile','aiv_link','comm_library_loader'))
report['test_artifacts_deployed'] = False
print(json.dumps(report))
'''


def main():
    report = {'probe': 'pod-container-compile-v1', 'npu_test_run': False}
    try:
        p = subprocess.run(['docker', 'exec', '-i', 'deepep_test_zzy', 'python3', '-'], input=QUERY,
                           capture_output=True, text=True, timeout=175)
        report['container_probe_exit'] = p.returncode
        if p.returncode == 0:
            report['result'] = json.loads(p.stdout)
        else:
            report['failure_category'] = 'CONTAINER_COMPILE_PROBE_FAILED'
    except (OSError, ValueError, subprocess.TimeoutExpired) as exc:
        report['failure_category'] = type(exc).__name__
    print(json.dumps(report))


if __name__ == '__main__':
    main()

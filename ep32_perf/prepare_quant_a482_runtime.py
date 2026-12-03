"""Deploy the unchanged occupancy checker and prepare host81's synthetic input."""
import json
import pathlib
import runpy
import subprocess


def main():
    here = pathlib.Path(__file__).resolve().parent
    checker = (here / 'resources/check_npu_status.py').read_text()
    code = 'CHECKER_TEXT=' + repr(checker) + '\n' + (here / 'quant_a482_runtime_inputs_remote.py').read_text()
    shared = pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829')
    helper = runpy.run_path(str(shared / 'productfa10-performance-driver.py'))
    pre = list(helper['PRE']) + ['-o', 'UserKnownHostsFile=' + str(pathlib.Path('newpair-known-hosts').resolve()),
                               '-o', 'StrictHostKeyChecking=accept-new', '-o', 'ConnectTimeout=10']
    p = subprocess.run(pre + ['root@90.90.93.81', '/usr/bin/python3 -'], input=code,
                       capture_output=True, text=True, timeout=160)
    pathlib.Path('quant-a482-runtime-inputs.transport.log').write_text(p.stdout + p.stderr)
    assert p.returncode == 0, 'Runtime input preparation failed; inspect saved transport log'
    result = json.loads(p.stdout.splitlines()[-1])
    pathlib.Path('quant-a482-runtime-inputs.json').write_text(json.dumps(result, indent=2))
    print(json.dumps(result))


if __name__ == '__main__':
    main()

"""Forward one guarded cross-group quant/MTE validation to green host81."""
import json
import pathlib
import runpy
import subprocess


def main():
    here = pathlib.Path(__file__).resolve().parent
    code = (here / 'quant_bdb_cross_group_remote.py').read_text()
    shared = pathlib.Path('D:/code-project/harness/plugins/cross-zone-development/.state/b62d45ee-064f-4028-a400-c89df48a7829')
    helper = runpy.run_path(str(shared / 'productfa10-performance-driver.py'))
    pre = list(helper['PRE']) + ['-o', 'UserKnownHostsFile=' + str(pathlib.Path('newpair-known-hosts').resolve()),
                               '-o', 'StrictHostKeyChecking=accept-new', '-o', 'ConnectTimeout=10', '-o', 'ServerAliveInterval=10']
    command = "/bin/bash --noprofile --norc -c 'source /usr/local/Ascend/cann-9.3.0/set_env.sh >/dev/null 2>&1 && exec /usr/bin/python3 -'"
    p = subprocess.run(pre + ['root@90.90.93.81', command], input=code, capture_output=True, text=True, timeout=600)
    pathlib.Path('quant-bdb-cross-group81.transport.log').write_text(p.stdout + p.stderr)
    assert p.returncode == 0, 'Remote validation interrupted; inspect its receipt before repeating'
    result = json.loads(p.stdout.splitlines()[-1])
    pathlib.Path('quant-bdb-cross-group81-result.json').write_text(json.dumps(result, indent=2))
    print(json.dumps(result))


if __name__ == '__main__':
    main()

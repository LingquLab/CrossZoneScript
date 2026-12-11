"""Read existing occupancy and prerequisite evidence on host188; launch no NPU work."""
import argparse
import json
import os
from pathlib import Path
import shutil
import subprocess
import occupancy


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file', type=Path, required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    assert args['host'] == 'root@90.90.93.188'
    extra = '''
from pathlib import Path
record=Path('/root/ubx-hccl-qualification/839f2fe249db2e7dab67/record.json')
q=json.loads(record.read_text())
identity=q.get('identity',{})
row['qualification']={'keys':list(q),'identity':{k:identity.get(k) for k in ('host','physical_devices','mode','cann')},'outcome':{k:q.get(k) for k in ('passed','exit','timed_out','success_rows')}}
deps=Path('/root/ubx-replicate4-rdma-two-groups-bs32-bc995a1-ab-188-79')
marker=deps/'clock-source/.ubx-clock-revision'
row['clock_source_revision']=marker.read_text().strip() if marker.exists() else None
row['clock_install_header']=(deps/'clock-install/include/tilexr_straggler.h').is_file()
print(json.dumps(row,separators=(',',':')))
'''
    source = occupancy.REMOTE.replace('print(json.dumps(row))', extra)
    compile(source, 'preflight188-remote', 'exec')
    win = Path(os.environ.get('WINDIR', 'C:/Windows'))/'System32/OpenSSH/ssh.exe'
    ssh = str(win) if win.exists() else shutil.which('ssh')
    result = subprocess.run([ssh, '-o', 'BatchMode=yes', '-o', 'ConnectTimeout=12',
                             '-o', 'StrictHostKeyChecking=yes', args['host'], 'python3', '-'],
                            input=source.encode(), capture_output=True, timeout=80)
    Path('ep16-preflight188.green.log').write_bytes(result.stdout+result.stderr)
    assert result.returncode == 0, 'read-only preflight failed; evidence retained locally'
    row = json.loads(result.stdout)
    # Export compact observations, preserving unknown query states.
    print(json.dumps({'samples': [row[k]['devices'] for k in ('first', 'second')],
                      'qualification': row['qualification'],
                      'clock_source_revision': row['clock_source_revision'],
                      'clock_install_header': row['clock_install_header']}, separators=(',', ':')))


if __name__ == '__main__':
    main()

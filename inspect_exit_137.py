"""Collect bounded container and NPU evidence after the Base worker exit."""
from concurrent.futures import ThreadPoolExecutor
from contextlib import redirect_stderr
from io import StringIO
import json
import logging
from pathlib import Path
import re
import shlex
import sys
import warnings

from run_host_ssh import load_paramiko, read_inventory, STAGE

OCCUPANCY = """
for dev in 0 1 2 3 4 5 6 7; do
    if ! state=$(LC_ALL=C timeout 6 npu-smi info -t proc-mem -i "$dev" 2>/dev/null); then
        echo unknown
    elif grep -qi 'Process id' <<< "$state"; then
        echo busy
    elif grep -Fq 'No process in device.' <<< "$state"; then
        echo idle
    else
        echo unknown
    fi
done
"""


def main(options):
    hosts, password = read_inventory(options['inventory'])
    if hosts != options['hosts']:
        raise ValueError('Pod host order changed')
    paramiko = load_paramiko()

    def inspect(item):
        rank, host = item
        result = {'rank': rank}
        try:
            with paramiko.SSHClient() as client:
                client.load_system_host_keys()
                client.set_missing_host_key_policy(paramiko.AutoAddPolicy())
                client.connect(host, username='root', password=password, look_for_keys=False,
                               allow_agent=False, timeout=8, banner_timeout=10, auth_timeout=15)

                def run(argv, limit=30):
                    stdin, out, err = client.exec_command(shlex.join(argv), timeout=limit)
                    stdin.close()
                    data = out.read(16384).decode(errors='replace').replace(password, '[redacted]')
                    err.read(4096)
                    return out.channel.recv_exit_status(), data.strip()

                rc, data = run(['bash', '-c', OCCUPANCY], 65)
                lines = data.splitlines()
                result['cards'] = {state: lines.count(state) for state in ('idle', 'busy', 'unknown')}
                if rc or sum(result['cards'].values()) != 8:
                    result['cards'] = {'idle': 0, 'busy': 0, 'unknown': 8}
                state_fmt = '{{.State.Status}} {{.State.OOMKilled}} {{.State.StartedAt}} {{.State.FinishedAt}} {{.RestartCount}}'
                rc, data = run(['docker', 'inspect', '--format', state_fmt, 'deepep_test'])
                result['container_state'] = data[:200] if rc == 0 else f'rc={rc}'
                if rank == 2:
                    cmd = ('docker events --since 45m --until "$(date +%s)" --filter container=deepep_test '
                           '--format "{{.Time}} {{.Action}} {{index .Actor.Attributes \"exitCode\"}} \n" '
                           '| grep -E " (oom|die|start|restart|stop|kill) " | tail -n 12')
                    rc, data = run(['bash', '-c', cmd])
                    result['container_events'] = [line[:180] for line in data.splitlines()[:12]]
                    cmd = 'dmesg -T 2>/dev/null | grep -Ei "out of memory|oom-kill|killed process" | tail -n 5'
                    rc, data = run(['bash', '-c', cmd])
                    result['kernel_oom_indicators'] = [line[:230] for line in data.splitlines()]
                if rank == 0:
                    path = f'{STAGE}/results/base-timer0-hostssh4/megamoe_ep64_timer0_12071501/node02.log'
                    rc, data = run(['tail', '-n', '12', path])
                    result['node02_tail'] = [line[:240] for line in data.splitlines() if line.strip()][:12]
        except Exception as exc:
            result['error_type'] = type(exc).__name__
        return result

    with ThreadPoolExecutor(max_workers=8) as pool:
        print(json.dumps({'nodes': list(pool.map(inspect, enumerate(hosts)))}))


if __name__ == '__main__':
    warnings.filterwarnings('ignore')
    logging.disable(logging.CRITICAL)
    try:
        with redirect_stderr(StringIO()):
            main(json.loads(Path(sys.argv[2]).read_text(encoding='utf-8')))
    except Exception as exc:
        print(json.dumps({'stage': 'base_exit_check', 'error_type': type(exc).__name__}))

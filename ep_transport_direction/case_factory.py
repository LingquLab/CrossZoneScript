"""Render the existing bounded, ownership-scoped controller for one P2P case."""
import base64
from pathlib import Path

REVISION = 'ca9264f1e74a9bc1042224062d81888811d81e5b'


def make_case(pair_name, transport, sender, receiver, ordinal, runtime=None):
    assert pair_name in ('original', 'pod1') and transport in ('mem', 'urma')
    assert (sender, receiver) in ((57,58),(58,57),(55,56),(56,55))
    name = '%s-%s-%dto%d-v1' % (pair_name, transport, sender, receiver)
    root = ('/tmp' if pair_name == 'pod1' else '/dev/shm') + '/ep-transport-4abdd6b8-v1'
    container = 'deepep_test_zzy' if pair_name == 'pod1' else 'deepep_test'
    python = '/usr/local/python3.12.16/bin/python3' if pair_name == 'pod1' else '/usr/local/python3.12.13/bin/python3'
    if runtime is not None:
        assert pair_name == 'pod1'
        assert runtime == {'container':'megamoepod-4abdd6b8-transport-v1',
                           'python':'/opt/megamoepod/python3'}
        container, python = runtime['container'], runtime['python']
    master_port, clock_base = 51040 + ordinal * 4, 51200 + ordinal * 4
    templates = Path(__file__).resolve().parents[1] / 'ep16_smoke'

    def adapt(source):
        changes = {
            '"/dev/shm/ep16-send-4abdd6b8-v1-node" + str(index)': repr(root),
            'ep16-4abdd6b8-measure-v1': 'ep16-4abdd6b8-' + name,
            'ep16-control-4abdd6b8-measure-v1': 'ep-transport-control-4abdd6b8-' + name,
            'ep16-controller-4abdd6b8-measure-v1': 'ep-transport-controller-4abdd6b8-' + name,
            'measure-v1': name,
            '45eeffdc144a182250ca12b277b474cebe62fed2': REVISION,
            'deepep_test': container,
            '/usr/local/python3.12.13/bin/python3': python,
            '49548': str(master_port), '49816': str(clock_base + 100),
        }
        for before, after in changes.items():
            source = source.replace(before, after)
        return source

    supervisor = adapt((templates / 'node_supervisor.py').read_text())
    start = supervisor.index('argv = [')
    end = supervisor.index('command = ', start)
    argv = [python, '-m', 'torch.distributed.run', '--nnodes=2', '--nproc-per-node=8',
            '--node-rank=NODE_INDEX', '--master-addr=7.248.102.'+str(sender),
            '--master-port='+str(master_port),
            'tests/ep_mem_mapping_probe/runner.py' if transport=='mem' else 'tests/ep32_urma_probe/runner.py',
            '--world','16','--peers',*map(str,range(8,16)),
            '--clock-endpoint','7.248.102.%d:%d' % (sender,clock_base), '--clock-domain','100']
    if transport=='mem':
        argv += ['--modes','hccl_exact']
    code = 'argv = ' + repr(argv) + '\n'
    code += "argv[argv.index('--node-rank=NODE_INDEX')] = '--node-rank=' + str(index)\n"
    code += "argv += ['--output',str(output),'--artifacts',str(root / %r)]\n" % ('mem' if transport=='mem' else 'urma16')
    supervisor = supervisor[:start] + code + supervisor[end:]
    helper = adapt((templates / 'host_helper.py').read_text()).replace('__SUPERVISOR64__',base64.b64encode(supervisor.encode()).decode())
    helper = helper.replace('[%d, %d]' % (master_port,clock_base+100),
                            repr([master_port,master_port+1,clock_base+100]))
    helper = helper.replace('result["supervisor_alive"] = (start_tick(launch["pid"]) == launch["start_tick"])',
        'current_tick = start_tick(launch["pid"])\n'
        '        result["supervisor_alive"] = current_tick is not None and '
        '(launch["start_tick"] is None or current_tick == launch["start_tick"])')
    # This read-only action checks the exact artifact revision before a device gate.
    at = helper.index('if action == "snapshot":')
    helper = helper[:at]+'''if action == "ready":
    code = "import json;from pathlib import Path;p=Path("+repr(root)+");assert (p/'revision.txt').read_text().strip()=="+repr(REVISION)+";assert json.loads((p/'runtime_preflight.json').read_text())['exit']==0;print(json.dumps(dict(ready=True)))"
    r = subprocess.run(["docker","exec",CONTAINER,PYTHON,"-c",code],capture_output=True,text=True,timeout=15)
    assert r.returncode == 0, "CPU preparation is missing or incompatible"
    result = json.loads(r.stdout)
elif action == "snapshot":''' .replace('CONTAINER',repr(container)).replace('PYTHON',repr(python)).replace('REVISION',repr(REVISION)) + helper[at+len('if action == "snapshot":'):]
    controller = adapt((templates / 'controller.py').read_text()).replace('__HELPER64__',base64.b64encode(helper.encode()).decode())
    controller = controller.replace('str(57 + index)', repr([sender,receiver])+'[index].__str__()')
    controller = controller.replace('time.sleep(60)', 'time.sleep(1)\n    assert all(s["ready"] for s in pair("ready"))')
    controller = controller.replace('all(s.get("exit") == 0 and len(s.get("summaries", [])) == 8',
        'all(s.get("exit") == 0 and len(s.get("summaries", [])) == 8 and '
        'all(len(rows) == 8 and [r["peer"] for r in rows] == list(range(8,16)) and '
        'all(r["status"] == "PASS" and r["samples"] == 5 and r["bytes_per_sender"] == 61440 for r in rows) '
        'for rows in s.get("summaries", []))')
    controller = controller.replace('(root / "export.json").write_text(json.dumps(result))',
        '(root / "status.json").write_text(json.dumps(result))\n(root / "export.json").write_text(json.dumps(result))')
    # The exact helper/runner checks common references and payload every round.
    for label, source in [('supervisor',supervisor),('helper',helper),('controller',controller)]:
        compile(source,name+':'+label,'exec')
    assert '[sender' not in controller and '__SUPERVISOR64__' not in helper
    assert root in supervisor and '--peers' in supervisor
    return dict(name=name,pair=pair_name,transport=transport,sender=sender,receiver=receiver,
                root=root,container=container,python=python,master_port=master_port,
                clock_port=clock_base+100,revision=REVISION,controller=controller)

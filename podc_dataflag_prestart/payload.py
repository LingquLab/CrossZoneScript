"""Reuse the passing prestart protocol with the original data-as-flag test body."""
import ast
from pathlib import Path
import sys

HERE = Path(__file__).parent
sys.path.append(str(HERE.parent / 'podc_m128_prestart'))
import build as shared_build

ROOT = '/home/hzy/test-runs/pr43-dataflag-685c8ac-prestart64-20261214/bs256'
COMMIT = '685c8ac49ad4eb8aad2fd7a995e5b18180578d95'
BRANCH = 'dataflag'
BS = 256
original_files = shared_build.files
replace = shared_build.replace_once


def files():
    bundle = original_files()
    previous = HERE.parent / 'podc_dataflag_compare'
    for name in ['worker.py', 'launch.py', 'controller.py', 'constants.py',
                 'verify_server.py', 'measurement_finished.py', 'failure_kind.py']:
        bundle[name] = (previous / name).read_text()
    bundle['worker.py'] = replace(bundle['worker.py'], "if __name__=='__main__':raise SystemExit(main())",
        "if __name__=='__main__':\n from gate import wait\n wait(torch.npu,ROOT,args.run_id)\n raise SystemExit(main())")
    launch = replace(bundle['launch.py'], "(output/('abort-node'+node+'.json')).is_file()", "(output/'abort-request.json').is_file()")
    launch = replace(launch, '  began=time.monotonic()\n', '  began=time.monotonic();released=False\n')
    bundle['launch.py'] = replace(launch, 'if time.monotonic()-began>=600:stop();code=124;break',
        "start=output/('node'+node+'-start.json')\n   if start.is_file() and not released:began=time.monotonic();released=True\n   if time.monotonic()-began>=(600 if released else 2600):stop();code=124;break")
    bundle['controller.py'] = replace(bundle['controller.py'], "abort=folder/('abort-node'+str(NODE_VALUE)+'.json')", "abort=folder/'abort-request.json'")
    lease = replace(bundle['lease.py'], "assert (branch, bs, mode) == ('m128', '256', 'baseline')",
        'assert (branch, bs, mode) == ' + repr((BRANCH, str(BS), 'baseline')))
    bundle['lease.py'] = replace(lease, "finished(data['rows'], node, 'm128', 256)",
        "finished(data['rows'], node, " + repr(BRANCH) + ', ' + str(BS) + ')')
    server = bundle['run_server.py']
    server = replace(server, "deployment['commit'] == '409f609c672d16b368ea97001daa91b7e8c94012'", "deployment['commit'] == " + repr(COMMIT))
    server = replace(server, "'-m128-bs256-prestarted'", repr('-' + BRANCH + '-bs' + str(BS) + '-prestarted'))
    server = replace(server, 'world=64, bs=256,', 'world=64, branch=' + repr(BRANCH) + ', bs=' + str(BS) + ',')
    server = replace(server, 'dispatch_urma=False,', 'dispatch_urma=True,')
    server = replace(server, "'m128', '256', 'baseline', run, str(node), '37913'", repr(BRANCH) + ', ' + repr(str(BS)) + ", 'baseline', run, str(node), '37914'")
    server = replace(server, "'m128', 256, 'baseline')", repr(BRANCH) + ', ' + str(BS) + ", 'baseline')")
    server = replace(server, "            state['rank_count'] = sum(len(node['rows']) for node in nodes)",
        "            from failure_kind import classify\n"
        "            for node, result in zip(nodes, exits):node['exit_code']=result['exit_code']\n"
        "            state['classification']=classify(nodes)\n"
        "            state['rank_count'] = sum(len(node['rows']) for node in nodes)")
    # Retain full case records, including the first-launch flags, before reporting failure.
    server = replace(server, '            records.write_text(json.dumps(nodes, indent=2))\n', '')
    server = replace(server, "            state['classification']=classify(nodes)",
        "            state['classification']=classify(nodes)\n            records.write_text(json.dumps(nodes, indent=2))")
    bundle['run_server.py'] = server
    for name, code in bundle.items():
        ast.parse(code, filename=name)
    return bundle

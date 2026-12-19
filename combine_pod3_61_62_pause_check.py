"""Read-only evidence after cancellation; never resumes a benchmark."""
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path
import json
import re
import sys
import combine_ep16_correctness as runner
from combine_pod3_61_62_config import HOSTS,SESSION,REVISION

CHECK=r'''from pathlib import Path
import json,os
root=Path('/home/cyj/DeepGEMM-Ascend-combine-30734fba0783')
native=str(root/'.build/pooled_combine/combine_distributed_host').encode()
prefix=b'combine-ep16-bs256-rerun-79d46ef6-'
processes=[]
for path in Path('/proc').glob('[0-9]*/cmdline'):
    try:
        parts=path.read_bytes().split(b'\0')
        tagged=any((run_name.encode() if run_name else prefix) in item for item in parts)
        candidate=bool(parts and parts[0]==native and any(port in parts for port in [b'29852',b'29853']))
        if not tagged and not candidate:
            continue
        pid=int(path.parent.name)
        fields=(path.parent/'stat').read_text().rsplit(')',1)[1].split()
        processes.append({'pid':pid,'ppid':int(fields[1]),'pgid':int(fields[2]),'sid':int(fields[3]),
                          'start_ticks':int(fields[19]),'run_tag_matches':tagged,
                          'native_port_candidate':candidate,'executable_name':Path(parts[0].decode(errors='replace')).name})
    except (OSError,ValueError,IndexError):
        pass
receipts=[]
if run_name:
    for phase in ['correctness','profile']:
        directory=Path('/home/cyj')/run_name/phase
        record={'phase':phase,'directory_exists':directory.is_dir()}
        receipt=directory/'receipt.json'
        if receipt.is_file():
            data=json.loads(receipt.read_text())
            record['receipt']={key:data[key] for key in ['launcher_pid','npu_launched','source_commit','host','node_rank'] if key in data}
        summary=directory/'node-summary.json'
        if summary.is_file():
            data=json.loads(summary.read_text())
            record['summary']={key:data[key] for key in ['status','launcher_exit_code','round_passes','own_ranks_remaining','cleanup_errors'] if key in data}
        receipts.append(record)
print('CZD_PAUSE_CHECK '+json.dumps({'host':host,'processes':processes,'receipts':receipts,'read_only':True},sort_keys=True))
'''

def main():
    path=Path('combine-pod3-61-62-run-state.json')
    state=json.loads(path.read_text(encoding='utf-8')) if path.is_file() else {}
    run_name=state.get('run_name','')
    if run_name and not re.fullmatch('combine-ep16-bs256-rerun-79d46ef6-[a-f0-9]{12}',run_name):
        raise RuntimeError('UNEXPECTED_RUN_IDENTITY')
    if state and (state.get('session')!=SESSION or state.get('source_commit')!=REVISION or state.get('hosts')!=list(HOSTS)):
        raise RuntimeError('UNEXPECTED_STATE_IDENTITY')
    def probe(host):
        return runner.remote_program(host,'host='+repr(host)+'\nrun_name='+repr(run_name)+'\n'+CHECK,
                                     'CZD_PAUSE_CHECK ',45)
    with ThreadPoolExecutor(max_workers=2) as pool:
        hosts=list(pool.map(probe,HOSTS))
    result={'phase':'pause_verification','state_file_found':path.is_file(),'run_name':run_name,
            'saved_state':{key:state[key] for key in ['status','phase','npu_launched','reason'] if key in state},
            'hosts':hosts,'read_only':True}
    Path('combine-pod3-61-62-pause-evidence.json').write_text(json.dumps(result,indent=2),encoding='utf-8')
    print(json.dumps(result,sort_keys=True))
    return 0

if __name__=='__main__':
    try:
        sys.exit(main())
    except Exception as error:
        print(json.dumps({'phase':'pause_verification','category':type(error).__name__}),file=sys.stderr)
        sys.exit(1)

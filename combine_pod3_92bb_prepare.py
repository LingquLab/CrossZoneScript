"""Select an authorized POD3 pair and rebuild both sides of the 256-byte Trace ABI."""
from concurrent.futures import ThreadPoolExecutor
from datetime import datetime, timezone
from pathlib import Path
import argparse
import contextlib
import io
import json
import sys
import combine_deploy_ep16 as deploy
import combine_ep16_correctness as runner
import combine_ep16_readiness as readiness
import combine_5961_environment as environment
import combine_5961_prepare as builder

REVISION = '92bb096ab0887f9480bdfb547a0ca9a91627f0ce'
POD3 = tuple('7.248.102.'+str(i) for i in range(57,65))
PRIORITY = ('7.248.102.59','7.248.102.61','7.248.102.62','7.248.102.63',
            '7.248.102.64','7.248.102.57','7.248.102.58','7.248.102.60')
DETAIL_NAMES = ('peer_init_ticks','stop_poll_ticks','local_stop_ticks','row_metadata_ticks',
                'slot_scan_ticks','task_load_store_ticks','stop_poll_count','local_stop_count',
                'row_batches','slot_scan_count','task_load_count','task_store_count',
                'cq_poll_count','cq_retired_count','last_rank_ready_tick','last_ready_rank')
REPORT = Path('combine-pod3-92bb096-prepared.json')


def probe(host):
    checker = Path(__file__).with_name('combine_npu_status.py').read_text(encoding='utf-8')
    extra = environment.EXTRA
    for old,new in [('29852','29862'),('29853','29863'),('29854','29864')]:
        extra = extra.replace(old,new)
    code = ('host='+repr(host)+'\nchecker='+repr(checker)+'\n'+
            readiness.PROBE.replace('29819','29862')+'\n'+extra)
    return runner.remote_program(host,code,'CZD_5961_ENVIRONMENT ',110)


def select_pair(reports):
    groups = {}
    for item in reports:
        if not item.get('environment_ready') or item.get('occupancy') not in ('idle','busy'):
            continue
        key = (item['sdk']['sha256'],item['cann']['path'])
        groups.setdefault(key,[]).append(item)
    order = {host:i for i,host in enumerate(PRIORITY)}
    groups = [sorted(items,key=lambda item:order[item['host']])
              for items in groups.values() if len(items)>=2]
    if not groups:
        return []
    for items in groups:
        by_host = {item['host']:item for item in items}
        if all(host in by_host and by_host[host].get('occupancy')=='idle' for host in PRIORITY[:2]):
            return [by_host[host] for host in PRIORITY[:2]]
    for items in groups:
        idle = [item for item in items if item.get('occupancy')=='idle']
        if len(idle)>=2:
            return idle[:2]
    for items in groups:
        by_host = {item['host']:item for item in items}
        if all(host in by_host for host in PRIORITY[:2]):
            return [by_host[host] for host in PRIORITY[:2]]
    return max(groups,key=lambda items:sum(item.get('occupancy')=='idle' for item in items))[:2]


def layout_checks(destination):
    return ('from pathlib import Path\nimport re\n'+
            'header=Path('+repr(destination+'/tests/megamoe_pooled/combine_trace.hpp')+').read_text()\n'+
            "assert re.search(r'sizeof\\(Record\\)\\s*==\\s*256',header), 'TRACE_ABI_MISMATCH'\n"+
            "section=header.split('detail_names[]',1)[1].split('};',1)[0]\n"+
            'assert tuple(re.findall(r\'"([a-z_]+)"\',section))=='+repr(DETAIL_NAMES)+", 'TRACE_DETAILS_MISMATCH'\n")


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--args-file',type=Path,required=True)
    args = json.loads(parser.parse_args().args_file.read_text(encoding='utf-8'))
    assert args['revision']==REVISION
    result = {'status':'BLOCKED','revision':REVISION,'npu_launched':False,
              'dependencies_installed':False,'archive_eol':'LF','trace_record_bytes':256,
              'trace_detail_names':list(DETAIL_NAMES)}
    with ThreadPoolExecutor(max_workers=4) as pool:
        reports = list(pool.map(probe,POD3))
    selected = select_pair(reports)
    result['selection_utc'] = datetime.now(timezone.utc).isoformat()
    result['environment_candidates'] = reports
    result['selection'] = [{key:item[key] for key in ('host','environment_ready','occupancy','error') if key in item}
                           for item in reports]
    result['environment'] = selected
    if not selected:
        result['reason'] = 'NO_TWO_MATCHING_READY_ENVIRONMENTS'
        REPORT.write_text(json.dumps(result,indent=2),encoding='utf-8')
        print(json.dumps({key:value for key,value in result.items() if key not in ('environment','environment_candidates')},sort_keys=True),file=sys.stderr)
        return 1
    hosts = tuple(item['host'] for item in selected)
    destination = '/home/cyj/DeepGEMM-Ascend-combine-'+REVISION[:12]+'-pod3-lf'
    result.update(hosts=list(hosts),destination=destination,
                  selection_was_idle=all(item['occupancy']=='idle' for item in selected))
    deploy.HOSTS,deploy.REVISION,deploy.DESTINATION = hosts,REVISION,destination
    with contextlib.redirect_stdout(io.StringIO()):
        if deploy.main():
            raise RuntimeError('SOURCE_DEPLOYMENT_FAILED')
    def build_host(host):
        output = {}
        for mode in ('trace','baseline'):
            prefix = layout_checks(destination)
            code = prefix+builder.build_program(host,REVISION,destination,mode=='trace')
            output[mode] = runner.remote_program(host,code,'CZD_6364_TRACE_BUILD ',500)
            if output[mode].get('status')!='PASS':
                break
        return output
    with ThreadPoolExecutor(max_workers=2) as pool:
        built = list(pool.map(build_host,hosts))
    result['builds'] = [item.get('trace',{}) for item in built]
    result['baseline_builds'] = [item.get('baseline',{}) for item in built]
    ok = all(item.get(mode,{}).get('status')=='PASS' for item in built for mode in ('trace','baseline'))
    if ok:
        ok = all(built[0][mode][name]['sha256']==built[1][mode][name]['sha256']
                 for mode in ('trace','baseline') for name in ('combine.o','combine_distributed_host'))
        ok = ok and len({item[mode]['tilexr_library_sha256'] for item in built for mode in ('trace','baseline')})==1
    result['status'] = 'PASS' if ok else 'FAIL'
    REPORT.write_text(json.dumps(result,indent=2),encoding='utf-8')
    compact = {key:value for key,value in result.items() if key not in ('environment','environment_candidates','builds','baseline_builds')}
    compact['environment'] = [{key:item[key] for key in ('host','arch','cann','device_models','occupancy','free_bytes') if key in item}
                             for item in selected]
    for mode,key in [('trace','builds'),('baseline','baseline_builds')]:
        compact[mode] = [{name:item[name] for name in ('host','status','exit_code','errors','build_dir',
                          'combine.o','combine_distributed_host','tilexr_library_sha256') if name in item}
                         for item in result[key]]
    print(json.dumps(compact,sort_keys=True),file=sys.stdout if ok else sys.stderr)
    return 0 if ok else 1


if __name__=='__main__':
    try:
        sys.exit(main())
    except Exception as error:
        print(json.dumps({'status':'BLOCKED','category':type(error).__name__,
                          'reason':str(error) if isinstance(error,deploy.StepFailure) else '',
                          'npu_launched':False}),file=sys.stderr)
        sys.exit(1)

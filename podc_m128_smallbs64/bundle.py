"""Create the offline-only deployment from the established preparation tools."""
import ast
from pathlib import Path

import config


def replace(source, before, after):
    assert source.count(before) == 1, before
    return source.replace(before, after, 1)


def files():
    here = Path(__file__).parent
    old = here.parent / 'podc_dataflag_compare'
    result = {name: (old / name).read_text() for name in [
        'cache_tools.py', 'native_key.py', 'extract_prepared.py', 'deploy_host.py',
        'prepare_bastion.py', 'verify_server.py', 'offline_cache.py']}
    result['constants.py'] = ('COMMITS=' + repr(config.COMMITS) + '\nROOT=' + repr(config.ROOT)
        + '\nCANN=' + repr(config.CANN) + '\nHOSTS=' + repr(config.HOSTS)
        + '\nRESOURCE_WAIT_SECONDS=1800\nBASELINE_ARTIFACTS=' + repr(config.BASELINE_ARTIFACTS)
        + '\nARTIFACTS={branch:ROOT+"/"+branch for branch in COMMITS}\n')
    result['build_server.py'] = (here / 'build_server.py').read_text()
    cache = replace(result['offline_cache.py'], 'for(bool dispatch:{true,false})', 'for(bool dispatch:DISPATCH_VALUES)')
    cache = replace(cache, "'GEOMETRY_K','BLOCK_K' if geometry else '0'", "'GEOMETRY_K','BLOCK_K' if geometry else '0').replace('DISPATCH_VALUES','{false}' if task.name=='m128' else '{true,false}'")
    cache = replace(cache, 'for urma,timer in [(bool(dispatch),False)]:',
        "for urma,timer in ([(True,False),(False,False)] if task.name=='m128' else [(True,False),(True,True)] if dispatch else [(False,False)]):")
    result['offline_cache.py'] = cache
    verifier = replace(result['verify_server.py'], "and len(ready['entries'])==8", "and len(ready['entries'])==(8 if branch=='m128' else 11)")
    old_required = "assert {(e['bs'],e['dispatch_urma'],e['combine_urma'],e['timer']) for e in ready['entries'] if 'bs' in e}=={(bs,d,d,False) for bs in [256,512,1024] for d in [False,True]}"
    required = "expected={(bs,False,True,False) for bs in [256,512,1024]} | {(bs,False,False,False) for bs in [256,512,1024]}\n  if branch=='faststart':expected={(bs,True,True,timer) for bs in [256,512,1024] for timer in [False,True]} | {(bs,False,False,False) for bs in [256,512,1024]}\n  assert {(e['bs'],e['dispatch_urma'],e['combine_urma'],e['timer']) for e in ready['entries'] if 'bs' in e}==expected"
    verifier = replace(verifier, old_required, required)
    verifier = replace(verifier, "expected=(128,512) if branch=='faststart' else (256,256)", 'expected=(128,512)')
    verifier = replace(verifier, "assert not entry['timer']", "assert branch=='faststart' or not entry['timer']")
    verifier = replace(verifier, 'cache_entries=8,', "cache_entries=len(ready['entries']),")
    result['verify_server.py'] = verifier
    prepare = result['prepare_bastion.py'].replace('dataflag-source.tar.gz', 'faststart-source.tar.gz')
    before = "scripts=['constants.py','controller.py','retry_bastion.py','lease.py','launch.py','worker.py','measurement_finished.py','pid_evidence.py','occupancy.py','ownership_guard.py','failure_kind.py','verify_server.py','cache_tools.py','extract_prepared.py','deploy_host.py']"
    prepare = replace(prepare, before, "scripts=['constants.py','verify_server.py','cache_tools.py','extract_prepared.py','deploy_host.py']")
    prepare = prepare.replace('dataflag64_two_branch_offline_verified', 'faststart_profile64_two_branch_offline_verified')
    result['prepare_bastion.py'] = prepare
    for name in list(result):
        result[name] = result[name].replace('256u,512u,1024u','32u,64u,128u').replace('256,512,1024','32,64,128').replace('256, 512, 1024','32, 64, 128').replace('RESOURCE_WAIT_SECONDS=1800','RESOURCE_WAIT_SECONDS=300')
    result['prepare_bastion.py'] = result['prepare_bastion.py'].replace(",'faststart-source.tar.gz'", '')
    for name, code in result.items():
        ast.parse(code, filename=name)
    return result

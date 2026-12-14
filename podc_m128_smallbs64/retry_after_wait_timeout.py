"""New explicit attempt after the verified, cleaned-up resource-wait timeout."""
import run_group
import retry_resources

PREVIOUS='20261214T141550988408Z-m128-bs32-baseline-prestarted'
OLD_PREVIOUS='20261214T131604698613Z-m128-bs32-baseline-prestarted'

before=retry_resources.SERVER
start=before.index(' def resource_only(c):')
end=before.index(" assert len(prior['cleanup'])==8",start)
checks=''' assert prior['error_type']=='TimeoutError'
 assert prior['error']=='Did not acquire all eight idle hosts within 300 seconds'
 assert not prior.get('test_started') and not prior.get('run_signal_at_utc')
 assert prior['cpu_ready_rank_count']==64 and prior['resource_poll_count']>0
'''
retry_resources.SERVER=(before[:start]+checks+before[end:]).replace(OLD_PREVIOUS,PREVIOUS).replace(
    'bs32-resource-retry-once.json','bs32-after-wait-timeout-user-retry-20261214-once.json').replace(
    "state['resource_conflict_history']=[prior]",
    "state.setdefault('resource_conflict_history',[]).append(prior)")


def source(bs):
    return retry_resources.retry_source(bs).replace(OLD_PREVIOUS,PREVIOUS)


if __name__=='__main__':
    run_group.source=source
    code=run_group.main(32)
    if code:raise SystemExit(code)
    run_group.source=retry_resources.original_source
    for bs in (64,128):
        code=run_group.main(bs)
        if code:raise SystemExit(code)

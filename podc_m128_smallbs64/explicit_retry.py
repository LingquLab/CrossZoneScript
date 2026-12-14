"""New user-authorized attempt after the second proven resource conflict."""
import run_group
import retry_resources

PREVIOUS='20261214T132001203920Z-m128-bs32-baseline-prestarted'
OLD_PREVIOUS='20261214T131604698613Z-m128-bs32-baseline-prestarted'

# Keep the guarded recovery path, with a new one-shot receipt and retained history.
retry_resources.SERVER=retry_resources.SERVER.replace(OLD_PREVIOUS,PREVIOUS).replace(
    'bs32-resource-retry-once.json','bs32-explicit-user-retry-20261214-once.json').replace(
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

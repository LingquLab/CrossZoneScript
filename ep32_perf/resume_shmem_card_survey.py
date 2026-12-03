"""Resume only unmeasured cards after guarded occupancy loss, polling at 120s."""
import contextlib
import json
import pathlib
import time
import uuid

import survey_shmem_pair_cards as survey


def main():
    options = survey.arguments()
    backend = options.get('backend', 'shmem')
    assert backend in ['shmem', 'tilexr']
    pending = options.get('devices', [3, 6, 7, 8, 9, 10, 11, 12, 13, 14, 15])
    assert len(pending) == len(set(pending)) and all(type(d) is int and 0 <= d < 16 for d in pending)
    run_id = uuid.uuid4().hex[:12]
    receipt = pathlib.Path(backend + '-card-survey-resume-' + run_id + '.json')
    state = {'status': 'RUNNING', 'backend': backend, 'rows': [], 'pending': pending, 'attempt_receipts': []}
    deadline = time.monotonic() + 6600
    for attempt in range(1, 56):
        if time.monotonic() + 500 >= deadline:
            state['status'] = 'WAIT_BUDGET_EXHAUSTED'
            break
        state['status'] = 'RUNNING'
        receipt.write_text(json.dumps(state, indent=2))
        with pathlib.Path('shmem-card-survey-resume-' + run_id + '-' + str(attempt) + '.log').open('x') as log:
            with contextlib.redirect_stdout(log):
                result = survey.main({'devices': pending[:1], 'backend': backend})
        state['attempt_receipts'].append(result['receipt'])
        for row in result['rows']:
            if row['status'] in ['PASS', 'FAIL']:
                state['rows'].append(row)
                pending = [d for d in pending if d != row['device']]
        state['pending'] = pending
        if not pending:
            state['status'] = 'COMPLETED'
            break
        if result['survey_status'] == 'COMPLETED':
            continue
        last = result['rows'][-1]
        reason = last.get('reason') or ''
        if last['status'] != 'INTERRUPTED_UNAVAILABLE' and not any(
                s in reason for s in ['Idle wait expired', 'foreign_device_process',
                                     'device_process_identity_unverifiable', 'prelaunch_resources_lost']):
            state['status'] = 'STOPPED_OTHER_PREREQUISITE'
            break
        if time.monotonic() + 120 >= deadline:
            state['status'] = 'WAIT_BUDGET_EXHAUSTED'
            break
        state['status'] = 'WAITING_IDLE'
        receipt.write_text(json.dumps(state, indent=2))
        time.sleep(120)
    else:
        state['status'] = 'WAIT_BUDGET_EXHAUSTED'
    receipt.write_text(json.dumps(state, indent=2))
    print(json.dumps({'survey_status': state['status'], 'receipt': str(receipt),
                      'rows': [{'device': r['device'], 'status': r['status']} for r in state['rows']],
                      'pending': pending, 'poll_seconds': 120, 'tilexr_library_used': backend == 'tilexr'}))


if __name__ == '__main__':
    main()

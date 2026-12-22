import contextlib
import datetime
import json

import peer_two_build
import peer_two_remaining


def main():
    stamp = datetime.datetime.now().strftime('%Y%m%dT%H%M%S')
    log = peer_two_build.STAGE / ('peer-two-matrix-' + stamp + '.log')
    # 完整调度记录保留绿区，跨区仅返回编译凭据、十二档统计及最终验证结论。
    with log.open('w', encoding='utf-8') as stream, contextlib.redirect_stdout(stream):
        try:
            peer_two_build.main()
        except SystemExit as error:
            if error.code not in (None, 0):
                raise
        peer_two_remaining.main()
    returned = []
    for line in log.read_text(encoding='utf-8').splitlines():
        try:
            value = json.loads(line)
        except ValueError:
            continue
        if 'system_send_GBps' in value:
            value = {key: value[key] for key in (
                'revision', 'path', 'tokens_per_peer', 'tokens_per_wqe', 'token_bytes',
                'warmup', 'measured', 'system_send_GBps', 'system_duration_us',
                'wqes_per_rank', 'wqe_token_histogram_per_rank',
                'jettys_created_per_rank', 'jettys_active_per_rank', 'forwarders_per_rank',
                'payload_verified', 'worker_exit_checked')}
            returned.append(value)
        elif any(key in value for key in ('source_fetched_in_green_then_uploaded',
                                          'build_passed', 'all_12_cases_passed')):
            returned.append(value)
    cases = [value for value in returned if 'system_send_GBps' in value]
    assert len(cases) == 12 and returned[-1].get('all_12_cases_passed')
    output = json.dumps({'records': returned}, ensure_ascii=True)
    assert len(output.encode('utf-8')) < 18000
    print(output)


if __name__ == '__main__':
    main()

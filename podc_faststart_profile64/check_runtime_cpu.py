"""Exercise the generated three-case group, strict profiles and failure stop."""
import contextlib
import io
import json
from pathlib import Path
import shlex
import sys
import tempfile
from unittest.mock import patch

import config
import runtime_bundle


def rows(branch, bs, mode):
    result = []
    for rank in range(64):
        row = dict(rank=rank, branch=branch, bs=bs, mode=mode, pass_=True, stage='complete', world=64,
            commit=config.COMMITS[branch], source_modified=False, source_patch=None, fused_launch_requested=True,
            megamoe_kernel_completed=True, output_verified_after_measurement=True, timer=mode=='profile',
            correctness=dict(rounds=3, finite_output='PASS', repeated_output='PASS', mte_reference='PASS', expert_counts='PASS'),
            durations_us=[100+rank+i for i in range(50)], clock_samples=[dict(reference_cycle=10000+i) for i in range(50)],
            verified_aligned_launches=106, max_measured_release_skew_us=.001, max_calibration_error_bound_us=2,
            alignment_rejections=[], rejected_alignment_count=0, total_fused_launches=106, calibration_retry_count=0)
        if mode == 'profile':
            row.update(profile=dict(timer_protocol=11, kernel_span_us=100, aic_partition_us={},
                families=[dict(family='KERNEL_TIMING', events=96, rank_union_us=100, first_us=0, last_us=100)]),
                trace_events=96, trace_zip_sha256='a'*64, trace_zip_bytes=1000,
                fixed_timer_rounds=[{} for _ in range(50)],
                native_fixed_rounds=[dict(fast=[[0, 1, 2, 3, 4, 1, 4, 128]]) for _ in range(50)],
                native_details=dict(origin='native', metadata_columns=[], metadata_by_core=[],
                    fast_by_core=[], combine_window=None, blind_spots=[]))
        result.append(row)
    return result


def scenario(server, fail, directory):
    asset = Path(directory)
    runtime = asset / 'runtime'
    runtime.mkdir()
    (asset / 'offline-state.json').write_text(json.dumps(dict(pass_=True, commits=config.COMMITS)))
    current = {}
    events = []
    class Client:
        returncode = None
        def poll(self):
            return self.returncode
        def wait(self, timeout):
            self.returncode = int(fail)
            return self.returncode
        def communicate(self, timeout):
            return 'RUN_EXIT ' + str(self.returncode), ''
    def spawn(argv, **unused):
        tokens = shlex.split(argv[-1])
        current.update(branch=tokens[3], bs=int(tokens[4]), mode=tokens[5])
        events.append(('spawn', current['branch'], current['mode']))
        return Client()
    count = 0
    def line(proc, timeout):
        nonlocal count
        index = count % 16
        count += 1
        return 'CPU_READY' if index < 8 else 'LEASE_READY'
    def collect(host, node, run):
        data = rows(current['branch'], current['bs'], current['mode'])
        if fail:
            for row in data:
                row.update(pass_=False, stage='correctness', megamoe_kernel_completed=False)
            data[0].update(error_type='RuntimeError', error_head='AICore exception 507015', error='trap')
        return dict(rows=data[node*8:(node+1)*8], abort_request=None, kernel_indicators=[])
    cleanup = [dict(host=host, active_task_processes=[]) for host in server.controller.HOSTS]
    with patch.object(server, 'ASSETS', asset), patch.object(server, 'ROOT', runtime), patch.object(server.controller, 'ROOT', runtime), patch.object(server.protocol, 'ROOT', runtime), patch.object(server.protocol, 'cleanup', return_value=cleanup), patch.object(server.subprocess, 'Popen', side_effect=spawn), patch.object(server.protocol, 'line', side_effect=line), patch.object(server.protocol, 'send', side_effect=lambda proc, msg: events.append((msg,))), patch.object(server.controller, 'occupancy', return_value=dict(safe_to_use=True, summary=dict(idle=64, busy=0, unknown=0))), patch.object(server.controller, 'collect', side_effect=collect), contextlib.redirect_stdout(io.StringIO()) as output:
        assert server.main(256) == int(fail)
        result = json.loads(output.getvalue())
        if not fail:
            with contextlib.redirect_stdout(io.StringIO()):
                assert server.main(256) == 0
    if fail:
        assert len([e for e in events if e[0]=='spawn']) == 8
        assert result['stage'] == 'stopped_case_failure' and not result['cases']
        assert result['active_case']['classification']['kind'] == 'kernel_execution_failure_suspected'
        assert (asset / 'fault-manifest.json').is_file()
    else:
        assert len([e for e in events if e[0]=='spawn']) == 24
        assert [(case['branch'], case['mode']) for case in result['cases']] == [('faststart','baseline'),('m128','baseline'),('faststart','profile')]
        assert result['comparisons'][0]['speedup'] == 1
        assert result['cases'][-1]['trace_rank_count'] == 64
        assert result['cases'][-1]['observed_fast_packets_final_round'] == 64
    assert len(result['active_case']['cleanup']) == 8


if __name__ == '__main__':
    files = runtime_bundle.files()
    with tempfile.TemporaryDirectory() as directory:
        root = Path(directory)
        for name, code in files.items():
            (root/name).write_text(code)
        sys.path.insert(0, str(root))
        import run_server
        with tempfile.TemporaryDirectory() as case:
            scenario(run_server, False, case)
        with tempfile.TemporaryDirectory() as case:
            scenario(run_server, True, case)
        empty = rows('faststart', 256, 'profile')
        for row in empty:
            row['native_fixed_rounds'][-1]['fast'][0][5] = 0
        try:
            run_server.controller.summarize(empty, 'faststart', 256, 'profile')
        except AssertionError as exc:
            assert 'no native fast packets' in str(exc)
        else:
            raise AssertionError('Unobserved fast-start path accepted')
    print('PASS: three-case group; completed cases not replayed; kernel failure stops; native fast packets required; cleanup checked')

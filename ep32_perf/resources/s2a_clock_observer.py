"""Host-only observation around existing ST clock windows and model admission.
Does not change fit, bounds, sample count, window gap, model or graph code.
"""
import copy
import json
from pathlib import Path
import time
import traceback


def install(st):
    ns = st['worker'].__globals__
    original_window, original_validate = ns['clock_window'], ns['validate_clock_models']
    context = dict(window_sequence=0, validation_sequence=0)

    def write(path, value):
        path.parent.mkdir(parents=True, exist_ok=True)
        with path.open('x', encoding='utf-8') as stream:
            json.dump(value, stream, indent=2)

    def clock_window(state, args, operation, window, keep_rows=False):
        rank = state['runtime'].rank
        directory = Path(args.run_directory).resolve() / 'clock-observation' / f'rank_{rank:03d}'
        context.update(directory=directory, rank=rank, operation=operation)
        sequence = context['window_sequence']; context['window_sequence'] += 1
        # The original function always copies rows to Host already; keep_rows only selects its return shape.
        try:
            anchor, rows = original_window(state, args, operation, window, keep_rows=True)
        except Exception as exc:
            write(directory / f'window_{sequence:03d}_error.json', dict(
                window=window, rank=rank, operation=operation, error_type=type(exc).__name__,
                error=str(exc), traceback=traceback.format_exc()))
            raise
        write(directory / f'window_{sequence:03d}.json', dict(
            rank=rank, operation=operation, window=window, generation=getattr(args, '_clock_alignment_generation', None),
            anchor=anchor, rows=rows, saved_wall=time.time(), diagnostic_host_io=True,
            protocol='original ST clock_window; unchanged anchor/rows; Host export after original stream synchronize'))
        return (anchor, rows) if keep_rows else anchor

    def validate_clock_models(models, world, phase='calibration', rank=None, replay_id=None):
        directory = context.get('directory')
        if directory is None:
            raise RuntimeError('Clock observer has no preceding window context')
        sequence = context['validation_sequence']; context['validation_sequence'] += 1
        base = directory / f'validation_{sequence:03d}'
        # Persist all original fields before original admission can reject.
        snapshot = copy.deepcopy(models)
        write(base.with_suffix('.models.json'), dict(
            rank=rank, world=world, phase=phase, replay_id=replay_id, models=snapshot,
            saved_wall=time.time(), thresholds_unchanged=True))
        try:
            result = original_validate(models, world, phase, rank, replay_id)
        except Exception as exc:
            chain=[]; current=exc
            while current is not None and len(chain)<8:
                chain.append(dict(type=type(current).__name__, message=str(current)))
                current=current.__cause__ or current.__context__
            write(base.with_suffix('.error.json'), dict(rank=rank, phase=phase, replay_id=replay_id,
                error_chain=chain, traceback=traceback.format_exc()))
            raise
        write(base.with_suffix('.pass.json'), dict(rank=rank, phase=phase, replay_id=replay_id, status='PASS'))
        return result

    ns['clock_window'], ns['validate_clock_models'] = clock_window, validate_clock_models
    st['clock_window'], st['validate_clock_models'] = clock_window, validate_clock_models
    return st

"""Equivalent indexed lookup for an analyzer's stable, sorted frequency history."""
from bisect import bisect_right

_CACHE = '_glm52_frequency_lookup_index'


def indexed_frequency(calculator, task_time, original):
    history = calculator.freq_data
    cached = getattr(calculator, _CACHE, None)
    if cached is None or cached[0] is not history or cached[1] != len(history):
        try:
            pairs = tuple((timestamp, frequency) for timestamp, frequency in history)
            times = tuple(pair[0] for pair in pairs)
            if any(not left <= right for left, right in zip(times, times[1:])):
                return original(calculator, task_time)
            cached = (history, len(history), times, tuple(pair[1] for pair in pairs))
            setattr(calculator, _CACHE, cached)
        except (AttributeError, TypeError, ValueError):
            return original(calculator, task_time)
    try:
        index = bisect_right(cached[2], task_time)
    except TypeError:
        return original(calculator, task_time)
    frequency = calculator._freq if index == 0 else cached[3][index - 1] * 1000000
    return frequency if frequency != 0 else calculator._freq

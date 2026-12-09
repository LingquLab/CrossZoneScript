"""Produce the strict-clock runner for P4-A screening (5 warmups, 20 samples)."""
import json
from pathlib import Path

def screening_source():
    here=Path(__file__).resolve().parent
    settings=json.loads((here/'p4a_screening_settings.json').read_text())
    source=(here/'remote_run_wave_p2p3_clockv2_ab_case.py').read_text()
    # Existing acceptance runners keep their 10/50 default. This explicit prefix
    # applies only to a newly created P4-A screening case.
    return 'BENCHMARK_SETTINGS='+repr(settings)+'\n'+source

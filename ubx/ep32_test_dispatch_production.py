"""Require stable idle devices before the once-only production qualification."""
import pathlib
import runpy

runpy.run_path(str(pathlib.Path(__file__).with_name('ep32_test_dispatch_ready.py')),
               init_globals={'CASE_ENTRY':'ep32_test_dispatch_production_cases.py'}, run_name='__main__')

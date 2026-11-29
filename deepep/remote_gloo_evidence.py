import os
import pathlib
import runpy

os.environ.update(DEEPEP_TEST_LOG_PREFIX="dispatch-gloo-test", DEEPEP_TEST_ATTEMPT="002")
runpy.run_path(str(pathlib.Path(__file__).with_name("remote_test_evidence.py")), run_name="__main__")

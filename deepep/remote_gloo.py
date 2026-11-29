"""Use the supported Gloo control path after verifying the saved TCPStore failure."""
import os
import pathlib
import runpy

from remote_prepare import BASE


prior = (BASE / "dispatch-test.stderr").read_text(errors="replace")
assert "_notify_low_latency" in prior and "Default process group has not been initialized" in prior, "saved traceback does not establish the expected count-group failure"
os.environ.update(DEEPEP_TEST_GROUP_BACKEND="gloo", DEEPEP_TEST_ATTEMPT="002")
runpy.run_path(str(pathlib.Path(__file__).with_name("remote_test.py")), run_name="__main__")

"""Use the HCCL ProcessGroup explicitly required by the unmodified NDR runtime."""
import os
import pathlib
import runpy

from remote_prepare import BASE

prior = (BASE / "dispatch-gloo-test.stderr").read_text(errors="replace")
assert "NDR requires an HCCL ProcessGroup for Host coordination" in prior
os.environ.update(DEEPEP_TEST_GROUP_BACKEND="hccl", DEEPEP_TEST_ATTEMPT="003")
runpy.run_path(str(pathlib.Path(__file__).with_name("remote_test.py")), run_name="__main__")

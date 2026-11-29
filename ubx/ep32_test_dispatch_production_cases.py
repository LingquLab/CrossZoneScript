"""Verify default capture-OFF production binaries for all three supported batch sizes."""
import json

import ep32_test_dispatch_api as suite
from ep32_run_bounded_phase import REVISION, receipt_path

prior = json.loads(receipt_path('production_build').read_text())
assert prior['revision'] == REVISION and prior['passed']
suite.BUILD_DIRECTORY = 'build-production'
suite.CAPTURE_VIEW = False
suite.LABEL_PREFIX = 'dispatch-deepep-rdma-production-bs'
suite.CASE_SUFFIX = '01'
suite.PORT_BASE = 26000
suite.main()

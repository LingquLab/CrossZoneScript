"""One BS32 failure reproduction with the published failure-only Host snapshots."""
import concurrent.futures
import json
import pathlib

import ep32_test_dispatch_api as dispatch


dispatch.MEASURED = 1
with concurrent.futures.ThreadPoolExecutor(max_workers=2) as pool:
    futures = [pool.submit(dispatch.run, index, 32, 'dispatch-deepep-rdma-bs32-02', 32300)
               for index in range(2)]
    results = [future.result() for future in futures]
assert all(result['passed'] for result in results)
summary = {'revision': dispatch.REVISION, 'passed': True, 'hosts': results}
pathlib.Path('ep32-one-dispatch-summary.json').write_text(json.dumps(summary))
print(json.dumps(summary))

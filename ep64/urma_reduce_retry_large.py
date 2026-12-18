"""Retry missing large batch sizes using the already verified worker builds."""
import json

import resume as r

prior = json.loads((r.root / "urma-reduce-24bc7df-full" / "state.json").read_text(encoding="utf-8"))
assert prior["candidate"] == r.candidate == "24bc7df6a89daed9d7f5ac25b3092ef164d0216c"
assert prior["stage"] == "failed:latency-urma-reduce"
assert r.tokens in ([512, 1024], [512])
assert r.cfg["container"] == "deepep_test"

paths = {}
for node, saved in prior["worker_paths"].items():
    src = saved["checkouts"]["urma-reduce"]
    result = saved["output"].rsplit("/", 1)[0] + "/" + r.cfg["run"]
    paths[node] = dict(tmpdir=saved["tmpdir"], output=result,
                       checkouts={f"urma-reduce-bs{bs}": src for bs in r.tokens},
                       caches={f"urma-reduce-bs{bs}": saved["caches"]["urma-reduce"] for bs in r.tokens})
r.cfg.update(worker_paths=paths, check_before_timing=False)
r.st["worker_paths"] = paths
r.st["failures"] = {}
r.client = r.connect()
try:
    for bs in r.tokens:
        label = f"urma-reduce-bs{bs}"
        try:
            r.sample("latency", None, [bs], label,
                     checkout=paths["0"]["checkouts"][label], kernel_sha256=r.cfg["kernel_sha256"])
        except RuntimeError:
            if not r.st["stage"].startswith("failed:"):
                raise
            r.st["failures"][label] = r.st["detail"]
            r.record("case-recorded", label)
    r.record("failed:comparison" if r.st["failures"] else "complete", list(r.st["failures"]))
    print(json.dumps({key:r.st[key] for key in ("candidate","stage","latency_us","failures")}))
finally:
    r.client.close()


import json
import time
from datetime import datetime, timezone


sample_ns = time.time_ns()
sample = datetime.fromtimestamp(sample_ns / 1_000_000_000, timezone.utc)
print(json.dumps({
    "epoch_ns": sample_ns,
    "utc": sample.isoformat(timespec="milliseconds"),
    "local": sample.astimezone().isoformat(timespec="milliseconds"),
}))

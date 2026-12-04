import json
from datetime import datetime, timezone


now = datetime.now().astimezone()
print(json.dumps({
    "local": now.isoformat(timespec="seconds"),
    "timezone": now.tzname(),
    "utc": now.astimezone(timezone.utc).isoformat(timespec="seconds"),
}, ensure_ascii=True))

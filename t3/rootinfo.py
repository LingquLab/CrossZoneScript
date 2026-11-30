"""Generate a device-local EID-only copy of the native UDMA RootInfo."""
import ipaddress
import json
from pathlib import Path
import re


def filter_ipv4(value):
    if isinstance(value, dict):
        return {key: filter_ipv4(item) for key, item in value.items()}
    if isinstance(value, list):
        return [filter_ipv4(item) for item in value if keep(item)]
    return value


def keep(item):
    if not isinstance(item, dict) or "addr" not in item or "ports" not in item:
        return True
    addr = item["addr"]
    if re.fullmatch(r"[0-9a-fA-F]{32}", addr):
        return True
    ipaddress.IPv4Address(addr)
    return False


source = Path("/etc/hccl_rootinfo.json")
Path("udma-rootinfo.json").write_text(json.dumps(filter_ipv4(json.loads(source.read_text()))))

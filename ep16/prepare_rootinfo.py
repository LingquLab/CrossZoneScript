"""Prepare a job-local UDMA view of the machine's mixed RootInfo."""

from collections import Counter
import ipaddress
import json
import os
from pathlib import Path
import re

SOURCE = Path(os.environ.get("TILEXR_UDMA_ROOTINFO_PATH") or "/etc/hccl_rootinfo.json")
OUTPUT = Path("udma-rootinfo.json")
TYPES = Counter()


def legacy_ipv4(item):
    if not isinstance(item, dict) or "backup_addr" not in item or item.get("addr_type") == "EID":
        return False
    try:
        return ipaddress.ip_address(item.get("addr")).version == 4
    except ValueError:
        return False


def adapt(node):
    if isinstance(node, list):
        result = []
        for item in node:
            if legacy_ipv4(item):
                TYPES["legacy_ipv4"] += 1
            else:
                result.append(adapt(item))
        return result
    if isinstance(node, dict):
        if "device_id" in node:
            TYPES["devices"] += 1
        if "addr" in node:
            valid = (
                isinstance(node["addr"], str)
                and re.fullmatch("[0-9a-fA-F]{32}", node["addr"])
                and isinstance(node.get("ports"), list)
                and all(isinstance(port, str) and port for port in node["ports"])
            )
            TYPES["eid" if valid else "other_address"] += 1
        return {name: adapt(value) for name, value in node.items()}
    return node


document = adapt(json.loads(SOURCE.read_text()))
print("rootinfo=" + json.dumps(TYPES, sort_keys=True))
if TYPES["other_address"] or TYPES["devices"] < 8 or TYPES["eid"] < 8:
    raise SystemExit("RootInfo contains unsupported entries or lacks the requested device EIDs")
with OUTPUT.open("x", encoding="utf-8") as stream:
    json.dump(document, stream)

"""Prepare a job-local UDMA view of the machine's mixed RootInfo."""

from collections import Counter
import ipaddress
import json
from pathlib import Path
import re
import sys

SOURCE = Path(sys.argv[1])
OUTPUT = Path("udma-rootinfo-clos.json")
TYPES = Counter()


def network_address_version(item):
    if not isinstance(item, dict) or str(item.get("addr_type", "")).upper() == "EID":
        return None
    address = item.get("addr")
    if not isinstance(address, str):
        return None
    try:
        return ipaddress.ip_address(address).version
    except ValueError:
        return None


def adapt(node):
    if isinstance(node, list):
        result = []
        for item in node:
            version = network_address_version(item)
            if version is not None:
                TYPES[f"ipv{version}"] += 1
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
            TYPES[f"eid_ports_{len(node['ports'])}" if valid else "other_address"] += 1
            if not valid:
                address = str(node["addr"])
                category = str(node.get("addr_type", "missing"))
                category = category if re.fullmatch("[a-zA-Z0-9_-]{1,20}", category) else "unknown"
                TYPES[f"unsupported_{category}_length_{len(address)}"] += 1
        return {name: adapt(value) for name, value in node.items()}
    return node


document = adapt(json.loads(SOURCE.read_text()))
print("rootinfo=" + json.dumps(TYPES, sort_keys=True))
if TYPES["other_address"] or TYPES["devices"] != 8 or any(TYPES[f"eid_ports_{size}"] != 8 for size in (2, 6)):
    raise SystemExit("RootInfo does not have the expected EIDs for the eight devices")
if OUTPUT.exists():
    if json.loads(OUTPUT.read_text()) != document:
        raise SystemExit("RootInfo changed after the job-local copy was prepared")
else:
    with OUTPUT.open("x", encoding="utf-8") as stream:
        json.dump(document, stream)

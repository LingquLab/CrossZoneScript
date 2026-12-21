"""Select exactly one sha256sum record for each expected absolute artifact path."""
import re

def artifact_sha256(stdout,path):
    assert path.startswith('/') and '\n' not in path and '\r' not in path
    records=[match.group(1) for line in stdout.splitlines() if (match:=re.fullmatch(r'([0-9a-f]{64}) [ *]'+re.escape(path),line))]
    assert len(records)==1,'missing or duplicate artifact digest record'
    return records[0]

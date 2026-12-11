"""Read-only fingerprint of the existing SDK and shared library used by the prior PR5 run."""
import hashlib
from pathlib import Path

ROOT=Path('/tmp/codex-pr5-ep32-948612e9')
SDK_INCLUDE=ROOT/'TileXR/include'
SDK_INSTALL=ROOT/'tilexr-install-loader-compat'


def fingerprint():
    digest=hashlib.sha256()
    files=sorted(p for p in SDK_INCLUDE.rglob('*') if p.is_file())
    assert files,'TileXR SDK headers missing'
    for p in files:
        digest.update(str(p.relative_to(SDK_INCLUDE)).encode()+b'\0')
        digest.update(hashlib.sha256(p.read_bytes()).digest())
    library=SDK_INSTALL/'lib64/libtile-comm.so'
    return dict(include_sha256=digest.hexdigest(),header_file_count=len(files),
                library_sha256=hashlib.sha256(library.read_bytes()).hexdigest(),
                include=str(SDK_INCLUDE),library=str(library))

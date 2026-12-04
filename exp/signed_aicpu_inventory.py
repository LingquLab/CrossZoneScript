"""在内存中读取带前缀的 AICPU tar.gz；不解包到磁盘，不加载包内代码。"""
import hashlib
import io
from pathlib import PurePosixPath
import tarfile
import time


def inspect_signed_aicpu(data, max_total_bytes=536870912, max_library_bytes=134217728):
    offset = data[:65536].find(b'\x1f\x8b\x08')
    assert offset in (0, 8448), 'unrecognized_aicpu_gzip_offset'
    report = dict(gzip_offset=offset, libraries=[], members_scanned=0, declared_bytes_scanned=0,
                  inspection_complete=True, limit_reached=False)
    deadline = time.monotonic() + 20
    with tarfile.open(fileobj=io.BytesIO(data[offset:]), mode='r|gz') as archive:
        for member in archive:
            report['members_scanned'] += 1
            report['declared_bytes_scanned'] += member.size
            if (report['members_scanned'] > 4096 or report['declared_bytes_scanned'] > max_total_bytes
                    or time.monotonic() > deadline):
                report.update(inspection_complete=False, limit_reached=True)
                break
            if PurePosixPath(member.name).name != 'libccl_kernel.so':
                continue
            row = dict(member=member.name[:240], bytes=member.size, regular_file=member.isfile())
            report['libraries'].append(row)
            if not member.isfile() or member.size > max_library_bytes:
                report.update(inspection_complete=False, limit_reached=True)
                break
            payload = archive.extractfile(member).read(max_library_bytes + 1)
            assert len(payload) == member.size, 'incomplete_aicpu_library_member'
            row.update(sha256=hashlib.sha256(payload).hexdigest(), has_hccl_udi_text=b'hcclUdi' in payload)
            assert len(report['libraries']) <= 16, 'too_many_ccl_library_members'
    return report

"""核对远端重叠区间后续传大包；拒绝忽略 Range 或内容变化的响应。"""
import re
import shutil
import time
from urllib.request import Request


def content_range(response):
    assert response.status == 206, 'server_did_not_honor_resume_range'
    match = re.fullmatch(r'bytes (\d+)-(\d+)/(\d+)', response.headers.get('Content-Range', ''))
    assert match, 'invalid_resume_content_range'
    return tuple(map(int, match.groups()))


def resume_package(path, url, opener, progress, *, max_bytes, timeout_seconds=2400):
    assert path.is_file() and not path.is_symlink(), 'resume_partial_not_regular_file'
    initial = path.stat().st_size
    assert 0 < initial <= max_bytes, 'invalid_resume_partial_size'
    overlap = min(initial, 65536)
    start = initial - overlap
    with path.open('rb') as stream:
        stream.seek(start)
        local_tail = stream.read(overlap)
    headers = {'User-Agent': 'wget/1.21', 'Range': 'bytes=' + str(start) + '-' + str(initial - 1)}
    with opener.open(Request(url, headers=headers), timeout=30) as response:
        lo, hi, total = content_range(response)
        assert (lo, hi) == (start, initial - 1) and initial <= total <= max_bytes, 'resume_overlap_range_mismatch'
        assert response.read(overlap + 1) == local_tail, 'resume_overlap_content_changed'
        etag = response.headers.get('ETag', '')
    assert shutil.disk_usage(path.parent).free >= total - initial + 10 * 1024 ** 3, 'insufficient_resume_space'
    deadline = time.monotonic() + timeout_seconds
    requests, transferred = 0, 0
    with progress.open('x') as log, path.open('ab') as output:
        offset = initial
        while offset < total:
            assert time.monotonic() < deadline, 'package_download_deadline_reached'
            end = min(total - 1, offset + 268435456 - 1)
            headers = {'User-Agent': 'wget/1.21', 'Range': 'bytes=' + str(offset) + '-' + str(end)}
            if etag and not etag.startswith('W/'):
                headers['If-Match'] = etag
            with opener.open(Request(url, headers=headers), timeout=30) as response:
                lo, hi, remote_total = content_range(response)
                assert lo == offset and hi == end and remote_total == total, 'resume_body_range_mismatch'
                if etag and response.headers.get('ETag'):
                    assert response.headers['ETag'] == etag, 'resume_etag_changed'
                assert path.stat().st_size == offset, 'partial_changed_during_resume'
                requests += 1
                while offset <= end:
                    assert time.monotonic() < deadline, 'package_download_deadline_reached'
                    chunk = response.read(min(8388608, end + 1 - offset))
                    assert chunk, 'resume_range_ended_early'
                    output.write(chunk)
                    offset += len(chunk)
                    transferred += len(chunk)
                output.flush()
                log.write(str(offset) + '/' + str(total) + '\n')
                log.flush()
    assert path.stat().st_size == total, 'resume_final_size_mismatch'
    return dict(initial_bytes=initial, total_bytes=total, transferred_bytes=transferred,
                range_requests=requests, overlap_verified=True)

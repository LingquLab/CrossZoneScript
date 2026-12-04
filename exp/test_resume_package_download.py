"""验证续传能复用原字节，并在远端不守协议或内容变化时保持原文件。"""
import io
from pathlib import Path
import tempfile
import unittest
from unittest.mock import patch
from resume_package_download import resume_package


class Response(io.BytesIO):
    def __init__(self, payload, lo, hi, total, status=206):
        super().__init__(payload)
        self.status = status
        self.headers = {'Content-Range': f'bytes {lo}-{hi}/{total}', 'ETag': 'fixed-package'}


class Opener:
    def __init__(self, payload, *, status=206, change_overlap=False):
        self.payload, self.status, self.change_overlap = payload, status, change_overlap
        self.calls = []

    def open(self, request, timeout):
        interval = request.get_header('Range').removeprefix('bytes=')
        lo, hi = map(int, interval.split('-'))
        self.calls.append((lo, hi))
        payload = self.payload[lo:hi+1]
        if self.change_overlap and len(self.calls) == 1:
            payload = bytes([payload[0] ^ 1]) + payload[1:]
        return Response(payload, lo, hi, len(self.payload), self.status)


class ResumeTest(unittest.TestCase):
    def setUp(self):
        self.folder = tempfile.TemporaryDirectory()
        self.addCleanup(self.folder.cleanup)
        self.path = Path(self.folder.name) / 'package.part'
        self.progress = Path(self.folder.name) / 'progress.log'
        self.payload = bytes(range(256)) * 400
        self.original = self.payload[:70000]
        self.path.write_bytes(self.original)

    @patch('resume_package_download.shutil.disk_usage')
    def test_resume_preserves_prefix_and_transfers_remainder(self, usage):
        usage.return_value.free = 100 * 1024 ** 3
        opener = Opener(self.payload)
        row = resume_package(self.path, 'https://example.test/package', opener, self.progress,
                             max_bytes=len(self.payload))
        self.assertEqual(self.path.read_bytes(), self.payload)
        self.assertEqual(row['transferred_bytes'], len(self.payload) - len(self.original))
        self.assertEqual(opener.calls[1][0], len(self.original))

    def test_rejects_ignored_range_without_modifying_partial(self):
        with self.assertRaisesRegex(AssertionError, 'honor_resume_range'):
            resume_package(self.path, 'https://example.test/package', Opener(self.payload, status=200),
                           self.progress, max_bytes=len(self.payload))
        self.assertEqual(self.path.read_bytes(), self.original)

    def test_rejects_changed_overlap_without_modifying_partial(self):
        with self.assertRaisesRegex(AssertionError, 'content_changed'):
            resume_package(self.path, 'https://example.test/package', Opener(self.payload, change_overlap=True),
                           self.progress, max_bytes=len(self.payload))
        self.assertEqual(self.path.read_bytes(), self.original)


if __name__ == '__main__':
    unittest.main()

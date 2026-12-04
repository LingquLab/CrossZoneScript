"""覆盖前缀及尾部签名、库读取大小限制和不执行磁盘解包。"""
import hashlib
import io
import tarfile
import unittest
from signed_aicpu_inventory import inspect_signed_aicpu


def package(name='lib64/libccl_kernel.so', payload=b'ELF hcclUdi example'):
    output = io.BytesIO()
    with tarfile.open(fileobj=output, mode='w:gz') as archive:
        member = tarfile.TarInfo(name)
        member.size = len(payload)
        archive.addfile(member, io.BytesIO(payload))
    return output.getvalue()


class SignedAicpuInventoryTest(unittest.TestCase):
    def test_signed_prefix_and_trailing_signature(self):
        report = inspect_signed_aicpu(b'x' * 8448 + package() + b'trailing-signature')
        self.assertTrue(report['inspection_complete'])
        self.assertEqual(report['gzip_offset'], 8448)
        self.assertEqual(report['libraries'][0]['sha256'], hashlib.sha256(b'ELF hcclUdi example').hexdigest())
        self.assertTrue(report['libraries'][0]['has_hccl_udi_text'])

    def test_plain_gzip_and_old_library_marker(self):
        report = inspect_signed_aicpu(package(payload=b'old library'))
        self.assertEqual(report['gzip_offset'], 0)
        self.assertFalse(report['libraries'][0]['has_hccl_udi_text'])

    def test_library_size_limit_reports_incomplete(self):
        report = inspect_signed_aicpu(package(), max_library_bytes=4)
        self.assertFalse(report['inspection_complete'])
        self.assertNotIn('sha256', report['libraries'][0])

    def test_unknown_prefix_is_rejected(self):
        with self.assertRaisesRegex(AssertionError, 'offset'):
            inspect_signed_aicpu(b'x' * 7 + package())

    def test_member_paths_are_only_read_in_memory(self):
        report = inspect_signed_aicpu(package(name='../../libccl_kernel.so'))
        self.assertEqual(len(report['libraries']), 1)


if __name__ == '__main__':
    unittest.main()

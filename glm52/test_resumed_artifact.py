# Copyright (c) 2026 TileXR Project.
# Exercise publication and preservation at the interrupted-upload boundary.
import hashlib
import io
from pathlib import Path
import tempfile
import unittest
from receive_resumed_artifact import receive

class ResumeUploadTests(unittest.TestCase):
    def setUp(self):
        self.temp=tempfile.TemporaryDirectory()
        self.root=Path(self.temp.name)
        self.data=bytes(range(251))*3
        self.entry={'Path':'weights.safetensors','Size':len(self.data),'Sha256':hashlib.sha256(self.data).hexdigest()}
        self.partial=self.root/'weights.safetensors.ranges5-f0e03742.partial'
        self.target=self.root/'weights.safetensors'
    def tearDown(self):self.temp.cleanup()
    def test_resume_publishes_only_the_complete_verified_file(self):
        prefix=self.data[:123]
        self.partial.write_bytes(prefix)
        result=receive(self.root,self.entry,io.BytesIO(self.data[123:]),offset=123,
                       prefix_sha256=hashlib.sha256(prefix).hexdigest(),old_partial=True)
        self.assertTrue(result['verified'])
        self.assertEqual(result['resumed_bytes'],123)
        self.assertEqual(self.target.read_bytes(),self.data)
        self.assertFalse(self.partial.exists())
    def test_changed_prefix_is_preserved_without_writing(self):
        prefix=self.data[:123]
        self.partial.write_bytes(prefix)
        with self.assertRaises(AssertionError):
            receive(self.root,self.entry,io.BytesIO(self.data[123:]),offset=123,
                    prefix_sha256='0'*64,old_partial=True)
        self.assertEqual(self.partial.read_bytes(),prefix)
        self.assertFalse(self.target.exists())
    def test_truncated_remainder_does_not_publish(self):
        prefix=self.data[:123]
        self.partial.write_bytes(prefix)
        with self.assertRaises(AssertionError):
            receive(self.root,self.entry,io.BytesIO(self.data[123:200]),offset=123,
                    prefix_sha256=hashlib.sha256(prefix).hexdigest(),old_partial=True)
        self.assertEqual(self.partial.read_bytes(),self.data[:200])
        self.assertFalse(self.target.exists())
    def test_existing_publication_is_never_replaced(self):
        self.target.write_bytes(b'preserve existing evidence')
        with self.assertRaises(AssertionError):receive(self.root,self.entry,io.BytesIO(self.data))
        self.assertEqual(self.target.read_bytes(),b'preserve existing evidence')
    def test_complete_unpublished_partial_needs_no_retransmission(self):
        self.partial.write_bytes(self.data)
        result=receive(self.root,self.entry,io.BytesIO(b''),offset=len(self.data),
                       prefix_sha256=self.entry['Sha256'],old_partial=True)
        self.assertTrue(result['verified'])
        self.assertEqual(result['resumed_bytes'],len(self.data))
        self.assertEqual(self.target.read_bytes(),self.data)

if __name__=='__main__':unittest.main()

# Copyright (c) 2026 TileXR Project.
import hashlib
import io
from pathlib import Path
import tempfile
import unittest
from part1_scope import owned_entries,shard_number
from receive_part1_artifact import receive

class PartOneTests(unittest.TestCase):
    def test_scope_excludes_every_shard_assigned_to_helpers(self):
        entries=[{'Path':f'quant_model_weights-{n:05d}-of-00099.safetensors'} for n in range(1,100)]
        entries += [{'Path':f'auxiliary-{n}.json'} for n in range(13)]
        selected=owned_entries(entries,range(44,63))
        self.assertEqual(len(selected),32)
        self.assertEqual([shard_number(entry['Path']) for entry in selected if shard_number(entry['Path']) is not None],list(range(44,63)))
        self.assertFalse(any(shard_number(entry['Path']) in range(63,100) for entry in selected))
    def test_both_previous_upload_namespaces_resume_with_full_hash_verification(self):
        data=bytes(range(251))*3
        entry={'Path':'quant_model_weights-00044-of-00099.safetensors','Size':len(data),
               'Sha256':hashlib.sha256(data).hexdigest()}
        for suffix in ('.ranges5-f0e03742.partial','.ranges6-f0e03742.partial'):
            with self.subTest(suffix=suffix),tempfile.TemporaryDirectory() as directory:
                root=Path(directory)
                (root/(entry['Path']+suffix)).write_bytes(data[:123])
                result=receive(root,entry,io.BytesIO(data[123:]),offset=123,
                               prefix_sha256=hashlib.sha256(data[:123]).hexdigest(),existing_suffix=suffix)
                self.assertTrue(result['verified'])
                self.assertEqual(result['resumed_bytes'],123)
                self.assertEqual((root/entry['Path']).read_bytes(),data)
    def test_prefix_mismatch_preserves_old_partial(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);data=b'abcdef'
            entry={'Path':'weights','Size':len(data),'Sha256':hashlib.sha256(data).hexdigest()}
            old=root/'weights.ranges6-f0e03742.partial';old.write_bytes(data[:2])
            with self.assertRaises(AssertionError):
                receive(root,entry,io.BytesIO(data[2:]),offset=2,prefix_sha256='0'*64,
                        existing_suffix='.ranges6-f0e03742.partial')
            self.assertEqual(old.read_bytes(),data[:2]);self.assertFalse((root/'weights').exists())
    def test_truncated_remainder_is_not_published(self):
        with tempfile.TemporaryDirectory() as directory:
            root=Path(directory);data=b'abcdef'
            entry={'Path':'weights','Size':len(data),'Sha256':hashlib.sha256(data).hexdigest()}
            with self.assertRaises(AssertionError):receive(root,entry,io.BytesIO(b'abc'))
            self.assertFalse((root/'weights').exists())

if __name__=='__main__':unittest.main()

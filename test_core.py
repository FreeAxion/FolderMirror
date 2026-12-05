import tempfile
import unittest
from pathlib import Path
from unittest.mock import patch
from core import scan, copy_item, validate_roots


class FileTests(unittest.TestCase):
    def test_large_files_skip_hash_on_either_side(self):
        for left_size, right_size in [(101, 1), (1, 101), (101, 102)]:
            (self.a / 'video.mp4').write_bytes(b'a' * left_size)
            (self.b / 'video.mp4').write_bytes(b'b' * right_size)
            with patch('core.LARGE_FILE_THRESHOLD', 100), patch('core.digest', side_effect=AssertionError('Must not read large file')):
                self.assertEqual(scan(self.a, self.b)[0][2], 'name_only')

    def test_exact_threshold_still_compares_content(self):
        (self.a / 'video.mp4').write_bytes(b'a' * 100)
        (self.b / 'video.mp4').write_bytes(b'b' * 100)
        with patch('core.LARGE_FILE_THRESHOLD', 100):
            self.assertEqual(scan(self.a, self.b)[0][2], 'changed')

    def test_extension_and_missing_large_files(self):
        (self.a / 'video.mp4').write_bytes(b'a' * 101)
        (self.b / 'video.mkv').write_bytes(b'a' * 101)
        with patch('core.LARGE_FILE_THRESHOLD', 100), patch('core.digest', side_effect=AssertionError('Unexpected hash')):
            self.assertEqual([r[2] for r in scan(self.a, self.b)], ['missing', 'missing'])

    def test_large_manual_copy_can_be_declined_without_hash(self):
        (self.a / 'video.mp4').write_bytes(b'a' * 101)
        (self.b / 'video.mp4').write_bytes(b'old')
        with patch('core.LARGE_FILE_THRESHOLD', 100), patch('core.digest', side_effect=AssertionError('Unexpected hash')):
            copy_item(self.a / 'video.mp4', self.b / 'video.mp4', lambda *_: False)
        self.assertEqual((self.b / 'video.mp4').read_bytes(), b'old')

    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.a = Path(self.temp.name) / 'master'
        self.b = Path(self.temp.name) / 'backup'
        self.a.mkdir()
        self.b.mkdir()

    def test_comparison(self):
        for name in ['same', 'changed', 'only-master', 'conflict']:
            (self.a / name).write_text('abc')
        (self.b / 'same').write_text('abc')
        (self.b / 'changed').write_text('xyz')
        (self.b / 'only-backup').write_text('old')
        (self.b / 'conflict').mkdir()
        (self.a / 'folder').mkdir()
        (self.b / 'folder').mkdir()
        (self.a / 'folder' / 'nested').write_text('not compared at this level')
        states = {(p or q).name: s for p, q, s, _ in scan(self.a, self.b)}
        self.assertEqual(states, dict(same='same', changed='changed', conflict='conflict', folder='folder', **{'only-master': 'missing', 'only-backup': 'missing'}))

    def test_merge_and_overwrite_decision(self):
        (self.a / 'nested').mkdir()
        (self.a / 'nested' / 'new').write_text('new')
        (self.a / 'existing').write_text('updated')
        (self.b / 'existing').write_text('old')
        (self.b / 'extra').write_text('keep')
        copy_item(self.a, self.b, lambda *_: False)
        self.assertEqual((self.b / 'existing').read_text(), 'old')
        self.assertEqual((self.b / 'nested' / 'new').read_text(), 'new')
        copy_item(self.a, self.b, lambda *_: True)
        self.assertEqual((self.b / 'existing').read_text(), 'updated')
        self.assertTrue((self.b / 'extra').exists())
        self.assertFalse(list(self.b.glob('.foldermirror-*')))

    def test_conflict_is_preserved(self):
        (self.a / 'x').write_text('file')
        (self.b / 'x').mkdir()
        with self.assertRaises(OSError):
            copy_item(self.a / 'x', self.b / 'x', lambda *_: True)
        self.assertTrue((self.b / 'x').is_dir())

    def test_roots_cannot_overlap(self):
        with self.assertRaises(ValueError):
            validate_roots(self.a, self.a)
        nested = self.a / 'nested'
        nested.mkdir()
        with self.assertRaises(ValueError):
            validate_roots(self.a, nested)
        self.assertEqual(validate_roots(self.a, self.b), (self.a, self.b))


if __name__ == '__main__':
    unittest.main()

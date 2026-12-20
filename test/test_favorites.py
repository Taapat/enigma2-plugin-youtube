import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'src'))

from YouTubeFavorites import YouTubeFavorites, channel_id, uploads_id  # noqa: E402

A = 'a' * 22
B = 'b' * 22


class TestFavorites(unittest.TestCase):
	def setUp(self):
		self.dir = tempfile.mkdtemp()
		self.path = os.path.join(self.dir, 'YouTubeFavorites.json')

	def tearDown(self):
		shutil.rmtree(self.dir)

	def test_ids(self):
		self.assertEqual(channel_id('UU' + A), 'UC' + A)
		self.assertEqual(channel_id('UC' + A), 'UC' + A)
		self.assertEqual(uploads_id('UC' + A), 'UU' + A)
		self.assertIsNone(channel_id('PL' + A))
		self.assertIsNone(channel_id('UCabc'))  # too short
		self.assertIsNone(channel_id('UULF' + A))  # videos playlist
		self.assertIsNone(channel_id(None))
		self.assertIsNone(uploads_id('recent_subscr'))

	def test_empty_without_file(self):
		self.assertEqual(YouTubeFavorites(self.path).entries(), [])

	def test_broken_file(self):
		with open(self.path, 'w') as f:
			f.write('{not json')
		self.assertEqual(YouTubeFavorites(self.path).channels, [])
		with open(self.path, 'w') as f:
			json.dump([{'id': 'UC' + A, 'title': 'A'}, {'title': 'no id'}, 'x', {'id': 'UC' + A}], f)
		self.assertEqual([c['id'] for c in YouTubeFavorites(self.path).channels], ['UC' + A])

	def test_add_remove_and_persist(self):
		fav = YouTubeFavorites(self.path)
		self.assertTrue(fav.add('UU' + B, 'beta', 'http://t/b.jpg'))
		self.assertTrue(fav.add('UC' + A, 'Alpha'))
		self.assertFalse(fav.add('UU' + A, 'Alpha again'))
		self.assertFalse(fav.add('recent_subscr', 'Recent'))
		self.assertTrue(fav.contains('UU' + A))
		fav = YouTubeFavorites(self.path)
		entries = fav.entries()
		self.assertEqual([e[0] for e in entries], ['UU' + A, 'UU' + B])  # sorted by title
		self.assertEqual(entries[1][1], 'http://t/b.jpg')
		self.assertEqual(entries[0][3], 'Alpha')
		self.assertEqual(len(entries[0]), 12)
		self.assertTrue(fav.remove('UU' + A))
		self.assertFalse(fav.remove('UU' + A))
		self.assertEqual([c['id'] for c in YouTubeFavorites(self.path).channels], ['UC' + B])
		self.assertFalse(os.path.exists(self.path + '.tmp'))

	def test_save_failure_keeps_list(self):
		fav = YouTubeFavorites(os.path.join(self.dir, 'missing', 'YouTubeFavorites.json'))
		self.assertFalse(fav.add('UC' + A, 'Alpha'))
		self.assertEqual(fav.channels, [])
		fav = YouTubeFavorites(self.path)
		self.assertTrue(fav.add('UC' + A, 'Alpha'))
		fav.path = os.path.join(self.dir, 'missing', 'YouTubeFavorites.json')
		self.assertFalse(fav.remove('UC' + A))
		self.assertTrue(fav.contains('UC' + A))


if __name__ == '__main__':
	unittest.main()

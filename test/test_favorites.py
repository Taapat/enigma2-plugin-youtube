import json
import os
import shutil
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.join(os.path.dirname(os.path.abspath(__file__)), '..', 'src'))

from YouTubeFavorites import YouTubeFavorites, channel_id, uploads_id  # noqa: E402


class TestFavorites(unittest.TestCase):
	def setUp(self):
		self.dir = tempfile.mkdtemp()
		self.path = os.path.join(self.dir, 'YouTubeFavorites.json')

	def tearDown(self):
		shutil.rmtree(self.dir)

	def test_ids(self):
		self.assertEqual(channel_id('UUabc'), 'UCabc')
		self.assertEqual(channel_id('UCabc'), 'UCabc')
		self.assertEqual(uploads_id('UCabc'), 'UUabc')
		self.assertIsNone(channel_id('PLabc'))
		self.assertIsNone(channel_id(None))
		self.assertIsNone(uploads_id('recent_subscr'))

	def test_empty_without_file(self):
		self.assertEqual(YouTubeFavorites(self.path).entries(), [])

	def test_broken_file(self):
		with open(self.path, 'w') as f:
			f.write('{not json')
		self.assertEqual(YouTubeFavorites(self.path).channels, [])
		with open(self.path, 'w') as f:
			json.dump([{'id': 'UCa', 'title': 'A'}, {'title': 'no id'}, 'x', {'id': 'UCa'}], f)
		self.assertEqual([c['id'] for c in YouTubeFavorites(self.path).channels], ['UCa'])

	def test_add_remove_and_persist(self):
		fav = YouTubeFavorites(self.path)
		self.assertTrue(fav.add('UUb', 'beta', 'http://t/b.jpg'))
		self.assertTrue(fav.add('UCa', 'Alpha'))
		self.assertFalse(fav.add('UUa', 'Alpha again'))
		self.assertFalse(fav.add('recent_subscr', 'Recent'))
		self.assertTrue(fav.contains('UUa'))
		fav = YouTubeFavorites(self.path)
		entries = fav.entries()
		self.assertEqual([e[0] for e in entries], ['UUa', 'UUb'])  # sorted by title
		self.assertEqual(entries[1][1], 'http://t/b.jpg')
		self.assertEqual(entries[0][3], 'Alpha')
		self.assertEqual(len(entries[0]), 12)
		self.assertTrue(fav.remove('UUa'))
		self.assertFalse(fav.remove('UUa'))
		self.assertEqual([c['id'] for c in YouTubeFavorites(self.path).channels], ['UCb'])
		self.assertFalse(os.path.exists(self.path + '.tmp'))


if __name__ == '__main__':
	unittest.main()

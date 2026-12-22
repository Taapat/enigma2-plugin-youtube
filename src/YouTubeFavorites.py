# -*- coding: utf-8 -*-
"""Local list of favorite channels.

The list is stored on the receiver, so it also works without a YouTube
login and does not change the subscriptions of the YouTube account.
"""
from __future__ import print_function

import os
import sys
from json import dump, load


FAVORITES_FILE = '/etc/enigma2/YouTubeFavorites.json'
ID_LENGTH = 24  # UC or UU and 22 characters
PY2 = sys.version_info[0] == 2


def channel_id(ytid):
	"""Return the 'UC...' channel id for a channel or uploads playlist id."""
	if ytid and len(ytid) == ID_LENGTH and ytid[:2] in ('UC', 'UU'):
		return 'UC' + ytid[2:]
	return None


def uploads_id(ytid):
	"""Return the 'UU...' uploads playlist id for a channel id."""
	_id = channel_id(ytid)
	return 'UU' + _id[2:] if _id else None


def _text(value):
	""" python 2: utf-8 str like the other titles of the plugin """
	if PY2 and not isinstance(value, bytes):
		return value.encode('utf-8')
	return value


class YouTubeFavorites(object):
	def __init__(self, path=FAVORITES_FILE):
		self.path = path
		self.channels = self.load()

	def load(self):
		try:
			with open(self.path) as f:
				data = load(f)
		except (IOError, OSError, ValueError):
			return []
		channels = []
		seen = set()
		for channel in data if isinstance(data, list) else []:
			try:
				_id = channel_id(_text(channel['id']))
				title = _text(channel.get('title') or _id)
				thumbnail = _text(channel.get('thumbnail') or '')
			except (AttributeError, KeyError, TypeError):
				continue
			if _id and _id not in seen:
				seen.add(_id)
				channels.append({'id': _id, 'title': title, 'thumbnail': thumbnail})
		return channels

	def save(self):
		""" Write a new file and replace the old one with it, so a power cut
		leaves the old or the new list, never a broken one """
		tmp = self.path + '.tmp'
		try:
			with open(tmp, 'w') as f:
				dump(self.channels, f, indent=1, sort_keys=True)
				f.flush()
				os.fsync(f.fileno())
			if os.name == 'nt' and os.path.exists(self.path):  # pragma: no cover
				os.remove(self.path)  # rename does not replace on Windows (tests)
			os.rename(tmp, self.path)
		except (IOError, OSError, TypeError, ValueError) as e:
			print('[YouTube] Error saving favorites', e)
			try:
				if os.path.exists(tmp):
					os.remove(tmp)
			except OSError:
				pass
			return False
		return True

	def contains(self, ytid):
		_id = channel_id(ytid)
		return any(c['id'] == _id for c in self.channels)

	def _change(self, channels):
		""" Keep the new list only when it was saved """
		old = self.channels
		self.channels = channels
		if self.save():
			return True
		self.channels = old
		return False

	def add(self, ytid, title, thumbnail=''):
		_id = channel_id(ytid)
		if not _id or self.contains(_id):
			return False
		channels = self.channels + [{'id': _id, 'title': title or _id,
			'thumbnail': thumbnail or ''}]
		channels.sort(key=lambda c: c['title'].lower())
		return self._change(channels)

	def remove(self, ytid):
		_id = channel_id(ytid)
		channels = [c for c in self.channels if c['id'] != _id]
		if len(channels) == len(self.channels):
			return False
		return self._change(channels)

	def entries(self):
		"""Entries in the same format as the subscriptions list."""
		return [(uploads_id(c['id']),
			c['thumbnail'],
			None,
			c['title'],
			'', '', None, None, None, None, None, '') for c in self.channels]

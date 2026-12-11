# -*- coding: utf-8 -*-
"""Local list of favorite channels.

The list is stored on the receiver, so it also works without a YouTube
login and does not change the subscriptions of the YouTube account.
"""
from __future__ import print_function

import os
from json import dump, load


FAVORITES_FILE = '/etc/enigma2/YouTubeFavorites.json'


def channel_id(ytid):
	"""Return the 'UC...' channel id for a channel or uploads playlist id."""
	if ytid and len(ytid) > 2 and ytid[:2] in ('UC', 'UU'):
		return 'UC' + ytid[2:]
	return None


def uploads_id(ytid):
	"""Return the 'UU...' uploads playlist id for a channel id."""
	_id = channel_id(ytid)
	return 'UU' + _id[2:] if _id else None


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
				_id = channel_id(channel['id'])
				title = channel.get('title') or _id
			except (AttributeError, KeyError, TypeError):
				continue
			if _id and _id not in seen:
				seen.add(_id)
				channels.append({'id': _id, 'title': title,
					'thumbnail': channel.get('thumbnail') or ''})
		return channels

	def save(self):
		tmp = self.path + '.tmp'
		try:
			with open(tmp, 'w') as f:
				dump(self.channels, f, indent=1, sort_keys=True)
			os.rename(tmp, self.path)
		except (IOError, OSError) as e:
			print('[YouTube] Error saving favorites', e)
			return False
		return True

	def contains(self, ytid):
		_id = channel_id(ytid)
		return any(c['id'] == _id for c in self.channels)

	def add(self, ytid, title, thumbnail=''):
		_id = channel_id(ytid)
		if not _id or self.contains(_id):
			return False
		self.channels.append({'id': _id, 'title': title or _id,
			'thumbnail': thumbnail or ''})
		self.channels.sort(key=lambda c: c['title'].lower())
		return self.save()

	def remove(self, ytid):
		_id = channel_id(ytid)
		count = len(self.channels)
		self.channels = [c for c in self.channels if c['id'] != _id]
		if len(self.channels) == count:
			return False
		return self.save()

	def entries(self):
		"""Entries in the same format as the subscriptions list."""
		return [(uploads_id(c['id']),
			c['thumbnail'],
			None,
			c['title'],
			'', '', None, None, None, None, None, '') for c in self.channels]

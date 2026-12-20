# -*- coding: UTF-8 -*-
""" Segments to skip from the SponsorBlock community database (sponsor.ajay.app).
Only the first four characters of the video id's sha256 hash go to the server,
it answers for all videos with that prefix. """

from __future__ import print_function

from hashlib import sha256
from json import dumps
from json import loads

from .compat import compat_urlencode
from .compat import compat_urlopen


API_URL = 'https://sponsor.ajay.app/api/skipSegments/%s?%s'
CATEGORIES = ['sponsor', 'selfpromo', 'interaction']


def parse_segments(data, video_id):
	""" (start, end) in seconds for video_id from an API answer, sorted """
	segments = []
	for video in data if isinstance(data, list) else []:
		if not isinstance(video, dict) or video.get('videoID') != video_id:
			continue
		for item in video.get('segments') or []:
			try:
				start, end = (float(x) for x in item['segment'])
			except (KeyError, TypeError, ValueError):
				continue
			if item.get('actionType', 'skip') == 'skip' and end - start >= 1:
				segments.append((start, end))
	merged = []  # overlapping segments (sponsor and self promotion) as one
	for start, end in sorted(segments):
		if merged and start <= merged[-1][1]:
			merged[-1] = (merged[-1][0], max(merged[-1][1], end))
		else:
			merged.append((start, end))
	return merged


def get_segments(video_id, timeout=5):
	""" Segments to skip for video_id, [] when there are none or on any error """
	prefix = sha256(video_id.encode('utf-8')).hexdigest()[:4]
	query = compat_urlencode({'categories': dumps(CATEGORIES), 'actionTypes': dumps(['skip'])})
	try:
		response = compat_urlopen(API_URL % (prefix, query), timeout=timeout)
		try:
			data = loads(response.read().decode('utf-8'))
		finally:
			response.close()
	except Exception as e:  # 404 = no segments for any video with this prefix
		print('[SponsorBlock] No segments:', e)
		return []
	return parse_segments(data, video_id)

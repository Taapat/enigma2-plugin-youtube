"""Tests of the format, audio and manifest choice without network access.
Run after .github/scripts/prepare-tests.sh (src without enigma2)."""
from __future__ import print_function

import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src import YouTubeVideoUrl as video_url  # noqa: E402
from src.SponsorBlock import parse_segments  # noqa: E402

YouTubeVideoUrl = video_url.YouTubeVideoUrl


@pytest.fixture
def ytdl():
	return YouTubeVideoUrl()


@pytest.fixture
def audio_language(monkeypatch):
	""" Set the preferred audio language for one test """
	def set_language(language):
		monkeypatch.setattr(YouTubeVideoUrl, '_audio_language', staticmethod(lambda: language))
	return set_language


def status(**kwargs):
	return {'playabilityStatus': kwargs}


@pytest.mark.parametrize('response,expected', (
	(status(status='LOGIN_REQUIRED', reason=u'Sign in to confirm you\u2019re not a bot'), True),
	(status(status='LOGIN_REQUIRED', reason='Melde dich an, damit wir sehen, dass du kein Bot bist'), True),
	(status(status='LOGIN_REQUIRED', reason=u'\u041f\u043e\u0434\u0442\u0432\u0435\u0440\u0434\u0438\u0442\u0435, \u0447\u0442\u043e \u0432\u044b \u043d\u0435 \u0431\u043e\u0442'), True),
	(status(status='LOGIN_REQUIRED', reason='This video may be inappropriate for some users.', desktopLegacyAgeGateReason=1), False),
	(status(status='OK'), False),
	({}, False),
))
def test_bot_check(response, expected):
	assert YouTubeVideoUrl._is_bot_check(response) == expected


def audio(url, **kwargs):
	fmt = {'itag': 140, 'mimeType': 'audio/mp4', 'url': url}
	fmt.update(kwargs)
	return fmt


SINGLE_TRACK = [
	audio('https://x/?itag=140&xtags=drc%3D1', isDrc=True),
	audio('https://x/?itag=140&plain=1'),
]
MULTI_TRACK = [
	audio('https://x/?itag=140&xtags=acont%3Ddubbed-auto%3Alang%3Dde', audioTrack={'displayName': 'German', 'id': 'de.3'}),
	audio('https://x/?itag=140&xtags=acont%3Doriginal%3Adrc%3D1%3Alang%3Den', isDrc=True,
		audioTrack={'displayName': 'English (original)', 'id': 'en.4'}),
	audio('https://x/?itag=140&xtags=acont%3Doriginal%3Alang%3Den', audioTrack={'displayName': 'English (original)', 'id': 'en.4'}),
	audio('https://x/?itag=140&xtags=acont%3Ddescriptive%3Alang%3Dde',
		audioTrack={'displayName': 'German descriptive', 'id': 'de.5'}),
]


def test_audio_no_drc(ytdl, audio_language):
	audio_language('')
	assert ytdl._extract_dash_audio_format(SINGLE_TRACK, None, 'en') == 'https://x/?itag=140&plain=1'
	assert ytdl._extract_dash_audio_format(MULTI_TRACK, None, 'en') == 'https://x/?itag=140&xtags=acont%3Doriginal%3Alang%3Den'


def test_audio_search_language(ytdl, audio_language):
	audio_language('de')
	assert ytdl._extract_dash_audio_format(MULTI_TRACK, None, 'de') == 'https://x/?itag=140&xtags=acont%3Ddubbed-auto%3Alang%3Dde'
	audio_language('fr')  # not there: the original
	assert ytdl._extract_dash_audio_format(MULTI_TRACK, None, 'fr') == 'https://x/?itag=140&xtags=acont%3Doriginal%3Alang%3Den'


def test_hls_audio_group(ytdl, audio_language):
	manifest = '\n'.join((
		'#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="a",NAME="English (original)",LANGUAGE="en",URI="https://x/en/acont=original/x"',
		'#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="a",NAME="Deutsch",LANGUAGE="de-DE",URI="https://x/de/acont=dubbed-auto/x"'))
	audio_language('')
	assert ytdl._get_m3u8_audio_urls(manifest) == {'a': 'https://x/en/acont=original/x'}
	audio_language('de')
	assert ytdl._get_m3u8_audio_urls(manifest) == {'a': 'https://x/de/acont=dubbed-auto/x'}


DASH = ('136', '135')
V136 = {'itag': 136, 'mimeType': 'video/mp4', 'url': 'https://x/?itag=136'}
V135_CIPHER = {'itag': 135, 'mimeType': 'video/mp4', 'signatureCipher': 's=bad&url=https://x/'}
P18 = {'itag': 18, 'mimeType': 'video/mp4', 'url': 'https://x/?itag=18'}
A140 = audio('https://x/?itag=140')


def test_dash_with_audio(ytdl):
	assert ytdl._extract_fmt_video_format([V136, P18, A140], None, DASH) == \
		('https://x/?itag=136&suburi=https://x/?itag=140', '136')


def test_dash_without_audio(ytdl):
	assert ytdl._extract_fmt_video_format([V136, P18], None, DASH) == ('https://x/?itag=18', '18')


def test_failing_format_skipped(ytdl):
	def broken(*args):
		raise ValueError('signature code changed')
	ytdl._decrypt_signature_url = broken
	assert ytdl._extract_fmt_video_format([V135_CIPHER, P18], None, DASH) == ('https://x/?itag=18', '18')


HLS_MANIFEST = '\n'.join((
	'#EXTM3U',
	'#EXT-X-STREAM-INF:BANDWIDTH=2500000,CODECS="mp4a.40.2,avc1.4d401f",RESOLUTION=1280x720,FRAME-RATE=30',
	'https://m/itag/95/720p30',
	'#EXT-X-STREAM-INF:BANDWIDTH=4000000,CODECS="mp4a.40.2,avc1.4d4020",RESOLUTION=1280x720,FRAME-RATE=60',
	'https://m/itag/300/720p60',
	'#EXT-X-STREAM-INF:BANDWIDTH=6000000,CODECS="mp4a.40.2,avc1.64002a",RESOLUTION=1920x1080,FRAME-RATE=60',
	'https://m/itag/301/1080p60',
	'#EXT-X-STREAM-INF:BANDWIDTH=20000000,CODECS="mp4a.40.2,vp09.00.51.08",RESOLUTION=3840x2160,FRAME-RATE=60',
	'https://m/itag/625/2160p60vp9',
	'#EXT-X-STREAM-INF:BANDWIDTH=1000000,CODECS="mp4a.40.2,avc1.4d401e",RESOLUTION=480x854,FRAME-RATE=30',
	'https://m/itag/94/portrait480',
))


@pytest.mark.parametrize('max_height,expected', (
	(720, '720p60'), (1080, '1080p60'), (9999, '1080p60'), (480, 'portrait480'), (144, 'portrait480'),
))
def test_hls_variant(ytdl, monkeypatch, max_height, expected):
	ytdl._download_webpage = lambda url, *args, **kwargs: HLS_MANIFEST
	monkeypatch.setattr(YouTubeVideoUrl, '_max_height', staticmethod(lambda: max_height))
	assert ytdl._extract_from_m3u8('manifest')[0]['url'].rsplit('/', 1)[1] == expected


def test_sponsorblock_segments():
	data = [{'videoID': 'x', 'segments': [
		{'segment': [30, 40], 'actionType': 'mute'},
		{'segment': [10, 20.5], 'actionType': 'skip'},
		{'segment': [1, 1.2]},
		{'segment': ['a', 3]},
	]}, {'videoID': 'y', 'segments': [{'segment': [0, 99]}]}]
	assert parse_segments(data, 'x') == [(10.0, 20.5)]
	assert parse_segments({'error': 1}, 'x') == []

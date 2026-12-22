"""Tests of the format, audio and manifest choice without network access.
Run after .github/scripts/prepare-tests.sh (src without enigma2)."""
from __future__ import print_function

import json
import os
import sys

import pytest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from src import compat  # noqa: E402
from src import YouTubeVideoUrl as video_url  # noqa: E402
from src.jsinterp import JSInterpreter, JSUndefined  # noqa: E402
from src.OAuth import read_key_file  # noqa: E402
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


VIDEO = 'jNQXAC9IVRw'
WATCH_PAGE = 'ytcfg.set({"INNERTUBE_CONTEXT": {"client": {"visitorData": "VISITOR"}}});'
PLAYS = {
	'playabilityStatus': {'status': 'OK'},
	'videoDetails': {'videoId': VIDEO},
	'streamingData': {'formats': [{'itag': 18, 'mimeType': 'video/mp4; codecs="avc1, mp4a"', 'url': 'https://x/18'}]}
}
BOT = status(status='LOGIN_REQUIRED', reason=u'Sign in to confirm you\u2019re not a bot')
GONE = status(status='ERROR', reason='Video unavailable')
RELOAD = status(status='UNPLAYABLE', reason='The page needs to be reloaded.')
AGE = status(status='LOGIN_REQUIRED', reason='Sign in to confirm your age', desktopLegacyAgeGateReason=1)
OFFLINE = dict(status(status='LIVE_STREAM_OFFLINE', reason='Live in 2 hours'), videoDetails={'videoId': VIDEO})


@pytest.mark.parametrize('answers,expected,asked', (
	# a normal video is one request
	({3: PLAYS}, 'https://x/18', [3]),
	# the second client when the first is refused, or does not answer at all
	({3: BOT, 101: PLAYS}, 'https://x/18', [3, 'watch', 101]),
	({3: GONE, 101: PLAYS}, 'https://x/18', [3, 'watch', 101]),
	({3: dict(RELOAD, videoDetails={'videoId': VIDEO}), 101: PLAYS}, 'https://x/18', [3, 'watch', 101]),
	({101: PLAYS}, 'https://x/18', [3, 'watch', 101]),
	# the bot check stops there
	({3: BOT, 101: BOT}, 'not a bot', [3, 'watch', 101]),
	({3: BOT}, 'not a bot', [3, 'watch', 101]),
	# else the fallbacks go on, the first reason is shown
	({3: GONE, 101: BOT, 7: RELOAD}, 'Video unavailable', [3, 'watch', 101, 'watch', 7]),
	({3: GONE, 101: GONE, 7: BOT}, 'Video unavailable', [3, 'watch', 101, 'watch', 7]),
	({3: GONE, 101: GONE, 7: PLAYS}, 'https://x/18', [3, 'watch', 101, 'watch', 7]),
	# not refused: the age gate has its own clients, a broadcast starts later
	({3: dict(AGE, videoDetails={'videoId': VIDEO}), 56: PLAYS}, 'https://x/18', [3, 56]),
	({3: OFFLINE}, 'Live in 2 hours', [3]),
))
def test_player_clients(ytdl, monkeypatch, max_resolution, answers, expected, asked):
	requests = []

	def download(url, data=None, headers=None):
		if '/watch?' in url:
			requests.append('watch')
			return WATCH_PAGE
		client = headers['X-YouTube-Client-Name']
		requests.append(client)
		if client == 101:
			assert headers['X-Goog-Visitor-Id'] == 'VISITOR'
			assert data['context']['client']['visitorData'] == 'VISITOR'
		if client not in answers:
			raise RuntimeError('Forbidden')
		return json.dumps(answers[client])

	monkeypatch.setattr(ytdl, '_download_webpage', download)
	monkeypatch.setattr(ytdl, '_extract_signature_timestamp', lambda: (None, None))
	try:
		result = ytdl.extract(VIDEO)
	except RuntimeError as ex:
		result = ex.args[0]
	assert expected in result
	assert requests == asked


def test_visitor_id_is_kept(ytdl, monkeypatch):
	pages = []
	answers = [PLAYS, PLAYS, BOT]
	monkeypatch.setattr(ytdl, '_download_webpage', lambda url: pages.append(url) or WATCH_PAGE)
	monkeypatch.setattr(ytdl, '_extract_player_response', lambda *args: (answers.pop(0), None))
	assert ytdl._extract_visionos_response(VIDEO, 'en') == PLAYS
	assert ytdl._extract_visionos_response(VIDEO, 'en') == PLAYS
	assert len(pages) == 1
	assert ytdl._extract_visionos_response(VIDEO, 'en') is None
	assert ytdl._visitor_id is None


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
	assert ytdl._extract_dash_audio_format(SINGLE_TRACK, None) == 'https://x/?itag=140&plain=1'
	assert ytdl._extract_dash_audio_format(MULTI_TRACK, None) == 'https://x/?itag=140&xtags=acont%3Doriginal%3Alang%3Den'


def test_audio_search_language(ytdl, audio_language):
	audio_language('de')
	assert ytdl._extract_dash_audio_format(MULTI_TRACK, None) == 'https://x/?itag=140&xtags=acont%3Ddubbed-auto%3Alang%3Dde'
	audio_language('fr')  # not there: the original
	assert ytdl._extract_dash_audio_format(MULTI_TRACK, None) == 'https://x/?itag=140&xtags=acont%3Doriginal%3Alang%3Den'


def test_hls_audio_group(ytdl, audio_language):
	manifest = '\n'.join((
		'#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="a",NAME="English (original)",LANGUAGE="en",URI="https://x/en/acont=original/x"',
		'#EXT-X-MEDIA:TYPE=AUDIO,GROUP-ID="a",NAME="Deutsch",LANGUAGE="de-DE",URI="https://x/de/acont=dubbed-auto/x"'))
	audio_language('')
	assert ytdl._get_m3u8_audio_urls(manifest) == {'a': 'https://x/en/acont=original/x'}
	audio_language('de')
	assert ytdl._get_m3u8_audio_urls(manifest) == {'a': 'https://x/de/acont=dubbed-auto/x'}


V136 = {'itag': 136, 'mimeType': 'video/mp4; codecs="avc1.4d401f"', 'url': 'https://x/?itag=136', 'height': 720}
V135_CIPHER = {'itag': 135, 'mimeType': 'video/mp4', 'signatureCipher': 's=bad&url=https://x/'}
P18 = {'itag': 18, 'mimeType': 'video/mp4; codecs="avc1.42001E, mp4a.40.2"', 'url': 'https://x/?itag=18',
	'audioQuality': 'AUDIO_QUALITY_LOW', 'height': 360}
A140 = audio('https://x/?itag=140')


@pytest.fixture
def max_resolution(monkeypatch):
	""" Priority list and maximum height for the maxResolution setting itag """
	def set_resolution(itag, height):
		groups = video_url.VIDEO_FORMAT_GROUPS
		formats, heights = (), ()
		for group_height, group in groups:
			formats = group + formats
			heights = (group_height,) * len(group) + heights
			if group[0] == itag:
				break
		monkeypatch.setattr(video_url, 'PRIORITY_VIDEO_FORMAT', formats)
		monkeypatch.setattr(video_url, 'PRIORITY_HEIGHTS', heights)
		monkeypatch.setattr(YouTubeVideoUrl, '_max_height', staticmethod(lambda: height))
	set_resolution('22', 720)
	return set_resolution


def test_dash_with_audio(ytdl, max_resolution):
	assert ytdl._extract_fmt_video_format([V136, P18, A140], None) == 'https://x/?itag=136&suburi=https://x/?itag=140'


def test_dash_without_audio(ytdl, max_resolution):
	assert ytdl._extract_fmt_video_format([V136, P18], None) == 'https://x/?itag=18'


def test_failing_format_skipped(ytdl, max_resolution):
	def broken(*args):
		raise ValueError('signature code changed')
	ytdl._decrypt_signature_url = broken
	ytdl._extract_player_info = lambda: 'abcdef12'
	assert ytdl._extract_fmt_video_format([V135_CIPHER, P18], None) == 'https://x/?itag=18'


def test_unknown_itag_by_height(ytdl, max_resolution):
	""" A new itag is ranked by its height and needs audio when it has none """
	new_720 = {'itag': 777, 'mimeType': 'video/mp4; codecs="avc1.64001f"', 'url': 'https://x/?itag=777', 'height': 720, 'width': 1280}
	new_1080 = {'itag': 778, 'mimeType': 'video/mp4; codecs="avc1.640028"', 'url': 'https://x/?itag=778', 'height': 1080, 'width': 1920}
	av1 = {'itag': 779, 'mimeType': 'video/mp4; codecs="av01.0.05M.08"', 'url': 'https://x/?itag=779', 'height': 720}
	assert ytdl._extract_fmt_video_format([new_1080, av1, P18, new_720, A140], None) == \
		'https://x/?itag=777&suburi=https://x/?itag=140'
	max_resolution('35', 480)  # above the maximum: the 360p format
	assert ytdl._extract_fmt_video_format([new_1080, P18, new_720, A140], None) == 'https://x/?itag=18'


def test_dash_off(ytdl, max_resolution):
	""" With DASH off a video without sound is never chosen, also an unknown itag """
	ytdl.use_dash_mp4 = ('136',)
	new = {'itag': 777, 'mimeType': 'video/mp4', 'url': 'https://x/?itag=777', 'height': 720}
	assert ytdl._extract_fmt_video_format([V136, new, P18, A140], None) == 'https://x/?itag=18'


@pytest.mark.parametrize('url,expected', (
	('https://x/videoplayback?a=1&n=abc&b=2', 'https://x/videoplayback?a=1&n=cba&b=2'),
	('https://x/videoplayback?a=1&n=abc', 'https://x/videoplayback?a=1&n=cba'),
	('https://x/videoplayback?n=abc&abc=abc', 'https://x/videoplayback?n=cba&abc=abc'),
	('https://x/videoplayback?a=1', 'https://x/videoplayback?a=1'),
))
def test_unthrottle_url(ytdl, url, expected):
	ytdl._extract_function = lambda player_id, n_id: lambda n: n[::-1]
	assert ytdl._unthrottle_url(url, 'abcdef12') == expected


def test_unthrottle_failure_kept(ytdl):
	""" A failed n is not decrypted again for every format """
	calls = []

	def failing(player_id, n_id):
		calls.append(n_id)
		return lambda n: None  # not a string
	ytdl._extract_function = failing
	url = 'https://x/videoplayback?n=abc'
	assert ytdl._unthrottle_url(url, 'abcdef12') == url
	assert ytdl._unthrottle_url(url, 'abcdef12') == url
	assert len(calls) == 1


@pytest.mark.parametrize('jscode,expected', (
	('a.D&&(b=a.get("n"))&&(b=nfunc(b),a.set("n",b))', 'nfunc'),
	('var arr=[f1,f2];a.D&&(b=a.get("n"))&&(b=arr[1](b),a.set("n",b))', 'f2'),
	(';gen=function(a){var b=a.split("");return"x_w8_"+a}', 'gen'),
))
def test_n_function_name(jscode, expected):
	assert YouTubeVideoUrl._extract_n_function_name(jscode) == expected


def test_n_function_name_missing():
	with pytest.raises(RuntimeError):
		YouTubeVideoUrl._extract_n_function_name('var a=1;')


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


def test_m3u8_attributes():
	assert YouTubeVideoUrl._parse_m3u8_attributes(
		'BANDWIDTH=2500000,CODECS="mp4a.40.2,avc1.4d401f",RESOLUTION=1280x720,X-A=1') == {
		'BANDWIDTH': '2500000', 'CODECS': 'mp4a.40.2,avc1.4d401f', 'RESOLUTION': '1280x720', 'X-A': '1'}


def test_timezone_at_end_only():
	from src.jsinterp import extract_timezone
	assert extract_timezone('2020-01-01T10:00:00Z')[1] == '2020-01-01T10:00:00'
	assert extract_timezone('2020-01-01 Zulu 10:00')[1] == '2020-01-01 Zulu 10:00'


def test_sponsorblock_segments():
	data = [{'videoID': 'x', 'segments': [
		{'segment': [30, 40], 'actionType': 'mute'},
		{'segment': [10, 20.5], 'actionType': 'skip'},
		{'segment': [1, 1.2]},
		{'segment': ['a', 3]},
	]}, {'videoID': 'y', 'segments': [{'segment': [0, 99]}]}]
	assert parse_segments(data, 'x') == [(10.0, 20.5)]
	assert parse_segments({'error': 1}, 'x') == []


def test_sponsorblock_overlapping_segments():
	data = [{'videoID': 'x', 'segments': [
		{'segment': [10, 20]}, {'segment': [15, 30]}, {'segment': [30, 35]}, {'segment': [50, 60]}]}]
	assert parse_segments(data, 'x') == [(10.0, 35.0), (50.0, 60.0)]


def test_certificate_error():
	if compat.ssl is None:
		pytest.skip('no ssl')
	verify_failed = compat.ssl.SSLError(1, '[SSL: CERTIFICATE_VERIFY_FAILED] certificate verify failed')
	assert compat.is_certificate_error(compat.compat_URLError(verify_failed))
	assert not compat.is_certificate_error(compat.compat_URLError(compat.ssl.SSLError(1, 'handshake failure')))
	assert not compat.is_certificate_error(compat.compat_URLError('timed out'))


def test_urlopen_result_per_call(monkeypatch):
	""" Answers of calls in several threads do not mix, a timeout raises """
	import threading
	import time

	def fake_urlopen(url, timeout=5, context=None):
		time.sleep(0.2 if url == 'slow' else 0.05)
		if url == 'hang':
			time.sleep(3)
		return 'answer of %s' % url

	monkeypatch.setattr(compat, 'urlopen', fake_urlopen)
	results = {}

	def run(url):
		results[url] = compat.compat_urlopen(url, timeout=1)

	threads = [threading.Thread(target=run, args=(u,)) for u in ('slow', 'fast')]
	for t in threads:
		t.start()
	for t in threads:
		t.join()
	assert results == {'slow': 'answer of slow', 'fast': 'answer of fast'}
	with pytest.raises(compat.compat_URLError):
		compat.compat_urlopen('hang', timeout=0.5)


def test_urlopen_without_ca_certificates(monkeypatch):
	if compat.ssl is None:
		pytest.skip('no ssl')
	calls = []

	def fake_urlopen(url, timeout=5, context=None):
		calls.append(context)
		if context is None:
			raise compat.compat_URLError(compat.ssl.SSLError(1, '[SSL: CERTIFICATE_VERIFY_FAILED]'))
		return 'answer'

	monkeypatch.setattr(compat, 'urlopen', fake_urlopen)
	monkeypatch.setattr(compat, '_check_certificates', [True])
	assert compat.urlopen_checked('x') == 'answer'
	assert compat.urlopen_checked('x') == 'answer'  # no second checked try
	assert calls == [None, compat._unverified_context, compat._unverified_context]


JS_CASES = (
	('return "x"+10', 'x10'), ('return "x"+0', 'x0'), ('return ""+1.5', '1.5'),
	('return [10,100,0].join(",")', '10,100,0'),
	('switch(a){case 1: return 5;default: return 7}', 5),
	('try{throw 1}catch(e){return typeof e}', 'object'),
	('var c=0;for(var i=0;i<5;i++){try{c++;break}catch(e){}}return c', 1),
	('return "abc".charCodeAt(4/2)', 99),
	('return typeof 1', 'number'), ('return typeof true', 'boolean'),
	('return -8>>1', -4), ('return 4294967295|0', -1), ('return 1<<31', -2147483648),
	('return -1%3', -1), ('return (-7%3+3)%3', 2),
	('return -1/0', float('-inf')), ('return "10"<9', False), ('return "a"<"b"', True),
	('var b=[1,2];return b[5]', JSUndefined), ('return "abc".split()', ['abc']),
	('var i=1,j=2;var x=i++ + j++;return x*100+i*10+j', 323),
)


@pytest.mark.parametrize('body,expected', JS_CASES)
def test_jsinterp_semantics(body, expected):
	jsi = JSInterpreter('function f(a){%s}' % body)
	assert jsi.extract_function_from_code(*jsi.extract_function_code('f'))([1]) == expected


def test_key_file():
	keys = read_key_file(['# comment', 'API_KEY = "abc" # own key', "YOUTUBE_API_CLIENT_ID='id1'",
		'MY_API_KEY_OLD=x', 'CLIENT_SECRET=', 'no line'])
	assert keys == {'API_KEY': 'abc', 'CLIENT_ID': 'id1'}

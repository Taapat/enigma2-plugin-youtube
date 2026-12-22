# -*- coding: UTF-8 -*-
# This video extraction code based on youtube-dl: https://github.com/ytdl-org/youtube-dl

from __future__ import print_function

from re import escape
from re import match
from re import search
from re import sub
from json import dumps
from json import loads
from time import time

from Components.config import config

from .compat import compat_basestring
from .compat import compat_parse_qs
from .compat import compat_Request
from .compat import compat_urlopen
from .compat import compat_URLError
from .compat import SUBURI
from .jsinterp import JSInterpreter


# YouTube serves none of the old webm, 3D and flv itags any more; AV1 and
# unknown VP9 formats are also left out by their codecs (_skip_fmt)
IGNORE_VIDEO_FORMAT = (
	'242', '243', '244', '245', '246', '247',  # webm
	'394', '395', '396', '397', '398', '399', '400', '401', '402',  # AV1
	'571', '694', '695', '696', '697', '698', '699', '700', '701', '702',  # AV1
	'249', '250', '251',  # webm audio
	'302'  # webm
)

# (height, itags) from the smallest to the largest resolution
VIDEO_FORMAT_GROUPS = (
	(144, ('17', '91', '13', '151', '160', '269')),
	(240, ('5', '36', '92', '132', '133', '229')),
	(360, ('18', '93', '34', '6', '134', '230')),
	(480, ('35', '59', '78', '94', '135', '212', '231')),
	(720, ('22', '95', '300', '136', '298', '232')),
	(1080, ('37', '96', '301', '137', '299', '248', '303', '270')),
	(9999, ('38', '266', '264', '138', '313', '315', '271', '272', '308'))  # 1440p and higher
)

PRIORITY_VIDEO_FORMAT = ()
PRIORITY_HEIGHTS = ()

USER_AGENT_WEB = 'Mozilla/5.0 (Windows NT 10.0; Win64; x64) AppleWebKit/537.36 (KHTML, like Gecko) Chrome/131.0.0.0 Safari/537.36'
USER_AGENT_VISIONOS = 'Mozilla/5.0 (Macintosh; Intel Mac OS X 15_7_3) AppleWebKit/605.1.15 (KHTML, like Gecko) Version/26.0 Safari/605.1.15'
PLAYER_ID_TTL = 1800  # seconds a player id of iframe_api is used


def create_priority_formats():
	""" The itags up to the maximum resolution setting, the best first """
	global PRIORITY_VIDEO_FORMAT, PRIORITY_HEIGHTS
	itag = config.plugins.YouTube.maxResolution.value
	PRIORITY_VIDEO_FORMAT = ()
	PRIORITY_HEIGHTS = ()
	for height, video_format in VIDEO_FORMAT_GROUPS:
		PRIORITY_VIDEO_FORMAT = video_format + PRIORITY_VIDEO_FORMAT
		PRIORITY_HEIGHTS = (height,) * len(video_format) + PRIORITY_HEIGHTS
		if video_format[0] == itag:
			break


create_priority_formats()


class YouTubeVideoUrl():
	def __init__(self):
		self.use_dash_mp4 = ()
		self._code_cache = {}
		self._player_cache = {}
		self._jsi_cache = {}
		self._player_id = (None, 0)  # (id, time it was read)
		self._visitor_id = None
		# (n parameter, decrypted n or None): a failure is kept too, all
		# formats of a video have the same n
		self.nsig_cache = (None, None)

	@staticmethod
	def try_get(src, getter):
		for x in getter:
			if isinstance(src, dict) and x in src:
				src = src[x]
			else:
				return None
		return src

	@staticmethod
	def _guess_encoding_from_content(content_type, webpage_bytes):
		m = match(r'[a-zA-Z0-9_.-]+/[a-zA-Z0-9_.-]+\s*;\s*charset=(.+)', content_type)
		if m:
			encoding = m.group(1)
		else:
			m = search(br'<meta[^>]+charset=[\'"]?([^\'")]+)[ /\'">]', webpage_bytes[:1024])
			if m:
				encoding = m.group(1).decode('ascii')
			elif webpage_bytes.startswith(b'\xff\xfe'):
				encoding = 'utf-16'
			else:
				encoding = 'utf-8'

		return encoding

	def _download_webpage(self, url, data=None, headers=None):
		""" Return the data of the page as a string """

		if data:
			data = dumps(data).encode('utf8')
		headers = dict(headers or {})
		# not "Python-urllib": a strong sign of a bot
		headers.setdefault('User-Agent', USER_AGENT_WEB)
		url = compat_Request(url, data=data, headers=headers)
		if data:
			url.get_method = lambda: 'POST'

		try:
			urlh = compat_urlopen(url, timeout=5)
		except compat_URLError as e:  # pragma: no cover
			raise RuntimeError(e.reason)

		try:
			content_type = urlh.headers.get('Content-Type', '')
			webpage_bytes = urlh.read()
		finally:
			urlh.close()
		encoding = self._guess_encoding_from_content(content_type, webpage_bytes)

		try:
			content = webpage_bytes.decode(encoding, 'replace')
		except Exception:  # pragma: no cover
			content = webpage_bytes.decode('utf-8', 'replace')

		return content

	@staticmethod
	def _extract_n_function_name(jscode):
		m = search(
			r'''(?x)
				(?:
					\.get\("n"\)\)&&\(b=|
					(?:
						b=String\.fromCharCode\(110\)|
						(?P<str_idx>[a-zA-Z0-9_$.]+)&&\(b="nn"\[\+(?P=str_idx)\]
					)
					(?:
						,[a-zA-Z0-9_$]+\(a\))?,c=a\.
						(?:
							get\(b\)|
							[a-zA-Z0-9_$]+\[b\]\|\|null
						)\)&&\(c=|
					\b(?P<var>[a-zA-Z0-9_$]+)=
				)(?P<nfunc>[a-zA-Z0-9_$]+)(?:\[(?P<idx>\d+)\])?\([a-zA-Z]\)
				(?(var),[a-zA-Z0-9_$]+\.set\((?:"n+"|[a-zA-Z0-9_$]+)\,(?P=var)\))
			''', jscode
		)
		if m:
			func_name, idx = m.group('nfunc', 'idx')
			if not idx:
				return func_name
			# the name is an array of functions: var name=[f1,f2]
			real_nfunc = search(r'var %s\s*=\s*\[(.+?)\]\s*[,;]' % escape(func_name), jscode)
			if real_nfunc:
				names = [x.strip() for x in real_nfunc.group(1).split(',')]
				if int(idx) < len(names):
					return names[int(idx)]
		print('[YouTubeVideoUrl] Falling back to generic n function search')
		m = search(
			r'''(?xs)
				;\s*(?P<name>[a-zA-Z0-9_$]+)\s*=\s*function\([a-zA-Z0-9_$]+\)
				\s*\{(?:(?!};).)+?return\s*(?P<q>["'])[\w-]+_w8_(?P=q)\s*\+\s*[a-zA-Z0-9_$]+
			''', jscode
		)
		if m:
			return m.group('name')
		raise RuntimeError('n function not found')

	def _extract_player_info(self):
		""" Id of the current player, read from iframe_api at most every PLAYER_ID_TTL seconds """
		player_id, read_at = self._player_id
		if player_id and time() - read_at < PLAYER_ID_TTL:
			return player_id
		res = self._download_webpage('https://www.youtube.com/iframe_api')
		if res:
			player_id = search(r'player\\?/([0-9a-fA-F]{8})\\?/', res)
			if player_id:
				self._player_id = (player_id.group(1), time())
				return player_id.group(1)
		print('[YouTubeVideoUrl] Cannot get player info')

	def _load_player(self, player_id):
		if player_id and player_id not in self._player_cache:
			# keep the current player only: each one is 2-3 MB
			self._player_cache = {}
			self._jsi_cache = {}
			self._code_cache = {k: v for k, v in self._code_cache.items() if '_%s_' % player_id in k}
			self._player_cache[player_id] = self._download_webpage(
				'https://www.youtube.com/s/player/%s/player_ias.vflset/en_US/base.js' % player_id
			)

	@staticmethod
	def _fixup_n_function_code(argnames, code):
		if not argnames:
			return argnames, code
		return argnames, sub(
			r';\s*if\s*\(\s*typeof\s+[a-zA-Z0-9_$]+\s*===?\s*(["\'])undefined\1\s*\)\s*return\s+%s;' % escape(argnames[0]),
			';', code)

	def _extract_function(self, player_id, s_id):
		if not player_id:
			raise RuntimeError('No player id')
		if player_id not in self._player_cache:
			self._load_player(player_id)
		if player_id not in self._jsi_cache:
			# one interpreter per player: it keeps the helper objects it found
			self._jsi_cache[player_id] = JSInterpreter(self._player_cache[player_id])
		jsi = self._jsi_cache[player_id]
		if s_id not in self._code_cache:
			if s_id.startswith('nsig_'):
				funcname = self._extract_n_function_name(self._player_cache[player_id])
			else:
				funcname = self._parse_sig_js(self._player_cache[player_id])
			self._code_cache[s_id] = self._fixup_n_function_code(*jsi.extract_function_code(funcname))
		return lambda s: jsi.extract_function_from_code(*self._code_cache[s_id])([s])

	def _unthrottle_url(self, url, player_id):
		m = search(r'[?&]n=([^&]+)', url)
		if not m:
			return url
		n_param = m.group(1)
		n_id = 'nsig_%s_%s' % (player_id, '.'.join(str(len(p)) for p in n_param.split('.')))
		if self.nsig_cache[0] != n_param:
			print('[YouTubeVideoUrl] Decrypt nsig', n_id)
			self.nsig_cache = (n_param, None)
			try:
				ret = self._extract_function(player_id, n_id)(n_param)
			except Exception as ex:
				print('[YouTubeVideoUrl] Unable to decode nsig', ex)
			else:
				if not isinstance(ret, compat_basestring) or ret.startswith('enhanced_except_') or ret.endswith(n_param):
					print('[YouTubeVideoUrl] Unhandled exception in decode', ret)
				else:
					self.nsig_cache = (n_param, ret)
			if not self.nsig_cache[1] and n_id in self._code_cache:
				del self._code_cache[n_id]  # the next video tries again
		if self.nsig_cache[1]:
			print('[YouTubeVideoUrl] Decrypted nsig %s => %s' % self.nsig_cache)
			return url[:m.start(1)] + self.nsig_cache[1] + url[m.end(1):]
		return url

	def _decrypt_signature_url(self, sc, player_id):
		"""Turn the encrypted s field into a working signature"""
		s = sc.get('s', [''])[0]
		s_id = 'sig_%s_%s' % (player_id, '.'.join(str(len(p)) for p in s.split('.')))
		print('[YouTubeVideoUrl] Decrypt signature', s_id)
		try:
			sig = self._extract_function(player_id, s_id)(s)
		except Exception as ex:
			print('[YouTubeVideoUrl] Signature extraction failed', ex)
			if s_id in self._code_cache:
				del self._code_cache[s_id]
		else:
			return '%s&%s=%s' % (sc['url'][0], sc['sp'][0] if 'sp' in sc else 'signature', sig)

	def _parse_sig_js(self, jscode):

		for pattern in (
				r'\b(?P<var>[a-zA-Z0-9_$]+)&&\((?P=var)=(?P<sig>[a-zA-Z0-9_$]{2,})\(decodeURIComponent\((?P=var)\)\)',
				r'(?P<sig>[a-zA-Z0-9_$]+)\s*=\s*function\(\s*(?P<arg>[a-zA-Z0-9_$]+)\s*\)\s*{\s*(?P=arg)\s*=\s*(?P=arg)\.split\(\s*""\s*\)\s*;\s*[^}]+;\s*return\s+(?P=arg)\.join\(\s*""\s*\)',
				r'(?:\b|[^a-zA-Z0-9_$])(?P<sig>[a-zA-Z0-9_$]{2,})\s*=\s*function\(\s*a\s*\)\s*{\s*a\s*=\s*a\.split\(\s*""\s*\)(?:;[a-zA-Z0-9_$]{2}\.[a-zA-Z0-9_$]{2}\(a,\d+\))?',
				# Old patterns
				r'\b[cs]\s*&&\s*[adf]\.set\([^,]+\s*,\s*encodeURIComponent\s*\(\s*(?P<sig>[a-zA-Z0-9$]+)\(',
				r'\b[a-zA-Z0-9]+\s*&&\s*[a-zA-Z0-9]+\.set\([^,]+\s*,\s*encodeURIComponent\s*\(\s*(?P<sig>[a-zA-Z0-9$]+)\(',
				r'\bm=(?P<sig>[a-zA-Z0-9$]{2,})\(decodeURIComponent\(h\.s\)\)'):
			mobj = search(pattern, jscode)
			if mobj:
				return mobj.group('sig')
		raise RuntimeError('Signature function not found')

	@staticmethod
	def _parse_m3u8_attributes(attrib):
		""" KEY=value,KEY="quoted, value" of an #EXT-X-...: line, without regex """
		result = {}
		pos = attrib.find(':') + 1 if attrib.startswith('#') else 0
		while pos < len(attrib):
			equal = attrib.find('=', pos)
			if equal < 0:
				break
			key = attrib[pos:equal].strip()
			if attrib.startswith('"', equal + 1):
				end = attrib.find('"', equal + 2)
				end = len(attrib) if end < 0 else end
				value = attrib[equal + 2:end]
				end = attrib.find(',', end)
			else:
				end = attrib.find(',', equal + 1)
				value = attrib[equal + 1:len(attrib) if end < 0 else end]
			if key:
				result[key] = value
			pos = len(attrib) if end < 0 else end + 1
		return result

	def _get_m3u8_audio_urls(self, manifest):
		audio_urls = {}
		audio_rank = {}
		prefer_lang = self._audio_language()
		if '#EXT-X-MEDIA:' in manifest:
			for line in manifest.splitlines():
				if line.startswith('#EXT-X-MEDIA:'):
					audio_info = self._parse_m3u8_attributes(line)
					group_id = audio_info.get('GROUP-ID')
					uri = audio_info.get('URI')
					if not uri:
						continue
					# one group can hold several languages (original + auto-dubbed), keep the original one
					text = (line + ' ' + uri).lower()
					if prefer_lang and (audio_info.get('LANGUAGE') or '').split('-')[0].lower() == prefer_lang:
						rank = -1
					elif search(r'acont(?:=|%3d|%253d|/)original', text) or 'original' in (audio_info.get('NAME') or '').lower():
						rank = 0
					elif search(r'acont(?:=|%3d|%253d|/)dubbed', text):
						rank = 3
					elif audio_info.get('DEFAULT') == 'YES':
						rank = 1
					else:
						rank = 2
					if group_id not in audio_rank or rank < audio_rank[group_id]:
						audio_rank[group_id] = rank
						audio_urls[group_id] = uri
		return audio_urls

	@staticmethod
	def _url_map_append(url_map, itag, url):
		if itag not in IGNORE_VIDEO_FORMAT:
			url_map.append({
				'url': url,
				'preference': PRIORITY_VIDEO_FORMAT.index(itag) if itag in PRIORITY_VIDEO_FORMAT else 100
			})

	@staticmethod
	def _max_height():
		""" Height of the maximum video resolution setting """
		return {'38': 9999, '37': 1080, '22': 720, '35': 480, '18': 360, '5': 240, '17': 144}.get(
			config.plugins.YouTube.maxResolution.value, 720)

	def _extract_from_m3u8(self, manifest_url):
		url_map = []
		variants = []
		audio_url = ''
		info = {}

		manifest = self._download_webpage(manifest_url)
		audio_urls = self._get_m3u8_audio_urls(manifest)

		for line in manifest.splitlines():
			if line.startswith('#EXT-X-STREAM-INF:'):
				info = self._parse_m3u8_attributes(line)
				audio_id = info.get('AUDIO')
				if audio_urls and audio_id and audio_id in audio_urls:
					audio_url = SUBURI + audio_urls.get(audio_id)
			elif line.startswith('https'):
				itag = ('/sgovp/' in line and search(r'itag%3D(\d+)/', line)) or search(r'/itag/(\d+)/', line)
				if itag:
					self._url_map_append(url_map, itag.group(1), line + audio_url)
				width, _, height = info.get('RESOLUTION', '').partition('x')
				resolution = width.isdigit() and height.isdigit()
				codecs = info.get('CODECS', '').lower()
				if resolution and 'av01' not in codecs and 'vp09' not in codecs and 'vp9' not in codecs:
					try:
						fps = float(info.get('FRAME-RATE') or 0)
						bandwidth = int(info.get('BANDWIDTH') or 0)
					except ValueError:  # pragma: no cover
						fps = bandwidth = 0
					# portrait streams: the smaller side is what the resolution setting means
					height = min(int(width), int(height))
					variants.append({'url': line + audio_url, 'height': height, 'fps': fps, 'bandwidth': bandwidth})
				audio_url = ''
				info = {}
		if variants:
			# By resolution, not by the itag list: live 60 fps and higher than 1080p
			# streams come with itags the list does not know or ranks low
			max_height = self._max_height()
			fitting = [v for v in variants if v['height'] <= max_height] or \
				sorted(variants, key=lambda v: v['height'])[:1]
			return sorted(fitting, key=lambda v: (v['height'], v['fps'], v['bandwidth']), reverse=True)
		return sorted(url_map, key=lambda k: k['preference'])

	@staticmethod
	def _is_video_only(fmt):
		""" A DASH video without sound: it needs an audio track """
		mime = (fmt.get('mimeType') or '').lower()
		return mime.startswith('video/') and not fmt.get('audioQuality') and 'mp4a' not in mime

	def _skip_fmt(self, fmt, itag):
		mime = (fmt.get('mimeType') or '').lower()
		return (
			fmt.get('targetDurationSec') or
			fmt.get('drmFamilies') or
			fmt.get('type') == 'FORMAT_STREAM_TYPE_OTF' or
			itag in IGNORE_VIDEO_FORMAT or
			'av01' in mime or  # receivers do not decode AV1
			itag in self.use_dash_mp4 or
			(self.use_dash_mp4 and self._is_video_only(fmt))  # DASH off: also unknown DASH itags
		)

	def _extract_url(self, fmt, player_id):
		url = fmt.get('url')
		if (not url and 'signatureCipher' in fmt) or (url and search(r'[?&]n=', url)):
			# the player of the ANDROID answer is not known yet
			player_id = player_id or self._extract_player_info()
		if not url and 'signatureCipher' in fmt:
			url = self._decrypt_signature_url(compat_parse_qs(fmt.get('signatureCipher', '')), player_id)
		if url:
			return self._unthrottle_url(url, player_id)

	def _format_pref(self, fmt, prefer, mime_type):
		"""
		prefer: the index of the itag in the priority list, 100 when it is
		not there. A not listed mp4 format comes after the listed ones of its
		height, a video above the maximum resolution and other containers are
		left out (200).
		"""
		if prefer != 100:
			return prefer
		if mime_type not in (fmt.get('mimeType') or '').lower():
			return 200
		if mime_type == 'audio/mp4':
			return 20
		height = min(fmt.get('height') or 0, fmt.get('width') or 0) or fmt.get('height') or 0
		if not height or height > self._max_height():
			return 200
		# the place behind the listed formats as high as or higher than this one
		return len([h for h in PRIORITY_HEIGHTS if h >= height])

	@staticmethod
	def _audio_language():
		""" Language of the audio track to prefer, '' for the original track """
		try:
			if config.plugins.YouTube.audioLanguage.value == 'search':
				return (config.plugins.YouTube.searchLanguage.value or '').lower()
		except Exception:  # pragma: no cover
			pass  # no enigma2 config (tests)
		return ''

	@staticmethod
	def _audio_track_rank(fmt, prefer_lang=''):
		""" Lower is better. Prefer the original (non-dubbed) audio track, or
		the one in prefer_lang when the user wants that.
		YouTube adds auto-dubbed tracks (de, hi, es, ...) with the same itag as
		the original one, so the itag alone can't tell them apart. """
		raw_url = (fmt.get('url') or fmt.get('signatureCipher') or '').lower()
		# The volume levelled (DRC) copy comes with the same itag, also on videos
		# with a single audio track: only take it when nothing else is there
		drc = 5 if fmt.get('isDrc') or search(r'drc(?:=|%3d|%253d)1', raw_url) else 0
		audio_track = fmt.get('audioTrack') or {}
		if not audio_track:
			return 1 + drc  # video has a single audio track
		name = (audio_track.get('displayName') or '').lower()
		track_lang = (audio_track.get('id') or '').split('.')[0].split('-')[0].lower()
		if prefer_lang and track_lang == prefer_lang and 'descriptive' not in name:
			return -1 + drc
		if search(r'acont(?:=|%3d|%253d)original', raw_url) or 'original' in name:
			return 0 + drc
		if 'descriptive' in name or search(r'acont(?:=|%3d|%253d)descriptive', raw_url):
			return 4 + drc
		if search(r'acont(?:=|%3d|%253d)dubbed', raw_url):
			return 3 + drc
		if audio_track.get('audioIsDefault'):
			return 1 + drc
		return 2 + drc

	def _sort_formats(self, priority_formats, streaming_formats, get_audio=None):
		sorted_fmt = []
		for fmt in streaming_formats:
			itag = str(fmt.get('itag', ''))
			if self._skip_fmt(fmt, itag):
				continue
			prefer = priority_formats.index(itag) if itag in priority_formats else 100
			prefer = self._format_pref(fmt, prefer, 'video/mp4' if get_audio is None else 'audio/mp4')
			if prefer < 200:
				if get_audio is not None:
					# track kind (original/dubbed) is more important than audio bitrate:
					# rank -1 ... 9 (DRC +5) times 1000, the itag place is below 200
					prefer += self._audio_track_rank(fmt, get_audio) * 1000
				fmt['preference'] = prefer
				sorted_fmt.append(fmt)
		return sorted(sorted_fmt, key=lambda k: k['preference'])

	def _extract_fmt_video_format(self, streaming_formats, player_id):
		""" Best video format url; a DASH video comes with its audio after SUBURI.
		A DASH video without audio is skipped (it would play silent), and a format
		which fails to decrypt does not hide the lower ones. """
		print('[YouTubeVideoUrl] Try fmt url')
		audio_url = None
		for fmt in self._sort_formats(PRIORITY_VIDEO_FORMAT, streaming_formats):
			itag = str(fmt.get('itag'))
			try:
				url = self._extract_url(fmt, player_id)
			except Exception as ex:
				print('[YouTubeVideoUrl] Format %s failed: %s' % (itag, ex))
				continue
			if not url:
				continue
			if self._is_video_only(fmt):
				if audio_url is None:
					audio_url = self._extract_dash_audio_format(streaming_formats, player_id)
				if not audio_url:
					print('[YouTubeVideoUrl] No audio for DASH format %s, skip it' % itag)
					continue
				url += SUBURI + audio_url
			print('[YouTubeVideoUrl] Found fmt url', itag)
			return url
		return ''

	def _extract_dash_audio_format(self, streaming_formats, player_id):
		""" If DASH MP4 video add also DASH MP4 audio track"""
		print('[YouTubeVideoUrl] Try fmt audio url')
		DASH_AUDIO_FORMATS = ('141', '140', '139', '258', '265', '325', '328', '233', '234')
		for fmt in self._sort_formats(DASH_AUDIO_FORMATS, streaming_formats, self._audio_language()):
			try:
				url = self._extract_url(fmt, player_id)
			except Exception as ex:
				print('[YouTubeVideoUrl] Audio format %s failed: %s' % (fmt.get('itag'), ex))
				continue
			if url:
				print('[YouTubeVideoUrl] Found fmt audio url')
				return url
		return ''

	def _extract_signature_timestamp(self):
		sts = None
		player_id = self._extract_player_info()
		if player_id:
			if player_id not in self._player_cache:
				self._load_player(player_id)
			m = search(r'(?:signatureTimestamp|sts)\s*:\s*(?P<sts>\d{5,})', self._player_cache[player_id])
			if m:
				sts = int(m.group('sts'))
			else:
				print('[YouTubeVideoUrl] No signature timestamp in the player')
		return sts, player_id

	def _extract_visitor_id(self, webpage):
		ytcfg = search(r'ytcfg\.set\s*\(\s*({.+?})\s*\)\s*;', webpage)
		if ytcfg:
			try:
				return self.try_get(loads(ytcfg.group(1)), ('INNERTUBE_CONTEXT', 'client', 'visitorData'))
			except ValueError:  # pragma: no cover
				pass
		print('[YouTubeVideoUrl] Failed to extract visitor id')

	def _extract_web_response(self, webpage):
		player_response = search(r'ytInitialPlayerResponse\s*=\s*({[^>]*})\s*;\s*(?:var\s+meta|</script|\n)', webpage)
		if player_response:
			try:
				return loads(player_response.group(1)), self._extract_player_info()
			except ValueError:  # pragma: no cover
				pass
		print('[YouTubeVideoUrl] Failed to extract web response')
		return None, None

	def _extract_player_response(self, video_id, yt_auth, client, lang, visitor_id=None):
		player_id = None
		url = 'https://www.youtube.com/youtubei/v1/player?prettyPrint=false'
		data = {
			'videoId': video_id,
			'playbackContext': {
				'contentPlaybackContext': {
					'html5Preference': 'HTML5_PREF_WANTS'
				}
			},
			'context': {
				'client': {
					'hl': lang if lang else 'en'
				}
			}
		}
		headers = {
			'content-type': 'application/json',
			'Origin': 'https://www.youtube.com',
			'X-YouTube-Client-Name': client
		}
		if yt_auth:
			headers['Authorization'] = yt_auth
		if client == 3:
			# Not the yt-dlp fingerprint (21.x, SDK 30, Android 11): YouTube shows
			# "Sign in to confirm you're not a bot" to that exact combination much sooner
			VERSION = '20.32.35'
			USER_AGENT = 'com.google.android.youtube/%s (Linux; U; Android 15) gzip' % VERSION
			CLIENT_CONTEXT = {
				'clientName': 'ANDROID',
				'androidSdkVersion': 35,
				'osName': 'Android',
				'osVersion': '15'
			}
			data['params'] = '2AMB'
		elif client == 5:
			VERSION = '20.03.02'
			USER_AGENT = 'com.google.ios.youtube/%s (iPhone16,2; U; CPU iOS 18_2_1 like Mac OS X;)' % VERSION
			CLIENT_CONTEXT = {
				'clientName': 'IOS',
				'deviceMake': 'Apple',
				'deviceModel': 'iPhone16,2',
				'osName': 'iPhone',
				'osVersion': '18.2.1.22C161'
			}
		elif client == 7:
			VERSION = '7.20250129.15.00'
			USER_AGENT = 'Mozilla/5.0 (ChromiumStylePlatform) Cobalt/Version,gzip(gfe)'
			CLIENT_CONTEXT = {'clientName': 'TVHTML5'}
		elif client == 101:
			# plain addresses without signature and the HLS manifest, like ANDROID
			VERSION = '1.02'
			USER_AGENT = USER_AGENT_VISIONOS
			CLIENT_CONTEXT = {
				'clientName': 'VISIONOS',
				'deviceMake': 'Apple',
				'deviceModel': 'RealityDevice17,1',
				'osName': 'visionOS',
				'osVersion': '26.5.23O471'
			}
			if visitor_id:
				CLIENT_CONTEXT['visitorData'] = visitor_id
		elif client == 56:
			VERSION = '1.20241201.00.00'
			USER_AGENT = USER_AGENT_WEB
			CLIENT_CONTEXT = {'clientName': 'WEB_EMBEDDED_PLAYER'}
		else:
			VERSION = '2.0'
			USER_AGENT = USER_AGENT_WEB
			CLIENT_CONTEXT = {'clientName': 'TVHTML5_SIMPLY_EMBEDDED_PLAYER'}
			data['context']['thirdParty'] = {'embedUrl': 'https://www.youtube.com/'}
		data['context']['client']['clientVersion'] = VERSION
		data['context']['client'].update(CLIENT_CONTEXT)
		if USER_AGENT:
			data['context']['client']['userAgent'] = USER_AGENT
			headers['User-Agent'] = USER_AGENT
		if client in (7, 56, 85):
			sts, player_id = self._extract_signature_timestamp()
			if sts:
				data['playbackContext']['contentPlaybackContext']['signatureTimestamp'] = sts
		if client in (5, 7, 101):
			headers['X-Goog-Visitor-Id'] = visitor_id or ''
		headers['X-YouTube-Client-Version'] = VERSION
		try:
			return loads(self._download_webpage(url, data, headers)), player_id
		except ValueError:  # pragma: no cover
			print('[YouTubeVideoUrl] Failed to parse JSON')
			return None, None

	@staticmethod
	def _is_bot_check(player_response):
		""" "Sign in to confirm you're not a bot": LOGIN_REQUIRED like the age gate,
		but without its desktopLegacyAgeGateReason. The reason is in the search
		language, the word bot is in it in nearly all of them. """
		status = player_response.get('playabilityStatus') or {}
		if status.get('status') != 'LOGIN_REQUIRED' or 'desktopLegacyAgeGateReason' in status:
			return False
		reason = (status.get('reason') or '').lower()
		return 'bot' in reason or u'\u0431\u043e\u0442' in reason

	def _check_bot(self, player_response, refusal=None):
		if player_response and self._is_bot_check(player_response):
			# The remaining clients and the watch page get the same answer from this IP,
			# more requests only make the block last longer
			print('[YouTubeVideoUrl] YouTube asks to confirm this is not a bot')
			raise RuntimeError((refusal or player_response['playabilityStatus']).get('reason'))

	def _is_refused(self, player_response, video_id):
		""" No usable answer. Not the age gate, it has its own clients, and not a
		live broadcast which has not started. """
		status = player_response.get('playabilityStatus') or {}
		if 'desktopLegacyAgeGateReason' in status:
			return False
		return (
			status.get('status') not in ('OK', 'LIVE_STREAM_OFFLINE') or
			video_id != self.try_get(player_response, ('videoDetails', 'videoId'))
		)

	def _extract_visionos_response(self, video_id, lang):
		""" The second try when ANDROID is refused, None when it fails too. Without
		the visitor id of a YouTube page this client mostly gets the bot check. """
		print('[YouTubeVideoUrl] Try visionos client')
		try:
			if not self._visitor_id:
				self._visitor_id = self._extract_visitor_id(self._download_webpage(
					'https://www.youtube.com/watch?v=%s&bpctr=9999999999&has_verified=1' % video_id))
			player_response = self._extract_player_response(video_id, None, 101, lang, self._visitor_id)[0] or {}
		except Exception as ex:
			# the error of the first client is the one to show
			print('[YouTubeVideoUrl] VISIONOS client failed: %r' % ex)
			player_response = {}
		if player_response.get('streamingData') and not self._is_refused(player_response, video_id):
			return player_response
		print('[YouTubeVideoUrl] VISIONOS client refused: %r' % self.try_get(player_response, ('playabilityStatus', 'reason')))
		self._visitor_id = None  # the next video reads a new one

	def _real_extract(self, video_id, yt_auth):
		DASHMP4_FORMAT = (
			'133', '134', '135', '136', '137', '138', '160',
			'212', '229', '230', '231', '232', '248', '264',
			'271', '272', '266', '269', '270', '298', '299',
			'303', '313', '315', '308'
		)
		url = ''
		lang = config.plugins.YouTube.searchLanguage.value

		if config.plugins.YouTube.useDashMP4.value:
			self.use_dash_mp4 = ()
		else:
			print('[YouTubeVideoUrl] skip DASH MP4 format')
			self.use_dash_mp4 = DASHMP4_FORMAT

		try:
			player_response, player_id = self._extract_player_response(video_id, None, 3, lang)
		except RuntimeError as ex:
			# e.g. Forbidden for the ANDROID client: the other clients may answer
			print('[YouTubeVideoUrl] ANDROID client failed:', ex)
			player_response, player_id = None, None
		player_response = player_response or {}  # no answer: the fallbacks below
		refusal = None
		if self._is_refused(player_response, video_id):
			# The first reason is the real one, the later clients also
			# answer "The page needs to be reloaded" whatever the cause is
			if self.try_get(player_response, ('playabilityStatus', 'reason')):
				refusal = player_response['playabilityStatus']
			print('[YouTubeVideoUrl] ANDROID client refused: %r' % (refusal or {}).get('reason'))
			player_response = self._extract_visionos_response(video_id, lang) or player_response
		self._check_bot(player_response)

		is_live = self.try_get(player_response, ('videoDetails', 'isLive'))

		if self.try_get(player_response, ('videoDetails', 'videoId')) != video_id:
			webpage = self._download_webpage('https://www.youtube.com/watch?v=%s&bpctr=9999999999&has_verified=1' % video_id)
			if not webpage:
				raise RuntimeError('Webpage not found!')
			visitor_id = self._extract_visitor_id(webpage)

			if not is_live:
				print('[YouTubeVideoUrl] Got wrong player response, try mweb response')
				player_response, player_id = self._extract_player_response(video_id, None, 7, lang, visitor_id)
			else:
				if self.use_dash_mp4:
					print('[YouTubeVideoUrl] Got wrong player response, try for live web response')
					player_response, player_id = self._extract_web_response(webpage)
				else:
					print('[YouTubeVideoUrl] Got wrong player response, try for live ios client')
					player_response, player_id = self._extract_player_response(video_id, None, 5, lang, visitor_id)
			if not player_response:
				raise RuntimeError('Player response not found!')
			self._check_bot(player_response, refusal)

		if self.try_get(player_response, ('playabilityStatus', 'status')) == 'LOGIN_REQUIRED':
			print('[YouTubeVideoUrl] Age gate content, try web embedded client')
			player_response, player_id = self._extract_player_response(video_id, None, 56, lang)
			if not player_response or self.try_get(player_response, ('playabilityStatus', 'status')) != 'OK':
				print('[YouTubeVideoUrl] Player response is not usable, try authorized tv embedded client')
				player_response, player_id = self._extract_player_response(video_id, yt_auth, 85, lang)
			if not player_response:
				raise RuntimeError('Age gate content player response not found!')
			self._check_bot(player_response)

		streaming_data = player_response.get('streamingData', {})
		streaming_formats = streaming_data.get('formats', [])

		# If priority format changed in config, recreate priority list
		if not PRIORITY_VIDEO_FORMAT or PRIORITY_VIDEO_FORMAT[0] != config.plugins.YouTube.maxResolution.value:
			create_priority_formats()

		if not is_live:
			streaming_formats.extend(streaming_data.get('adaptiveFormats', []))
			url = self._extract_fmt_video_format(streaming_formats, player_id)

		if not url:
			print('[YouTubeVideoUrl] Try manifest url')
			hls_manifest_url = streaming_data.get('hlsManifestUrl')
			if hls_manifest_url:
				variants = self._extract_from_m3u8(hls_manifest_url)
				if variants:
					url = variants[0].get('url')
					print('[YouTubeVideoUrl] Found manifest url')

		if not url:
			playability_status = refusal or player_response.get('playabilityStatus', {})
			reason = playability_status.get('reason')
			if reason:
				subreason = playability_status.get('messages')
				if subreason:
					if isinstance(subreason, list):
						subreason = subreason[0]
					reason += '\n%s' % subreason
			raise RuntimeError(reason or 'No supported formats found in video info!')

		return str(url)

	def extract(self, video_id, yt_auth=None):
		try:
			return self._real_extract(video_id, yt_auth)
		except Exception as ex:
			error_message = ex.args[0] if ex.args and ex.args[0] else 'No supported formats found in video info!'
		if not isinstance(error_message, str):
			try:
				# python 2: the reason comes as unicode in the search language,
				# the GUI puts it into its utf-8 texts
				error_message = error_message.encode('utf-8')
			except AttributeError:
				error_message = str(error_message)
		raise RuntimeError(error_message)

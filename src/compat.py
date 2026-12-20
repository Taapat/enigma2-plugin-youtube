from __future__ import print_function

from sys import version_info
from threading import Thread

try:
	import ssl
	# Only a fallback after CERTIFICATE_VERIFY_FAILED (urlopen_checked): many
	# receiver images have no CA bundle; every request first checks the certificate
	_unverified_context = ssl._create_unverified_context()  # NOSONAR
except (ImportError, AttributeError):  # python < 2.7.9
	ssl = None
	_unverified_context = None


if version_info[0] == 2:
	# Python 2
	compat_str, compat_basestring, compat_chr = (unicode, basestring, unichr)
	compat_integer_types = (int, long)
	compat_numeric_types = (int, float, long, complex)

	from re import compile
	from urllib import _hextochr

	from itertools import izip_longest as compat_zip_longest
	from urllib import urlencode as compat_urlencode
	from urllib import quote as compat_quote
	from urllib2 import urlopen
	from urllib2 import Request as compat_Request
	from urllib2 import HTTPError as compat_HTTPError
	from urllib2 import URLError as compat_URLError

	def _unquote_to_bytes(string):
		if not string:
			return b''
		if isinstance(string, unicode):
			string = string.encode('utf-8')
		bits = string.split(b'%')
		if len(bits) == 1:
			return string
		res = [bits[0]]
		for item in bits[1:]:
			try:
				res.append(_hextochr[item[:2]])
				res.append(item[2:])
			except KeyError:
				res.append(b'%')
				res.append(item)
		return b''.join(res)

	def _unquote(string):
		if '%' not in string:
			return string
		bits = compile(r'([\x00-\x7f]+)').split(string)
		res = [bits[0]]
		for i in range(1, len(bits), 2):
			res.append(_unquote_to_bytes(bits[i]).decode('utf-8', 'replace'))
			res.append(bits[i + 1])
		return ''.join(res)

	def _parse_qsl(qs):
		pairs = [s2 for s1 in qs.split('&') for s2 in s1.split(';')]
		r = []
		for name_value in pairs:
			if not name_value:
				continue
			nv = name_value.split('=', 1)
			if len(nv) == 2 and len(nv[1]):
				name = unicode(_unquote(nv[0].replace('+', ' ')))
				value = unicode(_unquote(nv[1].replace('+', ' ')))
				r.append((name, value))
		return r

	def compat_parse_qs(qs):
		"""
		Correct parse_qs implementation from cpython 3's stdlib.
		Python 2's version is apparently totally broken.
		"""
		parsed_result = {}
		pairs = _parse_qsl(qs)
		for name, value in pairs:
			if name in parsed_result:
				parsed_result[name].append(value)
			else:
				parsed_result[name] = [value]
		return parsed_result

else:
	# Python 3
	compat_str, compat_basestring, compat_chr = (str, (str, bytes), chr)
	compat_integer_types = (int, )
	compat_numeric_types = (int, float, complex)

	from itertools import zip_longest as compat_zip_longest
	from urllib.parse import urlencode as compat_urlencode
	from urllib.parse import quote as compat_quote
	from urllib.parse import parse_qs as compat_parse_qs
	from urllib.request import urlopen
	from urllib.request import Request as compat_Request
	from urllib.error import HTTPError as compat_HTTPError
	from urllib.error import URLError as compat_URLError


if version_info >= (3, 4):
	from collections import ChainMap as compat_chain_map
else:
	from collections import MutableMapping

	class compat_chain_map(MutableMapping):
		def __init__(self, *maps):
			self.maps = list(maps) or [{}]

		def __getitem__(self, k):
			for m in self.maps:
				if k in m:
					return m[k]
			raise KeyError(k)

		def __contains__(self, k):
			return any((k in m) for m in self.maps)

		def __delitem__(self, k):
			raise NotImplementedError('Deleting is not supported')

		def __iter__(self):
			d = {}
			for m in reversed(self.maps):
				d.update(dict.fromkeys(m))
			return iter(d)

		def __len__(self):
			return len(set().union(*self.maps))

		def new_child(self, m=None, **kwargs):
			m = m or {}
			m.update(kwargs)
			return self.__class__(m, *self.maps)


try:
	from future_builtins import map as compat_map
except ImportError:
	try:
		from itertools import imap as compat_map
	except ImportError:
		compat_map = map


compat_int = compat_integer_types[-1]

SUBURI = '&suburi='


# False after the first certificate error: the box has no (current) CA
# certificates, the requests of this plugin go unchecked from then on
_check_certificates = [True]


def is_certificate_error(e):
	reason = getattr(e, 'reason', e)
	return ssl is not None and isinstance(reason, ssl.SSLError) and \
		'CERTIFICATE_VERIFY_FAILED' in str(reason)


def urlopen_checked(url, timeout=5):
	"""
	urlopen with certificate check. A box without CA certificates gets the
	answer unchecked, for this plugin only: the check of other plugins and of
	the image stays as it is.
	"""
	if _check_certificates[0] or _unverified_context is None:
		try:
			return urlopen(url, timeout=timeout)
		except compat_URLError as e:
			if _unverified_context is None or not is_certificate_error(e):
				raise
			print('[YouTube] Certificate check failed, no CA certificates on the box?', e)
			_check_certificates[0] = False
	return urlopen(url, timeout=timeout, context=_unverified_context)


def compat_urlopen(url, timeout=5):
	"""
	Urlopen in thread to enforce a timeout on the function call.
	Timeout in urlopen only affects how long Python waits before
	an exception is raised if the server has not issued a response.
	It does not enforce a time limit on the entire function call.
	The result is kept per call: several threads can use it at once.
	"""
	result = {}

	def open_url():
		try:
			result['response'] = urlopen_checked(url, timeout)
		except Exception as e:
			result['error'] = e

	t = Thread(target=open_url)
	t.daemon = True
	t.start()
	t.join(timeout + 1)
	if 'error' in result:
		raise result['error']
	if 'response' not in result:
		raise compat_URLError('timed out')
	return result['response']


def compat_urlretrieve(url, filename, timeout=5):
	""" Save url to filename, with a time limit """
	response = compat_urlopen(url, timeout)
	try:
		data = response.read()
	finally:
		response.close()
	with open(filename, 'wb') as f:
		f.write(data)

# -*- coding: UTF-8 -*-
from __future__ import print_function

from json import loads
from os import path
from time import time

from .compat import compat_HTTPError
from .compat import compat_urlencode
from .compat import compat_urlopen
from .compat import compat_Request


def get_key(x):
	p = 3
	while True:
		if p > len(x):
			break
		pl = len(str(p))
		x = x[:p] + x[p + pl:]
		p += 12 - pl
	x = x.replace('w_OizD', 'a')
	x = x.replace('Xhi_Lo', 'A')
	return x


API_KEY = get_key('Xhi3_LoIzw_OizD15SyCxlIUY-027MEVDgo8O1l39JcjHUCd_Xh51i_Lo7mByoM63')
CLIENT_ID = get_key('4113447027255-v15bgs05u1o3m278mpjs2vcd0394w_OizDfrg5160drbw_Oiz63D.w_OizDpp75s.googleus87ercontent.99com')
CLIENT_SECRET = get_key('Zf93pqd2rxgY2ro159rK20BMxif27')

DEVICE_CODE_URL = 'https://oauth2.googleapis.com/device/code'
TOKEN_URL = 'https://oauth2.googleapis.com/token'


def read_key_file(lines):
	"""
	Own keys from the lines of /etc/enigma2/YouTube.key: NAME=value, the
	value may be quoted, GET_ marks an obfuscated value, # starts a comment
	"""
	keys = {}
	for line in lines:
		name, sep, value = line.partition('=')
		name = name.strip()
		if not sep or name.startswith('#'):
			continue
		value = value.split('#', 1)[0].strip()
		if len(value) > 1 and value[0] == value[-1] and value[0] in '"\'':
			value = value[1:-1].strip()
		if value.startswith('GET_'):
			value = get_key(value[4:])
		if name in ('API_KEY', 'YOUTUBE_API_CLIENT_ID', 'YOUTUBE_API_CLIENT_SECRET', 'CLIENT_ID', 'CLIENT_SECRET') and value:
			keys[name.replace('YOUTUBE_API_', '')] = value
	return keys


if path.exists('/etc/enigma2/YouTube.key'):  # pragma: no cover
	try:
		with open('/etc/enigma2/YouTube.key') as key_file:
			_keys = read_key_file(key_file.readlines())
		API_KEY = _keys.get('API_KEY', API_KEY)
		CLIENT_ID = _keys.get('CLIENT_ID', CLIENT_ID)
		CLIENT_SECRET = _keys.get('CLIENT_SECRET', CLIENT_SECRET)
	except Exception as e:
		print('[OAuth] Error in read YouTube.key', e)


class OAuth(object):
	def __init__(self):
		self.device_code = ''
		self.retry_interval = 5
		self.expires_at = 0

	def get_oauth_response(self, url, data):
		""" The JSON answer, also of an error (with 'error'); {} without one """
		data = compat_urlencode(data).encode()
		headers = {'Content-type': 'application/x-www-form-urlencoded'}
		request = compat_Request(url, data=data, headers=headers)
		request.get_method = lambda: 'POST'
		try:
			response = compat_urlopen(request, timeout=5)
		except compat_HTTPError as e:
			# Google answers "authorization pending", "access denied" and the
			# like with 400/428 and the reason in the body
			try:
				res = loads(e.read().decode('utf-8'))
			except Exception:
				res = {}
			finally:
				e.close()
			print('[OAuth] Error in auth response', e, res.get('error'))
			return res if isinstance(res, dict) else {}
		except Exception as e:
			print('[OAuth] Error in auth response', e)
			return {}
		try:
			return loads(response.read().decode('utf-8'))
		except ValueError as e:
			print('[OAuth] Error in auth response', e)
			return {}
		finally:
			response.close()

	def get_user_code(self):  # pragma: no cover
		data = {
			'client_id': CLIENT_ID,
			'scope': 'https://www.googleapis.com/auth/youtube'
		}
		res = self.get_oauth_response(DEVICE_CODE_URL, data)
		self.device_code = res.get('device_code', '')
		self.retry_interval = int(res.get('interval', 5))
		self.expires_at = time() + int(res.get('expires_in', 1800))
		return str(res.get('verification_url', '')), str(res.get('user_code', ''))

	def get_new_token(self):  # pragma: no cover
		"""
		(refresh token, 0) when the user entered the code, (None, seconds to
		the next try) while waiting, (None, 0) when the code was denied or
		expired: then stop asking
		"""
		if not self.device_code or time() > self.expires_at:
			return None, 0
		data = {
			'client_id': CLIENT_ID,
			'client_secret': CLIENT_SECRET,
			'device_code': self.device_code,
			'grant_type': 'urn:ietf:params:oauth:grant-type:device_code'
		}
		res = self.get_oauth_response(TOKEN_URL, data)
		if 'access_token' in res and 'refresh_token' in res:
			return res['refresh_token'], 0
		error = res.get('error')
		if error == 'slow_down':
			self.retry_interval += 5
		elif error in ('access_denied', 'expired_token', 'invalid_grant', 'invalid_client'):
			print('[OAuth] Stop waiting for the code:', error)
			return None, 0
		return None, self.retry_interval

	def get_access_token(self, refresh_token):
		""" (access token, token type, seconds it is valid) """
		data = {
			'client_id': CLIENT_ID,
			'client_secret': CLIENT_SECRET,
			'refresh_token': refresh_token,
			'grant_type': 'refresh_token'
		}
		res = self.get_oauth_response(TOKEN_URL, data)
		return res.get('access_token'), res.get('token_type'), int(res.get('expires_in', 3600))

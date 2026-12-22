from __future__ import print_function

from json import dumps, loads
from socket import error
from time import time

from .compat import compat_quote
from .compat import compat_urlopen
from .compat import compat_Request
from .compat import compat_HTTPError
from .compat import compat_URLError
from .OAuth import OAuth, API_KEY


API_URL = 'https://www.googleapis.com/youtube/v3/'


class YouTubeApi(object):
	def __init__(self, refresh_token):
		self.refresh_token = refresh_token
		self.access_token = None
		self.token_type = None
		self.expires_at = 0
		if self.refresh_token:
			self.renew_access_token()

	def renew_access_token(self):
		self.access_token, self.token_type, expires_in = OAuth().get_access_token(self.refresh_token)
		self.expires_at = time() + expires_in - 60

	def is_auth(self):
		return bool(self.access_token)

	def get_yt_auth(self):
		""" Authorization for the player requests, renewed when it expired """
		if self.access_token and time() > self.expires_at:
			self.renew_access_token()
		if self.token_type and self.access_token:
			return '%s %s' % (self.token_type, self.access_token)

	def build_request(self, url, method='GET', data=None, header=None):
		"""
		Request for the YouTube Data API. The access token goes into the
		header only (not into the url, it would end in logs), and the request
		is built again after a token renewal.
		"""
		headers = {}
		if self.access_token:
			headers['Authorization'] = 'Bearer %s' % self.access_token
		if header:
			headers.update(header)
		request = compat_Request('%s%s&key=%s&prettyPrint=false' % (API_URL, url, API_KEY),
				data=data, headers=headers)
		request.get_method = lambda: method
		return request

	def try_response(self, build, renew=True):
		""" (data of the answer, status code); build() returns the request """
		data = b''
		status_code = 'Unknown'
		try:
			response = compat_urlopen(build(), timeout=5)
			try:
				status_code = response.getcode()
				data = response.read()
			finally:
				response.close()
		except compat_HTTPError as e:
			status_code = e.getcode()
			try:  # the reason, e.g. quotaExceeded, keyInvalid
				reason = e.read()[:300]
			except Exception:
				reason = ''
			finally:
				e.close()
			print('[YouTubeApi] HTTP Error in get response', e, reason)
		except (compat_URLError, error) as e:
			print('[YouTubeApi] URL Error in get response', e)
		except Exception as e:
			print('[YouTubeApi] Error in get response', e)
		if status_code == 401 and self.access_token and renew:
			print('[YouTubeApi] Unauthorized get response, try get new access token')
			self.renew_access_token()
			if self.access_token:
				return self.try_response(build, False)
		return data, status_code

	def get_response(self, url, max_results, page_token):
		url = '{}{}{}'.format(
				url,
				max_results and '&maxResults=%s' % max_results,
				page_token and '&pageToken=%s' % page_token)
		data, status_code = self.try_response(lambda: self.build_request(url))
		if data and status_code == 200:
			try:
				return loads(data.decode('utf-8'))
			except ValueError as e:
				print('[YouTubeApi] Error in load response', e)
		return {}

	def get_aut_response(self, method, url, data, header, status):
		if not self.access_token:
			return None
		if data:
			data = dumps(data).encode('utf8')
		_, status_code = self.try_response(lambda: self.build_request(url, method, data, header))
		if status_code == status:
			return True
		else:
			print('[YouTubeApi] aut response status code', status_code)

	def subscriptions_list(self, max_results, page_token, subscript_order):
		url = 'subscriptions?part=snippet&mine=true&order={}'.format(subscript_order)
		return self.get_response(url, max_results, page_token)

	def playlists_list(self, max_results, page_token):
		url = 'playlists?part=snippet&mine=true'
		return self.get_response(url, max_results, page_token)

	def channels_list(self, max_results, page_token):
		url = 'channels?part=contentDetails&mine=true'
		return self.get_response(url, max_results, page_token)

	def search_list_full(self, safe_search, order, part, q, s_type,
			max_results, page_token, **kwargs):

		q = compat_quote(q)

		url = 'search?{}safeSearch={}{}{}{}&order={}&part={}&q={}&type={}{}{}'.format(
				kwargs.get('video_embeddable', '') and 'videoEmbeddable=%s&' % kwargs['video_embeddable'],
				safe_search,
				kwargs.get('event_type', '') and '&eventType=%s' % kwargs['event_type'],
				kwargs.get('video_type', '') and '&videoType=%s' % kwargs['video_type'],
				kwargs.get('video_definition', '') and '&videoDefinition=%s' % kwargs['video_definition'],
				order, part.replace(',', '%2C'), q, s_type,
				kwargs.get('relevance_language', '') and '&relevanceLanguage=%s' % kwargs['relevance_language'],
				kwargs.get('region_code', '') and '&regionCode=%s' % kwargs['region_code'])
		return self.get_response(url, max_results, page_token)

	def search_list(self, order, part, channel_id, max_results, page_token):
		# videos only: the channel itself and its playlists left empty pages
		url = 'search?part={}&order={}&channelId={}&type=video'.format(
				part.replace(',', '%2C'), order, channel_id)
		return self.get_response(url, max_results, page_token)

	def videos_list(self, v_id):
		url = 'videos?part=id%2Csnippet%2Cstatistics%2CcontentDetails&id={}'.format(
				v_id.replace(',', '%2C'))
		return self.get_response(url, '', '')

	def playlist_items_list(self, order, max_results, playlist_id, page_token):
		url = 'playlistItems?part=snippet&order={}&playlistId={}'.format(
				order, playlist_id)
		return self.get_response(url, max_results, page_token)

	def subscriptions_insert(self, channel_id):
		method = 'POST'
		url = 'subscriptions?part=snippet'
		data = {'kind': 'youtube#subscription',
				'snippet': {
					'resourceId': {
						'kind': 'youtube#channel',
						'channelId': channel_id}}}
		header = {'content-type': 'application/json'}
		status = 200
		return self.get_aut_response(method, url, data, header, status)

	def subscriptions_delete(self, subscription_id):
		method = 'DELETE'
		url = 'subscriptions?id=%s' % subscription_id
		status = 204
		return self.get_aut_response(method, url, None, None, status)

	def videos_rate(self, video_id, rating):
		method = 'POST'
		url = 'videos/rate?id={}&rating={}'.format(video_id, rating)
		header = {'content-length': '0'}
		status = 204
		return self.get_aut_response(method, url, None, header, status)

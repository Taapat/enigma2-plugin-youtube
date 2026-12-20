# -*- coding: utf-8 -*-

from __future__ import print_function

import io
import os
import tempfile
from ast import literal_eval
from copy import copy
from re import match
from threading import Thread

from enigma import eServiceReference, eTimer, iPlayableService
from Components.ActionMap import ActionMap
from Components.config import config, configfile, ConfigDirectory, ConfigSelection, \
	ConfigSet, ConfigSubDict, ConfigSubsection, ConfigText, ConfigYesNo
from Components.ConfigList import ConfigListScreen
from Components.Converter.TemplatedMultiContent import TemplatedMultiContent
from Components.Label import Label
from Components.Language import language
from Components.Pixmap import Pixmap
from Components.PluginComponent import plugins
from Components.ScrollLabel import ScrollLabel
from Components.ServiceEventTracker import ServiceEventTracker
from Components.Sources.List import List
from Components.Sources.StaticText import StaticText
from Components.Task import job_manager
from Plugins.Plugin import PluginDescriptor
from Screens.ChoiceBox import ChoiceBox
from Screens.InfoBar import InfoBar, MoviePlayer
from Screens.MessageBox import MessageBox
from Screens.Screen import Screen
from Tools.BoundFunction import boundFunction
from Tools.Directories import resolveFilename, SCOPE_CONFIG, SCOPE_HDD, SCOPE_PLUGINS
from Tools.LoadPixmap import LoadPixmap
from twisted.internet import reactor

from .compat import compat_urlretrieve
from .compat import SUBURI
from .YouTubeFavorites import YouTubeFavorites, channel_id, uploads_id

from . import _, screenwidth, svg_skin
from . import ngettext


ERROR_WARNING = _('There was an error!')
STREAMLINKSRV = '/usr/sbin/streamlinksrv'
BOUQUET_FILE = 'userbouquet.youtube.tv'
YT_TITLE = _('What do you want to do?')
RESUME_POSITIONS = 10  # videos with a remembered playback position
RESUME_END = 30 * 90000  # no resume this close to the end of a video

# Errors of YouTubeVideoUrl, listed here for the translation
EXTRACT_ERRORS = (
	_('Player response not found!'),
	_('Webpage not found!'),
	_('Age gate content player response not found!'),
	_('No supported formats found in video info!'),
	_('Video url not found!'),
)


try:
	from Tools.CountryCodes import ISO3166
except ImportError:
	# Workaround if CountryCodes not exist (BH, VTI)
	ISO3166 = [(x[1][0], x[1][2]) for x in language.getLanguageList() if x[1][2] != 'EN']


def default_language():
	lang = language.getLanguage().split('_')
	if len(lang) > 1:
		if lang[1] == 'EN':
			lang[1] = ''
		return lang
	return ['', '']


config.plugins.YouTube = ConfigSubsection()
config.plugins.YouTube.saveHistory = ConfigYesNo(default=True)
config.plugins.YouTube.searchHistorySize = ConfigSelection(default='40', choices=[
	('20', '20'), ('40', '40'), ('100', '100'), ('200', '200')])
config.plugins.YouTube.searchResult = ConfigSelection(default='24',
	choices=[('4', '4'),
		('8', '8'),
		('16', '16'),
		('24', '24'),
		('50', '50')])
config.plugins.YouTube.searchRegion = ConfigSelection(
	default=default_language()[1],
	choices=[('', _('All'))] + [(x[1], x[0]) for x in ISO3166])
config.plugins.YouTube.searchLanguage = ConfigSelection(
	default=default_language()[0],
	choices=[('', _('All'))] + [(x[1][1], x[1][0]) for x in language.getLanguageList()])
config.plugins.YouTube.searchOrder = ConfigSelection(default='relevance',
	choices=[('relevance', _('Relevance')),
		('date', _('Created date')),
		('rating', _('Rating')),
		('title', _('Title')),
		('viewCount', _('View count'))])
config.plugins.YouTube.subscriptOrder = ConfigSelection(default='relevance',
	choices=[('relevance', _('By relevance')),
		('unread', _('By activity')),
		('alphabetical', _('Alphabetically'))])
config.plugins.YouTube.safeSearch = ConfigSelection(default='moderate', choices=[
	('moderate', _('Moderate')), ('none', _('No')), ('strict', _('Yes'))])
config.plugins.YouTube.maxResolution = ConfigSelection(default='22', choices=[
	('38', '4096x3072'), ('37', '1920x1080'), ('22', '1280x720'), ('35', '854x480'),
	('18', '640x360'), ('5', '400x240'), ('17', '176x144')])
config.plugins.YouTube.audioLanguage = ConfigSelection(default='original', choices=[
	('original', _('Original')), ('search', _('Search language'))])
config.plugins.YouTube.onMovieEof = ConfigSelection(default='quit', choices=[
	('quit', _('Return to list')), ('ask', _('Ask user')),
	('playnext', _('Play next')), ('repeat', _('Repeat')),
	('playprev', _('Play previous'))])
config.plugins.YouTube.onMovieStop = ConfigSelection(default='ask', choices=[
	('ask', _('Ask user')), ('quit', _('Return to list'))])
config.plugins.YouTube.sponsorBlock = ConfigYesNo(default=False)
config.plugins.YouTube.login = ConfigYesNo(default=False)
config.plugins.YouTube.downloadDir = ConfigDirectory(default=resolveFilename(SCOPE_HDD))
config.plugins.YouTube.useDashMP4 = ConfigYesNo(default=True)
config.plugins.YouTube.channelVideos = ConfigSelection(default='all', choices=[
	('all', _('Videos and Shorts')), ('videos', _('Videos only')), ('shorts', _('Shorts only'))])
config.plugins.YouTube.mergeFiles = ConfigYesNo(default=False)
config.plugins.YouTube.mergeFormat = ConfigSelection(default='mkv', choices=[
	('mkv', 'MKV'), ('mp4', 'MP4'), ('ts', 'TS')])
config.plugins.YouTube.player = ConfigSelection(default='auto', choices=[
	('auto', _('Automatic')), ('4097', _('Default')), ('5002', _('Exteplayer')), ('5001', _('Gstplayer'))])

# One history for each entry of the search list (createSearchList)
config.plugins.YouTube.searchHistoryDict = ConfigSubDict()
config.plugins.YouTube.searchHistoryDict['Searchvideo'] = ConfigSet(choices=[])
config.plugins.YouTube.searchHistoryDict['Searchchannel'] = ConfigSet(choices=[])
config.plugins.YouTube.searchHistoryDict['Searchplaylist'] = ConfigSet(choices=[])
config.plugins.YouTube.searchHistoryDict['Searchbroadcasts'] = ConfigSet(choices=[])

config.plugins.YouTube.refreshToken = ConfigText()
config.plugins.YouTube.lastPosition = ConfigText(default='[]')


def download_dir():
	""" The download directory; old settings kept it as "['/path/']" """
	directory = config.plugins.YouTube.downloadDir.value
	if directory.startswith("['") and directory.endswith("']"):
		directory = directory[2:-2]
	return directory


_temp_dir = []


def temp_dir():
	""" Own directory for downloaded images: only this user can write in
	it, nobody can put a file or link there in place of a thumbnail """
	if not _temp_dir or not os.path.isdir(_temp_dir[0]):
		_temp_dir[:] = [tempfile.mkdtemp(prefix='youtube-')]
	return _temp_dir[0]


def is_temp_file(image):
	return bool(_temp_dir) and image.startswith(_temp_dir[0] + os.sep)


def has_serviceapp():
	""" ServiceApp brings the exteplayer3 and gstplayer services """
	return any('ServiceApp' in p.path for p in plugins.getPlugins(where=PluginDescriptor.WHERE_MENU))


def has_ffmpeg():
	""" FFmpeg to merge downloads, often installed with the image already """
	return any(os.access(os.path.join(directory, 'ffmpeg'), os.X_OK)
		for directory in os.environ.get('PATH', '/usr/bin').split(os.pathsep))


def service_type(video_url):
	""" Player for a video url. Automatic: DASH (video and audio from two urls)
	on exteplayer3, which can seek in it, everything else on the default player """
	player = config.plugins.YouTube.player.value
	if player != 'auto':
		return int(player)
	if SUBURI in video_url and os.path.exists('/usr/bin/exteplayer3') and has_serviceapp():
		return 5002
	return 4097


def load_positions():
	""" Remembered playback positions: [video id, position, ...] """
	try:
		positions = list(literal_eval(config.plugins.YouTube.lastPosition.value))
	except Exception:
		print('[YouTubePlayer] wrong last position config settings!')
		positions = []
	if len(positions) % 2:
		positions = []
	return positions


def save_positions(positions):
	config.plugins.YouTube.lastPosition.value = str(positions[-2 * RESUME_POSITIONS:])
	config.plugins.YouTube.lastPosition.save()


def make_entry(ytid, title, thumbnail_url=''):
	""" A list entry without video data """
	return (ytid,  # Id
		thumbnail_url,  # Thumbnail url
		None,  # Thumbnail
		title,  # Title
		'',  # Views
		'',  # Duration
		None,  # Video url
		None,  # Description
		None,  # Likes
		'',  # Big thumbnail url
		None,  # Channel Id
		'')  # Published


def recent_entry():
	return make_entry('recent_subscr', _('Recent'))


FLAGS = ', flags=BT_SCALE'
try:
	TemplatedMultiContent('{"template": \
					[MultiContentEntryPixmapAlphaTest(flags=BT_SCALE)], \
			"fonts": [gFont("Regular",20)], \
			"itemHeight": 72}')
except (NameError, TypeError):
	# If MultiContent not support flags (BH, VTI)
	FLAGS = ''


class YouTubePlayer(MoviePlayer):
	def __init__(self, session, service, current):
		MoviePlayer.__init__(self, session, service)
		self.skinName = ['YouTubeMoviePlayer', 'MoviePlayer']
		self.current = current
		self.service_type = service.type
		ServiceEventTracker(screen=self, eventmap={
				iPlayableService.evStart: self.__serviceStart,
				iPlayableService.evVideoSizeChanged: self.__serviceStart})  # On exteplayer evStart not working
		self.servicelist = InfoBar.instance and InfoBar.instance.servicelist
		self.started = False
		self.is_live = current[5] == _('Live broadcast')
		self.seekPosition = 0
		# Read once here: the position of this video is taken out, it is
		# saved again when the user stops the video before its end
		self.lastPosition = load_positions()
		if current[0] in self.lastPosition[::2]:
			idx = self.lastPosition[::2].index(current[0]) * 2
			self.seekPosition = self.lastPosition[idx + 1]
			del self.lastPosition[idx:idx + 2]
			save_positions(self.lastPosition)
		self.skip_segments = None  # None until SponsorBlock answered
		self.skipped_segments = []
		self.skipTimer = eTimer()
		self.skipTimer.timeout.callback.append(self.skipTimerCheck)
		self.onClose.append(self.skipTimer.stop)

	def __serviceStart(self):
		if not self.started:
			self.started = True
			if self.seekPosition and (SUBURI not in self.current[6] or self.service_type == 5002):
				self.session.openWithCallback(self.messageBoxCallback, MessageBox,
						text=_('Resume playback from the previous position?'), timeout=5)
			if config.plugins.YouTube.sponsorBlock.value and not self.is_live:
				thread = Thread(target=self.loadSkipSegments)
				thread.daemon = True
				thread.start()
				self.skipTimer.start(1000, False)

	def loadSkipSegments(self):
		from .SponsorBlock import get_segments
		segments = get_segments(self.current[0])
		print('[YouTubePlayer] SponsorBlock segments', segments)
		self.skip_segments = segments

	def skipTimerCheck(self):
		""" Jump over a SponsorBlock segment once; seeking back into it later plays it """
		if self.skip_segments is None:
			return  # not loaded yet
		if len(self.skipped_segments) >= len(self.skip_segments):
			self.skipTimer.stop()  # no segments, or all of them skipped
			return
		service = self.session.nav.getCurrentService()
		seek = service and service.seek()
		position = seek and seek.getPlayPosition()
		if not position or position[0]:
			return
		now = position[1] / 90000.0
		for segment in self.skip_segments:
			if segment[0] <= now < segment[1] - 1 and segment not in self.skipped_segments:
				self.skipped_segments.append(segment)
				print('[YouTubePlayer] Skip segment %.1f - %.1f' % segment)
				seek.seekTo(int(segment[1] * 90000))
				break

	def messageBoxCallback(self, answer):
		if answer:
			service = self.session.nav.getCurrentService()
			seek = service and service.seek()
			if seek:
				seek.seekTo(self.seekPosition)

	def savePosition(self, action):
		""" Remember where the user stopped, not for live streams, a repeat,
		the very start or the end of the video """
		if self.is_live or action == 'repeat':
			return
		service = self.session.nav.getCurrentService()
		seek = service and service.seek()
		if not seek:
			return
		position = seek.getPlayPosition()
		length = seek.getLength()
		if position[0] or position[1] < 10 * 90000:
			return
		if not length[0] and length[1] and length[1] - position[1] < RESUME_END:
			return
		self.lastPosition.extend((self.current[0], position[1]))
		save_positions(self.lastPosition)

	def leavePlayer(self):
		on_movie_stop = config.plugins.YouTube.onMovieStop.value
		if on_movie_stop == 'ask':
			title = _('Stop playing this movie?')
			clist = ((_('Yes, and return to list'), 'quit'),
					(_('Yes, but play next video'), 'playnext'),
					(_('Yes, but play previous video'), 'playprev'),
					(_('No, but play video again'), 'repeat'),
					(_('No'), 'continue'))
			self.session.openWithCallback(self.leavePlayerConfirmed,
				ChoiceBox, title=title, list=clist)
		else:
			self.leavePlayerConfirmed([None, on_movie_stop])

	def leavePlayerConfirmed(self, answer):
		if answer and answer[1] != 'continue':
			self.savePosition(answer[1])
			self.close(answer)

	def doEofInternal(self, playing):
		self.close([None, config.plugins.YouTube.onMovieEof.value])

	def getPluginList(self):
		plist = []
		for p in plugins.getPlugins(where=PluginDescriptor.WHERE_EXTENSIONSMENU):
			if p.name != _('YouTube'):
				plist.append(((boundFunction(self.getPluginName, p.name),
					boundFunction(self.runPlugin, p), lambda: True), None))
		return plist

	def openCurEventView(self):
		self.session.open(YouTubeInfo, current=self.current)

	def showSecondInfoBar(self):
		self.hide()
		self.hideTimer.stop()
		self.openCurEventView()

	def showMovies(self):
		pass  # Ignore this method

	def openServiceList(self):
		if hasattr(self, 'toggleShow'):
			self.toggleShow()


class YouTubeMain(Screen):
	if screenwidth == 'svg':
		skin = svg_skin("""<screen position="center,center" size="730*f,524*f">
				<ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/YouTube/YouTube.svg" \
					position="15*f,0" zPosition="2" size="100*f,40*f" alphatest="blend" scale="1" />
				<widget source="list" render="Listbox" position="15*f,42*f" size="700*f,432*f" \
					scrollbarMode="showOnDemand" >
					<convert type="TemplatedMultiContent" >
						{"template": [
							MultiContentEntryPixmapAlphaBlend(pos=(0,0), \
								size=(100*f,72*f), flags=BT_SCALE, png=2), # Thumbnail
							MultiContentEntryText(pos=(110*f,1), size=(575*f,52*f), \
								font=0, flags=RT_HALIGN_LEFT|RT_VALIGN_CENTER|RT_WRAP, text=3), # Title
							MultiContentEntryText(pos=(120*f, 50*f), size=(200*f,22*f), \
								font=1, flags=RT_HALIGN_LEFT, text=4), # Views
							MultiContentEntryText(pos=(360*f,50*f), size=(200*f,22*f), \
								font=1, flags=RT_HALIGN_LEFT, text=5), # Duration
							],
						"fonts": [gFont("Regular",20*f), gFont("Regular",16*f)],
						"itemHeight": 72*f}
					</convert>
				</widget>
				<widget name="info" position="50*f,489*f" size="35*f,25*f" pixmap="skin_default/buttons/key_info.svg" \
					transparent="1" alphatest="blend" scale="1" />
				<widget name="red" position="105*f,477*f" size="140*f,40*f" pixmap="skin_default/buttons/red.svg" \
					transparent="1" alphatest="blend" scale="1" />
				<widget name="green" position="265*f,477*f" size="140*f,40*f" pixmap="skin_default/buttons/green.svg" \
					transparent="1" alphatest="blend" scale="1" />
				<widget name="yellow" position="425*f,477*f" size="140*f,40*f" pixmap="skin_default/buttons/yellow.svg" \
					transparent="1" alphatest="blend" scale="1" />
				<widget source="key_red" render="Label" position="105*f,482*f" zPosition="2" size="140*f,30*f" \
					valign="center" halign="center" font="Regular;22*f" transparent="1" />
				<widget source="key_green" render="Label" position="265*f,482*f" zPosition="2" size="140*f,30*f" \
					valign="center" halign="center" font="Regular;22*f" transparent="1" />
				<widget source="key_yellow" render="Label" position="425*f,482*f" zPosition="2" size="140*f,30*f" \
					valign="center" halign="center" font="Regular;16*f" transparent="1" />
				<widget name="menu" position="645*f,489*f" size="35*f,25*f" pixmap="skin_default/buttons/key_menu.svg" \
					transparent="1" alphatest="blend" scale="1" />
				<widget name="thumbnail" position="0,0" size="100*f,72*f" /> # Thumbnail size in list
			</screen>""")
	elif screenwidth == 1280:
		skin = """<screen position="center,center" size="730,524">
				<ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/YouTube/YouTube_HD.png" \
					position="15,0" zPosition="2" size="100,40" alphatest="on" />
				<widget source="list" render="Listbox" position="15,42" size="700,432" \
					scrollbarMode="showOnDemand" >
					<convert type="TemplatedMultiContent" >
						{"template": [
							MultiContentEntryPixmapAlphaTest(pos=(0,0), \
								size=(100,72), png=2 %s), # Thumbnail
							MultiContentEntryText(pos=(110,1), size=(575,52), \
								font=0, flags=RT_HALIGN_LEFT|RT_VALIGN_CENTER|RT_WRAP, text=3), # Title
							MultiContentEntryText(pos=(120, 50), size=(200,22), \
								font=1, flags=RT_HALIGN_LEFT, text=4), # Views
							MultiContentEntryText(pos=(360,50), size=(200,22), \
								font=1, flags=RT_HALIGN_LEFT, text=5), # Duration
							],
						"fonts": [gFont("Regular",20), gFont("Regular",16)],
						"itemHeight": 72}
					</convert>
				</widget>
				<widget name="info" position="50,489" size="35,25" pixmap="skin_default/buttons/key_info.png" \
					transparent="1" alphatest="on" />
				<widget name="red" position="105,477" size="140,40" pixmap="skin_default/buttons/red.png" \
					transparent="1" alphatest="on" />
				<widget name="green" position="265,477" size="140,40" pixmap="skin_default/buttons/green.png" \
					transparent="1" alphatest="on" />
				<widget name="yellow" position="425,477" size="140,40" pixmap="skin_default/buttons/yellow.png" \
					transparent="1" alphatest="on" />
				<widget source="key_red" render="Label" position="105,482" zPosition="2" size="140,30" \
					valign="center" halign="center" font="Regular;22" transparent="1" />
				<widget source="key_green" render="Label" position="265,482" zPosition="2" size="140,30" \
					valign="center" halign="center" font="Regular;22" transparent="1" />
				<widget source="key_yellow" render="Label" position="425,482" zPosition="2" size="140,30" \
					valign="center" halign="center" font="Regular;16" transparent="1" />
				<widget name="menu" position="645,489" size="35,25" pixmap="skin_default/buttons/key_menu.png" \
					transparent="1" alphatest="on" />
				<widget name="thumbnail" position="0,0" size="100,72" /> # Thumbnail size in list
			</screen>""" % FLAGS
	elif screenwidth == 1920:
		skin = """<screen position="center,center" size="1095,786">
				<ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/YouTube/YouTube_FHD.png" \
					position="22,0" zPosition="2" size="150,60" transparent="1" alphatest="on" />
				<widget source="list" render="Listbox" position="22,63" size="1050,648" \
					scrollbarMode="showOnDemand" >
					<convert type="TemplatedMultiContent" >
						{"template": [
							MultiContentEntryPixmapAlphaTest(pos=(0,0), \
								size=(150,108), png=2 %s), # Thumbnail
							MultiContentEntryText(pos=(165,1), size=(862,78), \
								font=0, flags=RT_HALIGN_LEFT|RT_VALIGN_CENTER|RT_WRAP, text=3), # Title
							MultiContentEntryText(pos=(180, 75), size=(300,33), \
								font=1, flags=RT_HALIGN_LEFT, text=4), # Views
							MultiContentEntryText(pos=(540,75), size=(300,33), \
								font=1, flags=RT_HALIGN_LEFT, text=5), # Duration
							],
						"fonts": [gFont("Regular",30), gFont("Regular",24)],
						"itemHeight": 108}
					</convert>
				</widget>
				<widget name="info" position="157,740" size="35,25" pixmap="skin_default/buttons/key_info.png" \
					transparent="1" alphatest="on" />
				<widget name="red" position="322,722" size="210,60" pixmap="skin_default/buttons/red.png" \
					transparent="1" alphatest="on" scale="1" />
				<widget name="green" position="563,722" size="210,60" pixmap="skin_default/buttons/green.png" \
					transparent="1" alphatest="on" scale="1" />
				<widget name="yellow" position="804,722" size="210,60" pixmap="skin_default/buttons/yellow.png" \
					transparent="1" alphatest="on" scale="1" />
				<widget source="key_red" render="Label" position="322,729" zPosition="2" size="210,45" \
					valign="center" halign="center" font="Regular;33" transparent="1" />
				<widget source="key_green" render="Label" position="563,729" zPosition="2" size="210,45" \
					valign="center" halign="center" font="Regular;33" transparent="1" />
				<widget source="key_yellow" render="Label" position="804,729" zPosition="2" size="210,45" \
					valign="center" halign="center" font="Regular;24" transparent="1" />
				<widget name="menu" position="1045,740" size="35,25" pixmap="skin_default/buttons/key_menu.png" \
					transparent="1" alphatest="on" />
				<widget name="thumbnail" position="0,0" size="150,108" /> # Thumbnail size in list
			</screen>""" % FLAGS
	else:
		skin = """<screen position="center,center" size="630,380">
				<ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/YouTube/YouTube_HD.png" \
					position="15,0" zPosition="2" size="100,40" transparent="1" alphatest="on" />
				<widget source="list" render="Listbox" position="15,42" size="600,288" \
					scrollbarMode="showOnDemand" >
					<convert type="TemplatedMultiContent" >
						{"template": [
							MultiContentEntryPixmapAlphaTest(pos=(0,0), \
								size=(100,72), png=2 %s), # Thumbnail
							MultiContentEntryText(pos=(110,1), size=(475,52), \
								font=0, flags=RT_HALIGN_LEFT|RT_VALIGN_CENTER|RT_WRAP, text=3), # Title
							MultiContentEntryText(pos=(120, 50), size=(200,22), \
								font=1, flags=RT_HALIGN_LEFT, text=4), # Views
							MultiContentEntryText(pos=(360,50), size=(200,22), \
								font=1, flags=RT_HALIGN_RIGHT, text=5), # Duration
							],
						"fonts": [gFont("Regular",20), gFont("Regular",16)],
						"itemHeight": 72}
					</convert>
				</widget>
				<widget name="info" position="30,345" size="35,25" pixmap="skin_default/buttons/key_info.png" \
					transparent="1" alphatest="on" />
				<widget name="red" position="75,333" size="140,40" pixmap="skin_default/buttons/red.png" \
					transparent="1" alphatest="on" />
				<widget name="green" position="225,333" size="140,40" pixmap="skin_default/buttons/green.png" \
					transparent="1" alphatest="on" />
				<widget name="yellow" position="375,333" size="140,40" pixmap="skin_default/buttons/yellow.png" \
					transparent="1" alphatest="on" />
				<widget source="key_red" render="Label" position="75,338" zPosition="2" size="140,30" \
					valign="center" halign="center" font="Regular;22" transparent="1" />
				<widget source="key_green" render="Label" position="225,338" zPosition="2" size="140,30" \
					valign="center" halign="center" font="Regular;22" transparent="1" />
				<widget source="key_yellow" render="Label" position="375,338" zPosition="2" size="140,30" \
					valign="center" halign="center" font="Regular;16" transparent="1" />
				<widget name="menu" position="565,345" size="35,25" pixmap="skin_default/buttons/key_menu.png" \
					transparent="1" alphatest="on" />
				<widget name="thumbnail" position="0,0" size="100,72" /> # Thumbnail size in list
			</screen>""" % FLAGS

	def __init__(self, session):
		Screen.__init__(self, session)
		self['info'] = Pixmap()
		self['info'].hide()
		self['red'] = Pixmap()
		self['red'].hide()
		self['green'] = Pixmap()
		self['green'].hide()
		self['yellow'] = Pixmap()
		self['yellow'].hide()
		self['menu'] = Pixmap()
		self['menu'].hide()
		self['key_red'] = StaticText('')
		self['key_green'] = StaticText('')
		self['key_yellow'] = StaticText('')
		self['actions'] = ActionMap(['WizardActions', 'ColorActions', 'MovieSelectionActions'], {
				'back': self.cancel,
				'ok': self.ok,
				'red': self.cancel,
				'green': self.ok,
				'yellow': self.nextChannelVideos,
				'up': self.selectPrevious,
				'down': self.selectNext,
				'contextMenu': self.openMenu,
				'showEventInfo': self.showEventInfo}, -2)
		self.title = _('YouTube starting. Please wait...')
		self['text'] = Label()  # For backward compatibility, removed after YouTube logo introduction
		self['text'].text = _('YouTube')  # Please use YouTube logo in skin instead of this
		self['list'] = List([])
		self['thumbnail'] = Pixmap()
		self['thumbnail'].hide()
		self.splitTimer = eTimer()
		self.splitTimer.timeout.callback.append(self.splitTimerStop)
		self.playTimer = eTimer()
		self.playTimer.timeout.callback.append(self.ok)
		self.delPicloadTimer = eTimer()
		self.delPicloadTimer.timeout.callback.append(self.delPicloads)
		self.decoded_picloads = []
		self.thumbnail_downloads = set()  # entry ids being downloaded
		self.closed = False
		self.is_auth = False
		self.api_token = None
		self.picloads = {}
		self.search_result = config.plugins.YouTube.searchResult.value
		self.thumbnails = {'default': ''}  # Set default for python 2.7 test workaround
		self.use_picload = True
		self.ytapi = None
		self.favorites = YouTubeFavorites(resolveFilename(SCOPE_CONFIG, 'YouTubeFavorites.json'))
		self.yts = [{}]
		self.onLayoutFinish.append(self.layoutFinish)
		self.onClose.append(self.cleanVariables)
		if not has_serviceapp():
			config.plugins.YouTube.player.value = '4097'

	def layoutFinish(self):
		if FLAGS and hasattr(self, 'renderer'):
			for screen_renderer in self.renderer:
				text = str(screen_renderer.source)
				if 'EntryPixmap' in text and 'BT_SCALE' in text.split(
						'EntryPixmap')[1].split('#')[0]:
					self.use_picload = False
					break
		if self.use_picload:
			from Components.AVSwitch import AVSwitch
			self.sc = AVSwitch().getFramebufferScale()
		self.thumb_size = (
			self['thumbnail'].instance.size().width(),
			self['thumbnail'].instance.size().height()
		)
		if screenwidth == 'svg':
			self.thumbnails['default'] = LoadPixmap(
					resolveFilename(SCOPE_PLUGINS,
							'Extensions/YouTube/icons/icon.svg'),
					width=self.thumb_size[0],
					height=self.thumb_size[1])
		else:
			self.decodeThumbnail('default',
					resolveFilename(SCOPE_PLUGINS,
							'Extensions/YouTube/icons/icon.png'))
		# Import after config initialization
		from .YouTubeVideoUrl import YouTubeVideoUrl
		self.ytdl = YouTubeVideoUrl()
		self.createAuth()
		self.createMainList()

	def cleanVariables(self):
		if self.closed:
			return
		self.closed = True  # for the thumbnail downloads still running
		for timer in (self.splitTimer, self.playTimer, self.delPicloadTimer):
			timer.stop()
		del self.splitTimer
		del self.playTimer
		del self.delPicloadTimer
		del self.picloads
		del self.thumbnails
		del self.ytapi
		del self.ytdl

	def showButtons(self):
		self['red'].show()
		self['green'].show()
		self['menu'].show()
		self['key_red'].text = _('Exit')
		self['key_green'].text = _('Open')
		if self.yts[0].get('list') == 'videolist':
			self['info'].show()
		else:
			self['info'].hide()

	def createDefEntryList(self, entry_list, append=False):
		if not append:
			self.yts[0]['entry_list'] = []
		for ytid, title in entry_list:
			self.yts[0]['entry_list'].append(make_entry(ytid, title))

	def createMainList(self):
		self.yts[0]['list'] = 'main'
		self.yts[0]['title'] = _('Choose what you want to do')
		self.createDefEntryList((
			('Search', _('Search')),
			('PubFeeds', _('Public feeds'))
		))
		if self.is_auth:
			self.createDefEntryList([('MyFeeds', _('My feeds'))], True)
		self.createDefEntryList([('Favorites', _('Favorite channels'))], True)
		self.showButtons()
		self.setEntryList()

	def createSearchList(self):
		self.yts[0]['list'] = 'search'
		self.yts[0]['title'] = _('Search')
		self.createDefEntryList((
			('Searchvideo', _('Search videos')),
			('Searchchannel', _('Search channels')),
			('Searchplaylist', _('Search playlists')),
			('Searchbroadcasts', _('Search live broadcasts'))
		))
		self.setEntryList()

	def createFeedList(self):
		self.yts[0]['list'] = 'feeds'
		self.yts[0]['title'] = _('Public feeds')
		self.createDefEntryList((
			('top_rated', _('Top rated')),
			('most_viewed', _('Most viewed')),
			('most_recent', _('Recent')),
			('HD_videos', _('HD videos')),
			('embedded_videos', _('Embedded in webpages')),
			('episodes', _('Shows')),
			('movies', _('Movies'))
		))
		self.setEntryList()

	def createMyFeedList(self):
		self.yts[0]['list'] = 'myfeeds'
		self.yts[0]['title'] = _('My feeds')
		self.createDefEntryList((
			('my_subscriptions', _('My subscriptions')),
			('my_liked_videos', _('Liked videos')),
			('my_uploads', _('Uploads')),
			('my_playlists', _('Playlists'))
		))
		self.setEntryList()

	def createFavoritesList(self):
		entry_list = self.favorites.entries()
		if not entry_list:
			self.yts.pop(0)
			self.session.open(MessageBox,
					_('There are no favorite channels yet.\nUse the menu button in a video or channel list to add a channel.'),
					MessageBox.TYPE_INFO, timeout=8)
			return
		if len(entry_list) > 1:
			entry_list.insert(0, recent_entry())
		self.yts[0]['list'] = 'playlist'
		self.yts[0]['favorites'] = True
		self.yts[0]['title'] = _('Favorite channels')
		self.yts[0]['entry_list'] = entry_list
		self.setEntryList()

	def favoriteChannel(self):
		"""Channel id, title and thumbnail of the selected entry, if it is a channel."""
		current = self['list'].getCurrent()
		if not current:
			return None
		_list = self.yts[0]['list']
		if _list == 'videolist':
			return current[10], self.channelTitle(current), ''
		if _list == 'channel' or (_list == 'playlist' and (self.yts[0].get('favorites') or
				(self.yts[1]['list'] == 'myfeeds' and len(self.yts) == 3))):
			if channel_id(current[0]):
				return current[0], current[3], current[1]
		return None

	@staticmethod
	def channelTitle(current):
		""" Channel title of a video, the first line of its description """
		prefix = _('Channel ')
		if current[7] and current[7].startswith(prefix):
			return current[7][len(prefix):].split('\n', 1)[0].strip()
		return ''

	def updateFavoritesList(self, index=None):
		"""Rebuild the favorites list after a change, if it is the current list."""
		if not self.yts[0].get('favorites'):
			return
		if not self.favorites.channels:
			self.cancel()
			return
		if index is None:
			index = self['list'].index
		self.createFavoritesList()
		self['list'].index = min(index, self['list'].count() - 1)

	def setChannelVideos(self, value):
		config.plugins.YouTube.channelVideos.value = value
		config.plugins.YouTube.channelVideos.save()
		if self.yts[0]['list'] == 'videolist' and self.channelVideosMenu():
			self.cancel()
			self.ok()

	def nextChannelVideos(self):
		"""Yellow button: videos and Shorts > videos only > Shorts only."""
		if self.channelVideosMenu():
			order = ['all', 'videos', 'shorts']
			current = order.index(config.plugins.YouTube.channelVideos.value)
			self.setChannelVideos(order[(current + 1) % len(order)])
			self.updateYellowButton()

	def updateYellowButton(self):
		"""Show the yellow button with the current filter where it applies."""
		if self.channelVideosMenu():
			self['key_yellow'].text = config.plugins.YouTube.channelVideos.getText()
			self['yellow'].show()
		else:
			self['key_yellow'].text = ''
			self['yellow'].hide()

	def channelVideosMenu(self):
		"""True in a channel video list and in lists of channels."""
		if len(self.yts) < 2:
			return False
		if self.yts[0]['list'] == 'videolist':
			parent = self.yts[1]
			entry = parent.get('entry_list') and parent['entry_list'][parent.get('index', 0)]
			return bool(entry) and parent.get('list') in ('playlist', 'channel') and \
				(entry[0] == 'recent_subscr' or str(self.uploadsOf(entry[0])).startswith('UU'))
		return self.yts[0]['list'] in ('playlist', 'channel') and any(
			str(self.uploadsOf(e[0])).startswith('UU') for e in self.yts[0].get('entry_list', []))

	def screenCallback(self, text, action, **level):
		""" Load a list into the new level yts[0]. level can name what to load
		instead of the selected entry of the list before: item (Searchvideo,
		a channel id) and query (the search text, the title gets the page range) """
		self.yts[0].update(level)
		self.yts[0]['title'] = text
		self.yts[0]['list'] = action
		self.yts[0]['action'] = action  # 'list' changes to the kind of the loaded list
		if action == 'search':
			self.title = _('Downloading search results. Please wait...')
		elif action in ('playVideo', 'downloadVideo'):
			self.title = _('Extracting video url. Please wait...')
		else:
			self.title = _('Downloading feed entries. Please wait...')
		self['list'].list = []
		self['key_red'].text = ''
		self['key_green'].text = ''
		self['key_yellow'].text = ''
		self['red'].hide()
		self['green'].hide()
		self['yellow'].hide()
		self['menu'].hide()
		self['info'].hide()
		self.splitTimer.start(0, True)

	def openLevel(self, text, action, **level):
		""" A new list below the current one, cancel comes back to it """
		self.yts[0]['index'] = self['list'].index
		self.yts.insert(0, {})
		self.screenCallback(text, action, **level)

	def splitTimerStop(self):
		if self.yts[0]['list'] in ('playVideo', 'downloadVideo'):
			self.useVideoUrl()
			return
		try:
			entry_list = self.createEntryList()
		except Exception as e:  # e.g. an unexpected API answer
			print('[YouTube] Error in create entry list:', e)
			entry_list = None
		if not entry_list:
			self.session.open(MessageBox,
					_('There was an error in creating the entry list!\nMaybe try other feeds...'),
					MessageBox.TYPE_INFO, timeout=8)
			self.yts.pop(0)
		else:
			self.yts[0]['entry_list'] = entry_list
		self.setEntryList()

	def setEntryList(self):
		self.title = self.yts[0].get('title', '')
		self.showButtons()
		self.updateYellowButton()
		self['list'].list = self.yts[0].get('entry_list', [])
		self['list'].index = (self.yts[0].get('index', 0))

		downloads = []
		for item in self.yts[0].get('entry_list', []):
			if item[2]:  # If thumbnail created
				continue
			entry_id = item[0]
			if entry_id in self.thumbnails:
				self.updateThumbnails(entry_id)
			elif not item[1]:
				icon = resolveFilename(SCOPE_PLUGINS, 'Extensions/YouTube/icons/%s.%s'
						% (entry_id, 'svg' if screenwidth == 'svg' else 'png'))
				if not os.path.exists(icon):  # a favorite channel without a picture
					self.thumbnails[entry_id] = True
					self.updateThumbnails(entry_id)
				elif screenwidth == 'svg':
					self.thumbnails[entry_id] = LoadPixmap(icon,
							width=self.thumb_size[0],
							height=self.thumb_size[1])
					self.updateThumbnails(entry_id)
				else:
					self.decodeThumbnail(entry_id, icon)
			elif entry_id not in self.thumbnail_downloads:
				self.thumbnail_downloads.add(entry_id)
				downloads.append((entry_id, item[1], os.path.join(temp_dir(), '%s.jpg' % str(entry_id))))
		if downloads:
			# not in the GUI thread: up to 50 downloads would block the receiver
			thread = Thread(target=self.downloadThumbnails, args=(downloads,))
			thread.daemon = True
			thread.start()

	def downloadThumbnails(self, downloads):
		for entry_id, url, image in downloads:
			if self.closed:
				break
			try:
				compat_urlretrieve(url, image)
			except Exception as e:
				print('[YouTube] Thumbnail download error', e)
				image = None
			reactor.callFromThread(self.thumbnailDownloaded, entry_id, image)

	def thumbnailDownloaded(self, entry_id, image):
		if self.closed:
			if image and os.path.exists(image):
				os.remove(image)
			return
		self.thumbnail_downloads.discard(entry_id)
		self.decodeThumbnail(entry_id, image)

	def decodeThumbnail(self, entry_id, image=None):
		if not image or not os.path.exists(image):
			print('[YouTube] Thumbnail not exists, use default for', entry_id)
			self.thumbnails[entry_id] = True
			self.updateThumbnails(entry_id, True)
		elif self.use_picload:
			from enigma import ePicLoad
			self.picloads[entry_id] = ePicLoad()
			self.picloads[entry_id].PictureData.get()\
					.append(boundFunction(self.finishDecode, entry_id, image))
			self.picloads[entry_id].setPara((
				self.thumb_size[0], self.thumb_size[1],
				self.sc[0], self.sc[1], False, 1, '#00000000'))
			self.picloads[entry_id].startDecode(image)
		else:
			self.thumbnails[entry_id] = LoadPixmap(image) or True  # True: the default
			if is_temp_file(image):
				self.updateThumbnails(entry_id, True)
				os.remove(image)
			else:
				self.updateThumbnails(entry_id)

	def finishDecode(self, entry_id, image, picInfo=None):  # NOSONAR picload call with picInfo in parameter
		if self.closed or entry_id not in self.picloads:
			return
		ptr = self.picloads[entry_id].getData()
		if ptr:
			self.thumbnails[entry_id] = ptr
		else:
			print('[YouTube] Thumbnail decode error, use default for', entry_id)
			self.thumbnails[entry_id] = True
		temporary = is_temp_file(image)
		self.updateThumbnails(entry_id, temporary or not ptr)
		if temporary and os.path.exists(image):
			os.remove(image)
		# not deleted in its own callback
		self.decoded_picloads.append(entry_id)
		self.delPicloadTimer.start(1, True)

	def delPicloads(self):
		for entry_id in self.decoded_picloads:
			self.picloads.pop(entry_id, None)
		self.decoded_picloads = []

	def updateThumbnails(self, entry_id, delete=False):
		for idx, item in enumerate(self.yts[0].get('entry_list', [])):
			if item[0] == entry_id and entry_id in self.thumbnails:
				thumbnail = self.thumbnails[entry_id]
				if thumbnail is True:
					thumbnail = self.thumbnails['default']
				self.yts[0]['entry_list'][idx] = item[:2] + (copy(thumbnail),) + item[3:]
				if len(self.thumbnails) > 200 and delete:
					del self.thumbnails[entry_id]
				break
		else:
			return
		self['list'].updateList(self.yts[0]['entry_list'])

	def selectNext(self):
		if self['list'].index + 1 < self['list'].count():  # not the last entry in the list
			self['list'].selectNext()
		elif self.yts[0].get('nextPageToken'):  # load the next results if they exist
			self.setNextEntries()
		else:
			self['list'].index = 0

	def selectPrevious(self):
		if self['list'].index > 0:  # not the first entry in the list
			self['list'].selectPrevious()
		elif self.yts[0].get('prevPageToken'):  # load the previous results if they exist
			self.setPrevEntries()
		else:
			self['list'].index = self['list'].count() - 1

	def playCallback(self, action=None):
		self.yts.pop(0)
		self.setEntryList()
		if action:
			action = action[1]
			if action == 'quit':
				pass  # No need to check anything else
			elif action == 'repeat':
				self.ok()
			elif action == 'ask':
				self.yts.insert(0, {})
				title = YT_TITLE
				clist = ((_('Quit'), 'quit'),
						(_('Play next video'), 'playnext'),
						(_('Play previous video'), 'playprev'),
						(_('Play video again'), 'repeat'))
				self.session.openWithCallback(self.playCallback,
						ChoiceBox, title=title, list=clist)
			else:
				if action == 'playnext':
					self.selectNext()
				elif action == 'playprev':
					self.selectPrevious()
				self.playTimer.start(1, True)

	def ok(self):
		current = self['list'].getCurrent()
		if current and current[0]:
			print('[YouTube] Selected:', current[0])
			self.yts[0]['index'] = self['list'].index
			self.yts.insert(0, {})
			if self.yts[1]['list'] == 'videolist':
				self.screenCallback('', 'playVideo')
			elif current[0] == 'Search':
				self.createSearchList()
			elif current[0] == 'PubFeeds':
				self.createFeedList()
			elif current[0] == 'MyFeeds':
				self.createMyFeedList()
			elif current[0] == 'Favorites':
				self.createFavoritesList()
			elif self.yts[1]['list'] == 'search':
				from .YouTubeSearch import YouTubeSearch
				self.session.openWithCallback(self.searchScreenCallback, YouTubeSearch, current[0])
			else:
				self.screenCallback(current[3], self.yts[1]['list'])

	def searchScreenCallback(self, search_value=None):
		if not search_value:  # cancel in search
			self.cancel()
		else:
			self.search_result = config.plugins.YouTube.searchResult.value
			self.screenCallback(search_value, 'search')

	def useVideoUrl(self):
		current = self.yts[1]['entry_list'][self.yts[1]['index']]
		video_id = current[0]
		error = 'Video url not found!'
		video_url = None
		try:
			video_url = self.ytdl.extract(video_id, self.ytapi.get_yt_auth())
		except Exception as e:
			error = str(e)
			print('[YouTube] Error in extract info:', error)
		if not video_url:
			# the plugin's own errors are translated, the reasons of YouTube
			# come in the search language
			self.session.open(MessageBox,
				_('There was an error in extracting the video url:\n%s\nVideo Id %s') % (_(error), str(video_id)),
				MessageBox.TYPE_INFO, timeout=8)
			self.yts.pop(0)
			self.setEntryList()
		else:
			current = current[:6] + (video_url,) + current[7:]
			self.yts[1]['entry_list'][self.yts[1]['index']] = current
			if self.yts[0]['list'] == 'playVideo':
				service = eServiceReference(service_type(video_url), 0, video_url)
				service.setName(current[3])
				print('[YouTube] Play:', video_url)
				self.session.openWithCallback(self.playCallback,
					YouTubePlayer, service=service, current=current)
			else:
				self.videoDownload(video_url, current)
				self.yts.pop(0)
				self.setEntryList()

	@staticmethod
	def _convertDuration(duration):
		""" ISO 8601 duration of the API (PT1H2M3S, P1DT2H) as 1:02:03 or 02:03 """
		m = match(r'P(?:(\d+)W)?(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?$', duration)
		if not m:
			return duration
		weeks, days, hours, minutes, seconds = (int(x or 0) for x in m.groups())
		hours += (weeks * 7 + days) * 24
		if hours:
			return '%d:%02d:%02d' % (hours, minutes, seconds)
		return '%02d:%02d' % (minutes, seconds)

	@staticmethod
	def _tryGet(result, get):
		try:
			return get(result)
		except Exception as e:
			print('[YouTube] Error in try get', e)

	@staticmethod
	def _tryStr(result, get):
		try:
			return str(get(result))
		except KeyError:
			print('[YouTube] Key Error in try String')
		except Exception as e:
			print('[YouTube] Error in try String', e)
			try:  # python 2: unicode text which str() cannot encode
				return get(result).encode('utf-8', 'ignore')
			except Exception as e2:
				print('[YouTube] Error in try String encode utf-8', e2)
		return ''

	def _tryComplStr(self, result, get, after):
		v = self._tryStr(result, get)
		if v:
			return v + after
		return ''

	def createAuth(self):
		""" API with the account token when the login is on, else without """
		refresh_token = config.plugins.YouTube.refreshToken.value if config.plugins.YouTube.login.value else ''
		if self.ytapi is None or refresh_token != self.api_token or (refresh_token and not self.is_auth):
			from .YouTubeApi import YouTubeApi
			self.ytapi = YouTubeApi(refresh_token)
			self.api_token = refresh_token
			self.is_auth = self.ytapi.is_auth()

	def mySubscriptions(self):
		videos = []
		self.yts[0]['list'] = 'playlist'
		search_response = self.ytapi.subscriptions_list(
			max_results=self.search_result,
			page_token=self.yts[0].get('pageToken', ''),
			subscript_order=config.plugins.YouTube.subscriptOrder.value
		)
		self.setSearchResults(search_response)
		for result in search_response.get('items', []):
			_id = uploads_id(self._tryGet(result, lambda x: x['snippet']['resourceId']['channelId']))
			videos.append((_id,
				self._tryStr(result, lambda x: x['snippet']['thumbnails']['high']['url']),  # Thumbnail url
				None,
				self._tryStr(result, lambda x: x['snippet']['title']),  # Title
				'', '',
				result.get('id'),  # Subscription
				None, None, None, None, ''))
		if not self.yts[0].get('pageToken') and len(videos) > 1:
			videos.insert(0, recent_entry())
		return videos

	def myPlaylists(self):
		videos = []
		self.yts[0]['list'] = 'playlist'
		search_response = self.ytapi.playlists_list(
			max_results=self.search_result,
			page_token=self.yts[0].get('pageToken', '')
		)
		self.setSearchResults(search_response)
		for result in search_response.get('items', []):
			videos.append((
				result.get('id'),  # Id
				self._tryStr(result, lambda x: x['snippet']['thumbnails']['default']['url']),  # Thumbnail url
				None,
				self._tryStr(result, lambda x: x['snippet']['title']),  # Title
				'', '', None, None, None, None, None, ''
			))
		return videos

	def myLibrary(self, playlist):
		channel = ''
		# the page token belongs to the playlist, the own channel is one entry
		search_response = self.ytapi.channels_list(max_results=1, page_token='')
		for result in search_response.get('items', []):
			try:
				channel = result['contentDetails']['relatedPlaylists'][playlist]
			except Exception as e:
				print('[YouTube] Error get playlist', e)
		videos = self.videoIdFromPlaylist(channel)
		return self.extractVideoIdList(videos)

	def myFeeds(self, current):
		if current == 'my_subscriptions':
			return self.mySubscriptions()
		elif current == 'my_playlists':
			return self.myPlaylists()
		else:  # all other my data
			playlist = 'uploads' if current == 'my_uploads' else 'likes'
			return self.myLibrary(playlist)

	def recentSubscr(self):
		""" The newest videos of all channels in the list before (and of the
		subscriptions on its next pages); only the newest get their details """
		videos = []
		for subscription in self.yts[1]['entry_list']:
			if subscription[0] != 'recent_subscr':
				videos += self.videoIdFromPlaylist(subscription[0], False, True)
		if self.yts[1].get('nextPageToken'):
			for subscription in self.getAllSubscriptions(self.yts[1]['nextPageToken']):
				videos += self.videoIdFromPlaylist(subscription, False, True)
		videos = [v[1] for v in sorted(videos, reverse=True)[:int(self.search_result)]]
		videos = self.extractVideoIdList(videos)
		if videos:
			videos.sort(key=lambda k: k[11], reverse=True)  # by date, live broadcasts too
			self.yts[0]['nextPageToken'] = ''
			self.setSearchResults(None, len(videos))
		return videos

	def playlists(self, current):
		videos = self.videoIdFromPlaylist(current)
		if videos:
			return self.extractVideoIdList(videos)
		if self.channelPlaylist(current) != current or not channel_id(current):
			return None  # no videos or Shorts in this channel, an empty playlist
		# uploads playlist not found: search the videos of the channel
		return self.extractVideoIdList(self.videoIdFromChannellist(channel_id(current)))

	def searchAndFeeds(self, current):
		order = 'date'
		search_type = 'video'
		q = video_embeddable = video_definition = video_type = event_type = ''
		if self.yts[0]['list'] == 'search':
			order = config.plugins.YouTube.searchOrder.value
			if current.endswith('broadcasts'):
				event_type = 'live'
			else:
				search_type = current[6:]
			if 'query' not in self.yts[0]:
				# the title is cut to 40 characters and gets the page range
				self.yts[0]['query'] = self.yts[0]['title']
			q = self.yts[0]['query']
		elif self.yts[0]['list'] == 'feeds':
			if current == 'top_rated':
				order = 'rating'
			elif current == 'most_viewed':
				order = 'viewCount'
			elif current == 'HD_videos':
				video_definition = 'high'
			elif current == 'embedded_videos':
				video_embeddable = 'true'
			elif current == 'episodes':
				video_type = 'episode'
			elif current == 'movies':
				video_type = 'movie'

		search_response = self.ytapi.search_list_full(
			video_embeddable=video_embeddable,
			safe_search=config.plugins.YouTube.safeSearch.value,
			event_type=event_type,
			video_type=video_type,
			video_definition=video_definition,
			order=order,
			part='id,snippet',
			q=q,
			relevance_language=config.plugins.YouTube.searchLanguage.value,
			s_type=search_type,
			region_code=config.plugins.YouTube.searchRegion.value,
			max_results=self.search_result,
			page_token=self.yts[0].get('pageToken', '')
		)
		return self.createVideoList(search_type, search_response)

	def createVideoList(self, search_type, search_response):
		videos = []
		if search_type != 'video':
			videos = self.createList(search_response)
			return videos
		self.setSearchResults(search_response)
		for result in search_response.get('items', []):
			try:
				videos.append(result['id']['videoId'])
			except Exception as e:
				print('[YouTube] Error get videoId', e)
		return self.extractVideoIdList(videos)

	def createEntryList(self):
		# what to load: given with the level, else the entry selected before
		current = self.yts[0].get('item') or self.yts[1]['entry_list'][self.yts[1]['index']][0]

		if self.yts[0]['list'] == 'myfeeds':
			if not self.is_auth:
				return None
			return self.myFeeds(current)
		elif self.yts[0]['list'] == 'playlist':
			if current == 'recent_subscr':
				return self.recentSubscr()
			else:
				return self.playlists(current)
		elif self.yts[0]['list'] == 'channel':
			if self.channelPlaylist(self.uploadsOf(current)) != self.uploadsOf(current):
				return self.extractVideoIdList(self.videoIdFromPlaylist(self.uploadsOf(current)))
			return self.extractVideoIdList(self.videoIdFromChannellist(current))
		else:
			return self.searchAndFeeds(current)

	def getAllSubscriptions(self, page_token):
		""" Uploads playlists of the subscriptions from page_token on """
		subscriptions = []
		subscript_order = config.plugins.YouTube.subscriptOrder.value
		while page_token:
			search_response = self.ytapi.subscriptions_list(
					max_results='50',
					page_token=page_token,
					subscript_order=subscript_order)
			for result in search_response.get('items', []):
				_id = uploads_id(self._tryGet(result, lambda x: x['snippet']['resourceId']['channelId']))
				if _id:
					subscriptions.append(_id)
			page_token = search_response.get('nextPageToken', '')
		return subscriptions

	def extractVideoIdList(self, videos):
		if not videos:
			return None
		self.yts[0]['list'] = 'videolist'
		# the API gives the details of 50 videos at most in one request
		limited_videos = []
		for start in range(0, len(videos), 50):
			limited_videos += self.extractLimitedVideoIdList(videos[start:start + 50])
		return limited_videos

	def extractLimitedVideoIdList(self, videos):
		search_response = self.ytapi.videos_list(v_id=','.join(videos))
		videos = []
		for result in search_response.get('items', []):
			duration = self._tryStr(result, lambda x: x['contentDetails']['duration'])
			if duration:
				duration = _('Duration: ') + self._convertDuration(duration) if duration != 'P0D' else _('Live broadcast')
			published_at = self._tryStr(result, lambda x: x['snippet']['publishedAt'])
			published_at = _('Published at: ') + published_at.replace('T', ' ')\
					.replace('Z', '').split('.')[0] if published_at else ''
			videos_info = (
				result.get('id'),  # Id
				self._tryStr(result, lambda x: x['snippet']['thumbnails']['default']['url']),  # Thumbnail url
				None,
				self._tryStr(result, lambda x: x['snippet']['title']),  # Title
				self._tryComplStr(result, lambda x: x['statistics']['viewCount'], _(' views')),  # Views
				duration,
				None,
				_('Channel ') + self._tryStr(result, lambda x: x['snippet']['channelTitle']) + '\n\n' +
				self._tryStr(result, lambda x: x['snippet']['description']),  # Description
				self._tryComplStr(result, lambda x: x['statistics']['likeCount'], _(' likes')),  # Likes
				self._tryStr(result, lambda x: x['snippet']['thumbnails']['medium']['url']),  # Big thumbnail url
				self._tryGet(result, lambda x: x['snippet']['channelId']),  # Channel id
				published_at)

			broadcast = self._tryGet(result, lambda x: x['snippet']['liveBroadcastContent'])
			if broadcast == 'upcoming':  # scheduled, not live yet
				videos_info = videos_info[:5] + (_('Upcoming live broadcast'),) + videos_info[6:]
			if broadcast == 'live':
				videos.insert(0, videos_info)  # if live broadcast insert in top of list
			else:
				videos.append(videos_info)
		return videos

	@staticmethod
	def uploadsOf(ytid):
		"""Uploads playlist id for a channel id (UC...), else the id itself."""
		return uploads_id(ytid) or ytid

	@staticmethod
	def channelPlaylist(playlist_id):
		"""Uploads playlist of a channel, filtered on videos or Shorts if set."""
		if playlist_id and playlist_id.startswith('UU') and len(playlist_id) == 24:
			prefix = {'videos': 'UULF', 'shorts': 'UUSH'}.get(config.plugins.YouTube.channelVideos.value)
			if prefix:
				return prefix + playlist_id[2:]
		return playlist_id

	def videoIdFromPlaylist(self, channel, get_page_token=True, with_date=False):
		""" Video ids of a playlist; with_date: (date added, id) to sort them """
		videos = []
		channel = self.channelPlaylist(channel)
		search_response = self.ytapi.playlist_items_list(
				order='date',
				max_results=self.search_result,
				playlist_id=channel,
				page_token=self.yts[0].get('pageToken', ''))
		if get_page_token:
			self.setSearchResults(search_response)
		for result in search_response.get('items', []):
			try:
				video_id = result['snippet']['resourceId']['videoId']
			except Exception as e:
				print('[YouTube] Error get videoId from Playlist', e)
				continue
			videos.append((result['snippet'].get('publishedAt', ''), video_id) if with_date else video_id)
		return videos

	def videoIdFromChannellist(self, channel):
		videos = []
		search_response = self.ytapi.search_list(
				order='date',
				part='id',
				channel_id=channel,
				max_results=self.search_result,
				page_token=self.yts[0].get('pageToken', ''))
		self.setSearchResults(search_response)
		for result in search_response.get('items', []):
			try:
				videos.append(result['id']['videoId'])
			except Exception as e:
				print('[YouTube] Error get videoId from Channellist', e)
		return videos

	def createList(self, search_response):
		""" Channels or playlists of a search """
		videos = []
		self.setSearchResults(search_response)
		kind = self.yts[0]['list']
		for result in search_response.get('items', []):
			try:
				kind = result['id']['kind'].split('#')[1]
			except Exception:
				kind = self.yts[0]['list']
			videos.append((
				self._tryGet(result, lambda x, value=kind: x['id'][value + 'Id']),  # Id
				self._tryStr(result, lambda x: x['snippet']['thumbnails']['default']['url']),  # Thumbnail url
				None,
				self._tryStr(result, lambda x: x['snippet']['title']),  # Title
				'', '', None, None, None, None, None, ''))
		self.yts[0]['list'] = kind
		return videos

	def setSearchResults(self, search_response, total_results=0):
		# the page size of this list: the setting can change before the next page
		self.yts[0]['page_size'] = int(self.search_result)
		if search_response:
			self.yts[0]['nextPageToken'] = search_response.get('nextPageToken', '')
			self.yts[0]['prevPageToken'] = search_response.get('prevPageToken', '')
			total_results = self._tryGet(search_response, lambda x: x['pageInfo']['totalResults']) or 0
		if total_results > 0:
			page_index = self.yts[0].get('page_index', 1)
			page_end = page_index + self.yts[0]['page_size'] - 1
			if page_end > total_results:
				page_end = total_results
			if '  (' in self.yts[0]['title']:
				self.yts[0]['title'] = self.yts[0]['title'].rsplit('  (', 1)[0]
			self.yts[0]['title'] = self.yts[0]['title'][:40] + _('  (%d-%d of %d)') %\
					(page_index, page_end, total_results)

	def cancel(self):
		if len(self.yts) == 1:
			self.close()
		else:
			self.yts.pop(0)
			if len(self.yts) == 1:
				# Authentication can be changes in setup in another list,
				# therefore always create a new main list
				self.createMainList()
			else:
				if self.yts[0]['list'] != 'videolist':
					self['info'].hide()
				if self.yts[0].get('favorites'):
					self.updateFavoritesList(self.yts[0].get('index', 0))
				else:
					self.setEntryList()

	def openMenu(self):
		if self.yts[0]['list'] == 'main':
			self.session.openWithCallback(self.configScreenCallback, YouTubeSetup)
		else:
			title = YT_TITLE
			clist = ((_('YouTube setup'), 'setup'),)
			if self.yts[0].get('nextPageToken'):
				clist += ((ngettext('Next %s entry', 'Next %s entries',
						int(self.search_result)) % self.search_result, 'next'),)
			if self.yts[0].get('prevPageToken'):
				clist += ((ngettext('Previous %s entry', 'Previous %s entries',
						int(self.search_result)) % self.search_result, 'prev'),)
			if self.is_auth:
				if self.yts[0]['list'] == 'videolist':
					clist += ((_('Rate video'), 'rate'),
							(_('Subscribe to this video channel'), 'subscribe_video'),)
				elif self.yts[0]['list'] == 'channel' and self.yts[1]['list'] != 'myfeeds':
					clist += ((_('Subscribe'), 'subscribe'),)
				elif self.yts[0]['list'] == 'playlist' and self.yts[1]['list'] == 'myfeeds' and \
						len(self.yts) == 3:
					clist += ((_('Unsubscribe'), 'unsubscribe'),)
			favorite = self.favoriteChannel()
			if favorite and channel_id(favorite[0]):
				if self.favorites.contains(favorite[0]):
					clist += ((_('Remove channel from favorites'), 'fav_remove'),)
				else:
					clist += ((_('Add channel to favorites'), 'fav_add'),)
			if self.channelVideosMenu():
				clist += ((_('Show: %s') % config.plugins.YouTube.channelVideos.getText(), 'cvf_menu'),)
			if self.yts[0]['list'] == 'videolist':
				clist += ((_('Search'), 'search'),
						(_('Download video'), 'download'),)
				current = self['list'].getCurrent()
				if current and current[5] == _('Live broadcast') and os.path.exists(STREAMLINKSRV):
					clist += ((_('Add live stream to bouquet'), 'bouquet'),)
			from .YouTubeDownload import active_downloads
			if active_downloads():
				clist += ((_('Active video downloads'), 'download_list'),)
			clist += ((_('Close YouTube'), 'close'),)
			self.session.openWithCallback(self.menuCallback,
					ChoiceBox, title=title, list=clist, keys=['menu'])

	def menuCallback(self, answer):
		if answer:
			answer = answer[1]
			msg = None
			clist = None
			if answer == 'setup':
				self.session.openWithCallback(self.configScreenCallback, YouTubeSetup)
			elif answer == 'next':
				self.setNextEntries()
			elif answer == 'prev':
				self.setPrevEntries()
			elif answer == 'rate':
				clist = ((_('I like this'), 'like'),
						(_('I dislike this'), 'dislike'),
						(_('Remove my rating'), 'none'),)
			elif answer == 'subscribe':
				current = self['list'].getCurrent()[0]
				msg = self.subscribeChannel(current)
			elif answer == 'subscribe_video':
				current = self['list'].getCurrent()[10]
				msg = self.subscribeChannel(current)
			elif answer == 'unsubscribe':
				msg = self.unsubscribeChannel()
			elif answer == 'fav_add':
				_id, title, thumbnail = self.favoriteChannel()
				if self.favorites.add(_id, title, thumbnail):
					msg = _('Added to favorites!')
				else:
					msg = ERROR_WARNING
			elif answer == 'fav_remove':
				_id = self.favoriteChannel()[0]
				if self.favorites.remove(_id):
					msg = _('Removed from favorites!')
					self.updateFavoritesList()
				else:
					msg = ERROR_WARNING
			elif answer == 'cvf_menu':
				clist = ((_('Videos and Shorts'), 'cvf_all'),
						(_('Videos only'), 'cvf_videos'),
						(_('Shorts only'), 'cvf_shorts'))
			elif answer.startswith('cvf_'):
				self.setChannelVideos(answer[4:])
			elif answer == 'search':
				clist = ((_('Search for similar'), 'similar'),
						(_('Videos from this video channel'), 'channel_videos'),)
			elif answer == 'similar':
				term = self['list'].getCurrent()[3][:40]
				self.openLevel(term, 'search', item='Searchvideo', query=term)
			elif answer == 'channel_videos':
				current = self['list'].getCurrent()
				if current[10]:
					title = self.channelTitle(current) or current[3][:40]
					self.openLevel(title, 'channel', item=current[10])
				else:
					msg = ERROR_WARNING
			elif answer == 'download':
				self.yts[0]['index'] = self['list'].index
				self.yts.insert(0, {})
				self.screenCallback('', 'downloadVideo')
			elif answer == 'download_list':
				from .YouTubeDownload import YouTubeDownloadList
				self.session.open(YouTubeDownloadList)
			elif answer == 'bouquet':
				msg = self.addToBouquet(self['list'].getCurrent())
			elif answer == 'close':
				self.close()
			else:
				msg = self.rateVideo(answer)
			if msg:
				self.session.open(MessageBox, msg, MessageBox.TYPE_INFO, timeout=3)
			elif clist:
				title = YT_TITLE
				self.session.openWithCallback(self.menuCallback,
						ChoiceBox, title=title, list=clist)

	def configScreenCallback(self, callback=None):
		self.search_result = config.plugins.YouTube.searchResult.value
		was_auth = self.is_auth
		self.createAuth()  # the login switch or the account may have changed
		if self.is_auth != was_auth and self.yts[0]['list'] == 'main':
			self.createMainList()

	@staticmethod
	def addToBouquet(current):
		""" Live stream as a channel of the YouTube bouquet, played through
		streamlinksrv. A channel's /live address stays valid when the channel
		starts its next live stream, a video address only for this one. """
		def text(value):  # python 2 keeps titles as utf-8 str
			return value.decode('utf-8', 'replace') if isinstance(value, bytes) else value or u''

		if current[10]:
			url = u'https://www.youtube.com/channel/%s/live' % text(current[10])
		else:
			url = u'https://www.youtube.com/watch?v=%s' % text(current[0])
		ref = (u'http://127.0.0.1:8088/' + url).replace(u':', u'%3a')
		name = (text(current[3]) or url).replace(u'\n', u' ')
		bouquet = resolveFilename(SCOPE_CONFIG, BOUQUET_FILE)
		try:
			lines = []
			if os.path.exists(bouquet):
				with io.open(bouquet, encoding='utf-8', errors='replace') as f:
					lines = f.read().splitlines()
			if any(ref in line for line in lines):
				return _('This live stream is already in the bouquet.')
			if not lines:
				lines = [u'#NAME YouTube']
			lines += [u'#SERVICE 4097:0:1:0:0:0:0:0:0:0:%s:%s' % (ref, name), u'#DESCRIPTION %s' % name]
			with io.open(bouquet, 'w', encoding='utf-8') as f:
				f.write(u'\n'.join(lines) + u'\n')
			bouquets = resolveFilename(SCOPE_CONFIG, 'bouquets.tv')
			content = u''
			if os.path.exists(bouquets):
				with io.open(bouquets, encoding='utf-8', errors='replace') as f:
					content = f.read()
			if BOUQUET_FILE not in content:
				with io.open(bouquets, 'a', encoding='utf-8') as f:
					f.write(u'%s#SERVICE 1:7:1:0:0:0:0:0:0:0:FROM BOUQUET "%s" ORDER BY bouquet\n' % (
						u'\n' if content and not content.endswith(u'\n') else u'', BOUQUET_FILE))
		except (IOError, OSError) as e:
			print('[YouTube] Error in add to bouquet:', e)
			return ERROR_WARNING
		try:
			from enigma import eDVBDB
			eDVBDB.getInstance().reloadBouquets()
		except Exception as e:  # pragma: no cover
			print('[YouTube] Error in reload bouquets:', e)
		return _('Added to the YouTube bouquet!')

	def subscribeChannel(self, ytid):
		if self.ytapi.subscriptions_insert(channel_id=ytid):
			return _('Subscribed!')
		return ERROR_WARNING

	def unsubscribeChannel(self):
		sub_id = self['list'].getCurrent()[6]
		if sub_id and self.ytapi.subscriptions_delete(sub_id):
			# update subscriptions list
			del self.yts[0]['entry_list'][self['list'].index]
			self['list'].updateList(self.yts[0].get('entry_list', []))
			return _('Unsubscribed!')
		return ERROR_WARNING

	def rateVideo(self, rating):
		video_id = self['list'].getCurrent()[0]
		if self.ytapi.videos_rate(video_id=video_id, rating=rating):
			text = {'like': _('Liked!'),
				'dislike': _('Disliked!'),
				'none': _('Rating removed!')}
			# a video which is no longer liked leaves the liked video list
			if rating != 'like' and self.yts[1]['entry_list'][self.yts[1]['index']][0] == 'my_liked_videos':
				del self.yts[0]['entry_list'][self['list'].index]
				self['list'].updateList(self.yts[0].get('entry_list', []))
			return text[rating]
		else:
			return ERROR_WARNING

	def showEventInfo(self):
		if self.yts[0]['list'] == 'videolist':
			current = self['list'].getCurrent()
			self.session.open(YouTubeInfo, current=current)

	def videoDownload(self, url, current):
		title = current[3]
		directory = download_dir()
		if not os.path.exists(directory):
			msg = _('Sorry, the download directory does not exist!\nPlease specify an existing directory in the settings.')
		else:
			from .YouTubeDownload import DownloadJob, safe_filename
			if hasattr(title, 'decode'):  # python2
				job_title = title.decode('utf-8', 'ignore')[:20].encode('utf-8')
			else:
				job_title = title[:20]
			base = os.path.join(directory, safe_filename(title, current[0]))
			for x in ('%s.mp4', '%s.m4a', '%s_suburi.mp4', '%s.ts', '%s.mkv'):
				if os.path.exists(x % base):
					msg = _('Sorry, this file already exists:\n%s') % title
					break
			else:
				if SUBURI in url:  # download DASH MP4 video and audio
					# merged when the setting is on now, also if it changes later
					merge_format = config.plugins.YouTube.mergeFormat.value if config.plugins.YouTube.mergeFiles.value else None
					video_url, audio_url = url.split(SUBURI, 1)
					job_manager.AddJob(DownloadJob(audio_url, '%s.m4a' % base, _('%s audio') % job_title))
					job_manager.AddJob(DownloadJob(video_url, '%s_suburi.mp4' % base, job_title, merge_format))
					video_file = '%s.%s' % (base, merge_format) if merge_format else '%s_suburi.mp4' % base
				else:
					job_manager.AddJob(DownloadJob(url, '%s.mp4' % base, job_title))
					video_file = '%s.mp4' % base
				self.writeMetaFile(video_file, title, current[7])
				msg = _('Video download started!')
		self.session.open(MessageBox, msg, MessageBox.TYPE_INFO, timeout=5)

	@staticmethod
	def writeMetaFile(video_file, title, description):
		""" Title and description for the movie list """
		text = '\n%s\n%s\n\n\n\n\n\n\n0\n' % (title.replace('\n', ' '), (description or '').replace('\n', ' '))
		if not isinstance(text, bytes):  # python 2 keeps the texts as utf-8 str
			text = text.encode('utf-8')
		try:
			with open('%s.meta' % video_file, 'wb') as meta_file:
				meta_file.write(text)
		except (IOError, OSError) as e:
			print('[YouTube] Meta file creation error', e)

	def setPrevEntries(self):
		page_token = self.yts[0].get('prevPageToken', '')
		# the previous page comes with the page size set now
		page_index = max(1, self.yts[0].get('page_index', 1) - int(self.search_result))
		self.usePageToken(page_token, page_index, True)

	def setNextEntries(self):
		page_token = self.yts[0].get('nextPageToken', '')
		page_size = self.yts[0].get('page_size', int(self.search_result))
		page_index = self.yts[0].get('page_index', 1) + page_size
		self.usePageToken(page_token, page_index)

	def usePageToken(self, page_token, page_index, last=False):
		""" The page of the current list: the same request with the token """
		old = self.yts.pop(0)
		level = dict((key, old[key]) for key in ('item', 'query') if key in old)
		self.yts.insert(0, {'pageToken': page_token, 'page_index': page_index})
		if last:
			self.yts[0]['index'] = int(self.search_result) - 1
		self.screenCallback(old.get('title', self.title), old.get('action', self.yts[1]['list']), **level)


class YouTubeInfo(Screen):
	if screenwidth == 'svg':
		skin = svg_skin("""<screen position="center,center" size="730*f,424*f">
				<ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/YouTube/YouTube.svg" \
					position="15*f,0" size="100*f,40*f" transparent="1" alphatest="blend" scale="1" />
				<widget name="title" position="115*f,0" size="600*f,60*f" halign="center" font="Regular;24*f" />
				<widget name="pic" position="20*f,70*f" size="320*f,180*f" transparent="1" alphatest="on" />
				<widget name="description" position="360*f,70*f" size="360*f,300*f" font="Regular;16*f" />
				<widget name="views" position="30*f,270*f" size="150*f,20*f" font="Regular;16*f" />
				<widget name="duration" position="200*f,270*f" size="150*f,20*f" font="Regular;16*f" />
				<widget name="likes" position="30*f,300*f" size="150*f,20*f" font="Regular;16*f" />
				<widget name="published" position="30*f,330*f" size="300*f,20*f" font="Regular;16*f" />
				<ePixmap position="295*f,377*f" size="140*f,40*f" pixmap="skin_default/buttons/red.svg" \
					transparent="1" alphatest="blend" scale="1" />
				<widget source="key_red" render="Label" position="center,382*f" zPosition="2" size="140*f,30*f" \
					valign="center" halign="center" font="Regular;22*f" transparent="1" />
			</screen>""")
	elif screenwidth == 1280:
		skin = """<screen position="center,center" size="730,424">
				<ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/YouTube/YouTube_HD.png" \
					position="15,0" size="100,40" transparent="1" alphatest="on" />
				<widget name="title" position="115,0" size="600,60" halign="center" font="Regular;24" />
				<widget name="pic" position="20,70" size="320,180" transparent="1" alphatest="on" />
				<widget name="description" position="360,70" size="360,300" font="Regular;16" />
				<widget name="views" position="30,270" size="150,20" font="Regular;16" />
				<widget name="duration" position="200,270" size="150,20" font="Regular;16" />
				<widget name="likes" position="30,300" size="150,20" font="Regular;16" />
				<widget name="published" position="30,330" size="300,20" font="Regular;16" />
				<ePixmap position="295,377" size="140,40" pixmap="skin_default/buttons/red.png" \
					transparent="1" alphatest="on" />
				<widget source="key_red" render="Label" position="center,382" zPosition="2" size="140,30" \
					valign="center" halign="center" font="Regular;22" transparent="1" />
			</screen>"""
	elif screenwidth == 1920:
		skin = """<screen position="center,center" size="1095,636">
				<ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/YouTube/YouTube_FHD.png" \
					position="15,0" size="150,60" transparent="1" alphatest="on" />
				<widget name="title" position="172,0" size="900,90" halign="center" font="Regular;36" />
				<widget name="pic" position="30,105" size="320,180" transparent="1" alphatest="on" />
				<widget name="description" position="380,105" size="670,453" font="Regular;24" />
				<widget name="views" position="45,305" size="225,30" font="Regular;24" />
				<widget name="duration" position="45,355" size="225,30" font="Regular;24" />
				<widget name="likes" position="45,405" size="225,30" font="Regular;24" />
				<widget name="published" position="45,505" size="335,30" font="Regular;24" />
				<ePixmap position="442,565" size="210,60" pixmap="skin_default/buttons/red.png" \
					transparent="1" alphatest="on" scale="1" />
				<widget source="key_red" render="Label" position="442,563" zPosition="2" size="210,60" \
					valign="center" halign="center" font="Regular;33" transparent="1" />
			</screen>"""
	else:
		skin = """<screen position="center,center" size="630,370">
				<ePixmap pixmap="/usr/lib/enigma2/python/Plugins/Extensions/YouTube/YouTube_HD.png" \
					position="15,0" size="100,40" transparent="1" alphatest="on" />
				<widget name="title" position="115,0" size="500,60" halign="center" font="Regular;24" />
				<widget name="pic" position="20,70" size="320,180" transparent="1" alphatest="on" />
				<widget name="description" position="360,70" size="260,225" font="Regular;16" />
				<widget name="views" position="30,270" size="150,20" font="Regular;16" />
				<widget name="duration" position="200,270" size="150,20" font="Regular;16" />
				<widget name="likes" position="30,300" size="150,20" font="Regular;16" />
				<widget name="published" position="360,300" size="260,20" font="Regular;16" />
				<ePixmap position="245,323" size="140,40" pixmap="skin_default/buttons/red.png" \
					transparent="1" alphatest="on" />
				<widget source="key_red" render="Label" position="245,328" zPosition="2" size="140,30" \
					valign="center" halign="center" font="Regular;22" transparent="1" />
			</screen>"""

	def __init__(self, session, current):
		Screen.__init__(self, session)
		self.title = _('Info')
		self['key_red'] = StaticText(_('Exit'))
		self['title'] = Label(current[3])
		self['pic'] = Pixmap()
		self['description'] = ScrollLabel(current[7])
		self['views'] = Label(current[4])
		self['duration'] = Label(current[5])
		self['likes'] = Label(current[8])
		self['dislikes'] = Label()  # For backward compatibility, YouTube make dislike count private
		self['published'] = Label(current[11])
		self['actions'] = ActionMap(['ColorActions',
			'InfobarShowHideActions', 'DirectionActions'], {
				'red': self.close,
				'toggleShow': self.close,
				'hide': self.close,
				'infoButton': self.close,
				'up': self['description'].pageUp,
				'down': self['description'].pageDown}, -2)
		self.thumbnail_url = current[9]
		self.onLayoutFinish.append(self.layoutFinish)

	def layoutFinish(self):
		if self.thumbnail_url:
			image = os.path.join(temp_dir(), 'hqdefault.jpg')
			try:
				compat_urlretrieve(self.thumbnail_url, image)
			except Exception as e:
				print('[YouTube] Medium thumbnail download error', e)
			else:
				pixmap = LoadPixmap(image)
				if pixmap:
					self['pic'].instance.setScale(1)
					self['pic'].instance.setPixmap(pixmap)
				os.remove(image)


class YouTubeSetup(ConfigListScreen, Screen):
	def __init__(self, session):
		Screen.__init__(self, session)
		self.title = _('YouTube setup')
		self.skinName = ['YouTubeSetup', 'Setup']
		self['key_red'] = StaticText(_('Cancel'))
		self['key_green'] = StaticText(_('OK'))
		self['description'] = Label('')
		self['footnote'] = Label('')  # mandatory in the image's Setup skin, unused here
		self['setupActions'] = ActionMap(['SetupActions', 'ColorActions'], {
				'cancel': self.cancel,
				'red': self.cancel,
				'ok': self.ok,
				'green': self.ok}, -2)
		self.mbox = None
		self.oauth = None
		self.splitTimer = None
		self.login = config.plugins.YouTube.login.value
		self.mergeFiles = config.plugins.YouTube.mergeFiles.value
		ConfigListScreen.__init__(self, [], session=session)
		self.setConfigList()
		config.plugins.YouTube.login.addNotifier(self.checkLoginStatus,
				initial_call=False)
		config.plugins.YouTube.useDashMP4.addNotifier(self.setConfigList,
				initial_call=False)
		self.onClose.append(self.cleanup)

	def cleanup(self):
		"""
		The notifiers would call this closed screen on every later change.
		A running wait for the login code goes on (the user may enter it on
		the phone after closing the setup), it ends when the code expires.
		"""
		for element, notifier in ((config.plugins.YouTube.login, self.checkLoginStatus),
				(config.plugins.YouTube.useDashMP4, self.setConfigList)):
			try:
				element.removeNotifier(notifier)
			except (AttributeError, ValueError):  # old image without removeNotifier
				pass

	def checkLoginStatus(self, config_element):  # NOSONAR Notifier call with config element in parameter
		if 'config' in self and self.login is not None:
			self.setConfigList()
			if self.login != config.plugins.YouTube.login.value:
				self.login = config.plugins.YouTube.login.value
				if self.login:
					if config.plugins.YouTube.refreshToken.value != '':
						self.session.openWithCallback(self.startupCallback,
								MessageBox, _('You already authorized access for this plugin to your YouTube account.\nDo you want to do it again to update access data?'))
					else:
						self.startupCallback(True)

	def setConfigList(self, config_element=None):  # NOSONAR Notifier call with config element in parameter
		if 'config' not in self:
			return
		self.list = [(_('Login on startup:'), config.plugins.YouTube.login,
				_('Log in to your YouTube account when the plugin starts.\nThis needs to be approved on the Google home page!')),
			(_('Save search result:'), config.plugins.YouTube.saveHistory,
				_('Save your search in the history when the search is completed.')),
			(_('Search history size:'), config.plugins.YouTube.searchHistorySize,
				_('How many searches are kept in the history.')),
			(_('Search results:'), config.plugins.YouTube.searchResult,
				_('How many search results will be returned.\nA higher value needs more time to download the thumbnails.')),
			(_('Search region:'), config.plugins.YouTube.searchRegion,
				_('Return search results for the specified country.')),
			(_('Search language:'), config.plugins.YouTube.searchLanguage,
				_('Return search results that are most relevant to the specified language.')),
			(_('Sort search results by:'), config.plugins.YouTube.searchOrder,
				_('Order in which search results will be displayed.'))]
		if config.plugins.YouTube.login.value:
			self.list.append((_('Sort subscriptions:'),
				config.plugins.YouTube.subscriptOrder,
				_('Order in which subscriptions will be displayed.')))
		self.list.extend(((_('Exclude restricted content:'), config.plugins.YouTube.safeSearch,
				_('Try to exclude all restricted content from the search results.')),
			(_('Maximum video resolution:'), config.plugins.YouTube.maxResolution,
				_('Which maximum resolution is used when playing a video, if available.\nIf you have a slow Internet connection, you can use a lower resolution.')),
			(_('Audio track:'), config.plugins.YouTube.audioLanguage,
				_('Which audio track to play when a video has several.\nOriginal is the language the video was made in, search language also takes a dubbed track in that language.')),
			(_('When video ends:'), config.plugins.YouTube.onMovieEof,
				_('What to do when the video ends.')),
			(_('When playback stops:'), config.plugins.YouTube.onMovieStop,
				_('What to do when playback is stopped in the video player.')),
			(_('Skip sponsor segments:'), config.plugins.YouTube.sponsorBlock,
				_('Jump over sponsor, self promotion and subscribe reminder parts of a video, as marked by the SponsorBlock community (sponsor.ajay.app).\nOnly the first characters of a hash of the video id are sent there.')),
			(_('Download directory:'), config.plugins.YouTube.downloadDir,
				_('Specify the directory where downloaded video files are saved.')),
			(_('Use DASH MP4 format:'), config.plugins.YouTube.useDashMP4,
				_('Specify whether you want to use DASH MP4 format streams if available.\nThis requires playing two streams together and may cause problems for some receivers.'))))
		if config.plugins.YouTube.useDashMP4.value:
			self.list.append((_('Merge downloaded files:'),
				config.plugins.YouTube.mergeFiles,
				_('FFmpeg will be used to merge downloaded DASH video and audio files.\nFFmpeg will be installed if necessary.')))
			self.list.append((_('Merged file format:'),
				config.plugins.YouTube.mergeFormat,
				_('Container of the merged video file. MKV and MP4 can be played on PC, TV and phone, TS is the receiver recording format.')))
		if has_serviceapp():
			self.list.append((_('Media player:'),
				config.plugins.YouTube.player,
				_('Specify the player which will be used for YouTube media playback.')))
		self['config'].list = self.list

	def cancel(self):
		self.login = None
		self.keyCancel()

	def ok(self):
		if self['config'].getCurrent()[1] == config.plugins.YouTube.downloadDir:
			from .YouTubeDownload import YouTubeDirBrowser
			self.session.openWithCallback(self.downloadPath,
				YouTubeDirBrowser, download_dir())
		elif self.mergeFiles != config.plugins.YouTube.mergeFiles.value:
			if self.mergeFiles:
				self.session.openWithCallback(self.removeCallback,
					MessageBox, _('You have disabled the merge of downloaded files.\nInstalled FFmpeg is no longer necessary.\nDo you want to remove FFmpeg?'))
			elif has_ffmpeg():  # e.g. part of the image: nothing to install
				self.keySave()
			else:
				self.session.openWithCallback(self.installCallback,
					MessageBox, _('To merge downloaded files FFmpeg will be installed.\nFFmpeg can take a lot of space!\nDo you want to continue?'))
		else:
			self.keySave()

	def runConsole(self, command):
		""" Save, run command in a Console and close this screen after it:
		closing it while the Console is on top would close the wrong screen """
		from Screens.Console import Console
		for entry in self['config'].list:
			entry[1].save()
		configfile.save()
		self.session.openWithCallback(self.consoleClosed, Console, cmdlist=[command])

	def consoleClosed(self, *args):
		self.close()

	def removeCallback(self, answer):
		if answer:
			self.runConsole('opkg remove --autoremove ffmpeg')
		else:
			self.keySave()

	def installCallback(self, answer):
		if answer:
			self.runConsole('opkg update && opkg install ffmpeg')
		else:
			config.plugins.YouTube.mergeFiles.value = False

	def downloadPath(self, res):
		if res:
			config.plugins.YouTube.downloadDir.value = res
		if hasattr(self['config'], 'invalidateCurrent'):
			self['config'].invalidateCurrent()

	def startupCallback(self, answer):
		if answer:
			self.session.openWithCallback(self.warningCallback,
				MessageBox, _('To log in, open the Google home page in a web browser and enter the code!\nDo you have Internet access on another device now, so that we can continue?'))

	def warningCallback(self, answer):  # pragma: no cover
		if not answer:
			self.login = config.plugins.YouTube.login.value = False
		else:
			from .OAuth import OAuth
			self.splitTimer = eTimer()
			self.splitTimer.timeout.callback.append(self.splitTimerStop)
			self.oauth = OAuth()
			url, user_code = self.oauth.get_user_code()
			if user_code:
				msg = _('Go to %s\nand enter the code %s') % (url, user_code)
				print('[YouTube] ', msg)
				self.mbox = self.session.openWithCallback(self.mboxClosed,
						MessageBox, msg, MessageBox.TYPE_INFO)
				self.splitTimer.start(self.oauth.retry_interval * 1000, True)
			else:
				print('[YouTube] Error in OAuth!')
				self.session.open(MessageBox, ERROR_WARNING, MessageBox.TYPE_INFO, timeout=5)

	def mboxClosed(self, *args):
		""" The user closed the code message: the code is still awaited """
		self.mbox = None

	def splitTimerStop(self):  # pragma: no cover
		# Here we waiting until the user enter a code
		if not self.oauth:
			return
		refresh_token, retry_interval = self.oauth.get_new_token()
		if retry_interval:
			self.splitTimer.start(retry_interval * 1000, True)
			return
		if self.mbox:
			self.mbox.close()
		self.splitTimer = None
		self.oauth = None
		if refresh_token:
			print('[YouTube] Get refresh token')
			config.plugins.YouTube.refreshToken.value = refresh_token
			config.plugins.YouTube.refreshToken.save()
		else:  # denied or the code expired
			self.login = config.plugins.YouTube.login.value = False
			self.session.open(MessageBox, ERROR_WARNING, MessageBox.TYPE_INFO, timeout=5)

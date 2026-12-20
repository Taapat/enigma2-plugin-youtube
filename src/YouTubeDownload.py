from __future__ import print_function

import os
import sys

from enigma import eTimer
from Components.ActionMap import ActionMap
from Components.FileList import FileList
from Components.Sources.List import List
from Components.Sources.StaticText import StaticText
from Components.Task import Task, Job, job_manager
from Screens.Screen import Screen
from Tools.Downloader import downloadWithProgress

from . import _, screenwidth, svg_skin


# not allowed in file names on FAT and NTFS
RESERVED_CHARS = u'\\/:*?"<>|'
MAX_NAME_BYTES = 200  # room for "_suburi.mp4.meta" within 255 bytes


def safe_filename(title, fallback):
	""" A file name from the title which is valid on every file system,
	the fallback (video id) when nothing is left of the title """
	if isinstance(title, bytes):
		title = title.decode('utf-8', 'ignore')
	name = u''.join(u'-' if c in RESERVED_CHARS or ord(c) < 32 else c for c in title or u'')
	# the quote would break the merge command line
	name = name.replace(u"'", u'\u2019').strip(u' .')
	name = name.encode('utf-8')[:MAX_NAME_BYTES].decode('utf-8', 'ignore').strip(u' .')
	if not name:
		name = u'%s' % fallback
	if sys.version_info[0] == 2:  # paths are utf-8 str
		name = name.encode('utf-8')
	return name


def active_downloads():
	""" True while a video download of this plugin is waiting or running """
	return any(isinstance(job, DownloadJob) for job in job_manager.getPendingJobs())


class YouTubeDirBrowser(Screen):
	def __init__(self, session, download_dir):
		Screen.__init__(self, session)
		self.skinName = ['YouTubeDirBrowser', 'FileBrowser']
		self.title = _('Please select the download directory')
		self['key_red'] = StaticText(_('Cancel'))
		self['key_green'] = StaticText(_('Use'))
		if not os.path.exists(download_dir):
			download_dir = '/'
		self.filelist = FileList(download_dir, showFiles=False)
		self['filelist'] = self.filelist
		self['FilelistActions'] = ActionMap(['SetupActions', 'ColorActions'], {
				'cancel': self.cancel,
				'red': self.cancel,
				'ok': self.ok,
				'green': self.use}, -2)

	def ok(self):
		if self.filelist.canDescent():
			self.filelist.descent()

	def use(self):
		""" The selected directory; on the ".." entry the current one """
		current_dir = self.filelist.getCurrentDirectory()
		dir_name = self.filelist.getFilename()
		if current_dir is None:  # the list of mount points
			if dir_name:
				self.close(dir_name)
		elif self.filelist.canDescent() and dir_name and len(dir_name) > len(current_dir):
			self.close(dir_name)
		else:
			self.close(current_dir)

	def cancel(self):
		self.close(False)


class DownloadJob(Job):
	def __init__(self, url, outputfile, title, merge_format=None):
		""" merge_format: container to merge a DASH video with its audio
		into, chosen when the download starts; None keeps both files """
		Job.__init__(self, title)
		DownloadTask(self, url, outputfile, merge_format)


class DownloadTask(Task):
	def __init__(self, job, url, outputfile, merge_format=None):
		Task.__init__(self, job, _('Downloading'))
		self.url = url
		self.outputfile = outputfile
		self.merge_format = merge_format
		self.totalSize = 0
		self.download = None
		self.task_finished = False

	def run(self, callback):
		self.callback = callback
		self.download = downloadWithProgress(self.url, self.outputfile)
		self.download.addProgress(self.downloadProgress)
		self.download.start().addCallback(self.downloadFinished)\
			.addErrback(self.downloadFailed)

	def abort(self, *args):
		print('[YouTubeDownload] Abort download')
		if self.download is None:  # not started yet
			Task.abort(self, *args)
			return
		try:
			self.download.stop()
		except Exception as e:
			print('[YouTubeDownload] Error stop download', e)
		self.removePartialFile()
		self.finishTask(1)

	def finishTask(self, returncode):
		""" The job goes on once: after abort the errback comes too """
		if not self.task_finished:
			self.task_finished = True
			Task.processFinished(self, returncode)

	def downloadProgress(self, currentbytes, totalbytes):
		if totalbytes > 0:
			self.progress = max(0, min(100, int(currentbytes * 100.0 / totalbytes)))
			self.totalSize = totalbytes

	def removePartialFile(self):
		""" A broken audio file must not be merged with the video later """
		try:
			if os.path.exists(self.outputfile):
				os.remove(self.outputfile)
		except OSError as e:
			print('[YouTubeDownload] Error delete partial file', e)

	def downloadFinished(self, result):
		self.finishTask(0)
		if not self.outputfile.endswith('_suburi.mp4') or not self.merge_format:
			return
		audio = '%s.m4a' % self.outputfile[:-11]
		if not os.path.exists(audio):
			print('[YouTubeDownload] No audio file, video is not merged')
			return
		merged = '%s.%s' % (self.outputfile[:-11], self.merge_format)
		if os.path.exists(merged):
			return
		extra = ' -movflags +faststart' if self.merge_format == 'mp4' else ''
		from Components.Console import Console

		def q(path):
			return "'%s'" % path.replace("'", "'\\''")
		Console().ePopen('ffmpeg -loglevel error -i %s -i %s -map 0:v:0 -map 1:a:0 -c copy%s %s' % (
			q(self.outputfile), q(audio), extra, q(merged)), self.mergeCompleted)

	def mergeCompleted(self, result, retval, extra_args=None):  # NOSONAR ePopen callback signature
		merged = '%s.%s' % (self.outputfile[:-11], self.merge_format)
		if retval == 0 and os.path.exists(merged) and os.path.getsize(merged) > 0:
			try:
				os.remove(self.outputfile)
				os.remove('%s.m4a' % self.outputfile[:-11])
			except OSError as e:
				print('[YouTubeDownload] Error delete file', e)
		else:
			print('[YouTubeDownload] Merge failed', retval, result)
			try:
				if os.path.exists(merged):
					os.remove(merged)
			except OSError as e:
				print('[YouTubeDownload] Error delete file', e)

	def downloadFailed(self, failure_instance=None, error_message=''):
		print('[YouTubeDownload] Video download failed')
		if error_message == '' and failure_instance is not None:
			error_message = failure_instance.getErrorMessage()
			print('[YouTubeDownload] error', str(error_message))
		self.removePartialFile()
		self.finishTask(1)


DOWNLOAD_LIST_SKIN = """<screen position="center,center" size="720*f,370*f">
		<widget source="list" render="Listbox" position="center,30*f" size="690*f,270*f" \
			scrollbarMode="showOnDemand" >
			<convert type="TemplatedMultiContent" >
				{"template": [
					MultiContentEntryText(pos=(5*f,1), size=(270*f,22*f), \
						font=0, flags=RT_HALIGN_LEFT, text=1),  # Title
					MultiContentEntryText(pos=(280*f,1), size=(120*f,22*f), \
						font=0, flags=RT_HALIGN_RIGHT, text=2),  # State
					MultiContentEntryProgress(pos=(410*f,4*f), size=(100*f,22*f), \
						percent=-3), # Progress
					MultiContentEntryText(pos=(520*f,1), size=(80*f,22*f), \
						font=0, flags=RT_HALIGN_LEFT, text=4),  # Percentage
					MultiContentEntryText(pos=(600*f,1), size=(86*f,22*f), \
						font=0, flags=RT_HALIGN_RIGHT, text=5),  # Size
					],
				"fonts": [gFont("Regular",20*f)],
				"itemHeight": 30*f}
			</convert>
		</widget>
		<ePixmap position="center,323*f" size="140*f,40*f" pixmap="skin_default/buttons/red.svg" \
			transparent="1" alphatest="blend" scale="1" />
		<widget source="key_red" render="Label" position="center,328*f" zPosition="2" \
			size="140*f,30*f" valign="center" halign="center" font="Regular;22*f" transparent="1" />
		</screen>"""


class YouTubeDownloadList(Screen):
	if screenwidth == 'svg':
		skin = svg_skin(DOWNLOAD_LIST_SKIN)
	elif screenwidth == 1920:
		skin = """<screen position="center,center" size="945,555">
				<widget source="list" render="Listbox" position="center,45" size="900,405" \
					scrollbarMode="showOnDemand" >
					<convert type="TemplatedMultiContent" >
						{"template": [
							MultiContentEntryText(pos=(15,1), size=(465,33), \
								font=0, flags=RT_HALIGN_LEFT, text=1), # Title
							MultiContentEntryText(pos=(345,1), size=(225,33), \
								font=0, flags=RT_HALIGN_RIGHT, text=2), # State
							MultiContentEntryProgress(pos=(585,6), size=(150,33), \
								percent=-3), # Progress
							MultiContentEntryText(pos=(750,1), size=(120,33), \
								font=0, flags=RT_HALIGN_LEFT, text=4), # Percentage
							],
						"fonts": [gFont("Regular",30)],
						"itemHeight": 45}
					</convert>
				</widget>
				<ePixmap position="center,484" size="210,60" pixmap="skin_default/buttons/red.png" \
					transparent="1" alphatest="on" scale="1" />
				<widget source="key_red" render="Label" position="center,485" zPosition="2" \
					size="210,60" valign="center" halign="center" font="Regular;33" transparent="1" />
				</screen>"""
	else:
		# the same screen with pixel sizes and png buttons
		skin = DOWNLOAD_LIST_SKIN.replace('*f', '').replace('.svg', '.png').replace('"blend"', '"on"')

	def __init__(self, session):
		Screen.__init__(self, session)
		self.title = _('Active video downloads')
		self['key_red'] = StaticText(_('Exit'))
		self['list'] = List([])
		self['actions'] = ActionMap(['SetupActions', 'ColorActions'], {
				'cancel': self.close,
				'ok': self.ok,
				'red': self.close}, -2)
		self.onLayoutFinish.append(self.updateDownloadList)
		self.onClose.append(self.cleanVariables)
		self.progressTimer = eTimer()
		self.progressTimer.callback.append(self.updateDownloadList)

	def cleanVariables(self):
		self.progressTimer.stop()
		del self.progressTimer

	def updateDownloadList(self):
		self.progressTimer.stop()
		download_list = []
		for job in job_manager.getPendingJobs():
			if not job.tasks:
				continue
			# after the last task current_task is behind the list
			task = job.tasks[min(job.current_task, len(job.tasks) - 1)]
			total_size = ''
			if getattr(task, 'totalSize', 0) > 0:
				total_size = _('%.1fMB') % (task.totalSize / 1000000.0)
			download_list.append((job, '%s ...' % job.name, job.getStatustext(),
				int(task.progress), '%s%%' % str(task.progress), total_size))
		self['list'].list = download_list
		if download_list:
			self.progressTimer.startLongTimer(1)

	def ok(self):
		current = self['list'].getCurrent()
		if current:
			from Screens.TaskView import JobView
			self.session.open(JobView, current[0])

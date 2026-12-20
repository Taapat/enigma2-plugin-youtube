import gettext
import re

from os import environ, path

from Components.Language import language
from Tools.Directories import resolveFilename, SCOPE_PLUGINS


def locale_init():
	try:
		environ["LANGUAGE"]
	except KeyError:  # On old images LANGUAGE environment is not set
		environ["LANGUAGE"] = language.getLanguage()[:2]
	gettext.bindtextdomain(
		"YouTube",
		resolveFilename(SCOPE_PLUGINS, "Extensions/YouTube/locale")
	)


def _(txt):
	t = gettext.dgettext("YouTube", txt)
	if t == txt:
		t = gettext.gettext(txt)
	return t


def ngettext(singular, plural, n):
	t = gettext.dngettext("YouTube", singular, plural, n)
	if t in (singular, plural):
		t = gettext.ngettext(singular, plural, n)
	return t


locale_init()
language.addCallback(locale_init)


try:
	# Check functions for full svg and scaling support
	from enigma import loadSVG  # noqa: F401
	from skin import applySkinFactor  # noqa: F401
	screenwidth = 'svg'
except ImportError:
	from enigma import getDesktop
	screenwidth = getDesktop(0).size().width()
	if not screenwidth:
		screenwidth = 720
	elif screenwidth > 1920:
		# There is no fixed WQHD/UHD skin, the FHD one is the closest
		screenwidth = 1920
	elif 1280 < screenwidth < 1920:
		screenwidth = 1280


def svg_skin(skin):
	""" The svg skin for this image: openATV reads no skin factor in
	itemHeight and has the key graphics as png only, these scale as well """
	from skin import applySkinFactor
	skin = re.sub(r'itemHeight="(\d+)\*f"',
		lambda m: 'itemHeight="%d"' % applySkinFactor(int(m.group(1))), skin)
	if path.isfile('/usr/share/enigma2/skin_default/buttons/red.svg'):
		return skin
	return re.sub(r'(skin_default/buttons/\w+)\.svg', r'\1.png', skin)

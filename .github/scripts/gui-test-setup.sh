#!/bin/bash
# Prepare an enigma2 source tree in ./enigma2 for test/try_plugin.py (run from
# the repository root after the image's enigma2 was checked out to ./enigma2):
# link the plugin in and patch the parts that need real hardware or files of
# a box. Usage: gui-test-setup.sh <image owner> <branch>
#   e.g. gui-test-setup.sh openatv master
set -eu
owner=$1
branch=$2
SUDO=$(command -v sudo || true)

ln -s ../../../../../src enigma2/lib/python/Plugins/Extensions/YouTube

# the older images take the parsed skin, the newer ones its root
case "$owner $branch" in
	"OpenPLi release-6.2"|"openatv 6.4"|"Taapat bh") ;;
	*) sed -i 's/, domStyle, /, domStyle.getroot(), /g' enigma2/lib/python/skin.py ;;
esac

if [[ "$owner" = openatv ]] || [[ "$owner" = OpenViX ]]; then
	cp test/RcModel.py enigma2/lib/python/Components
	cp test/skin_display.xml ./
	$SUDO mkdir -p /var/lib/opkg/info
	sed -i 's/\/home/./g' enigma2/lib/python/Components/UsageConfig.py
	sed -i 's/config.crash.pystackonspinner.addNotifier/# config.crash.pystackonspinner.addNotifier/g' enigma2/lib/python/Components/UsageConfig.py
	cat > enigma2/enigma.info <<-EOF
		model=dm900
		architecture=arm
		socfamily=bcm7376
		brand=vu
		displaytype=lcd
		mtdrootfs=hdd
		displaymodel=vu
		machinebuild=vu
		imagetype=developer
		hdmifhdin=no
		avjack=no
		rca=no
		scart=no
		scartyuv=no
		yuv=no
		oe=OE-Alliance 5.4
		mtdblack=sda
	EOF
fi

if [[ "$owner" = OpenViX ]]; then
	cp test/skin_display.xml enigma2/data/skin_user.xml
	sed -i 's/\/root/./g' enigma2/lib/python/Components/UsageConfig.py
	sed -i 's/\/usr/./g' enigma2/lib/python/Components/UsageConfig.py
	sed -i 's/addNotifier(iAVSwitch/addNotifier(iAVSwitch.setPolicy169) #/g' enigma2/lib/python/Components/AVSwitch.py
	sed -i 's/instance, eListbox/instance, type(eListbox)/g' enigma2/lib/python/Components/GUIComponent.py
	sed -i 's/self.timer = eTimer()/self.timer = eTimer()\n\t\tself.epgQuery = eEPGCache.getInstance().lookupEventTime\n\t\tself.__service = None/g' \
		enigma2/lib/python/Components/Sources/EventInfo.py
fi

# language list of these images is generated at build time
case "$owner $branch" in
	"OpenPLi develop"|"OpenPLi release-9.1"|"OpenViX Developer")
		(cd enigma2/data && python convert-iso-639-3.py) ;;
esac

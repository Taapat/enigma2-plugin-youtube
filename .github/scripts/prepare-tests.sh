#!/bin/sh
# Make src/ importable without enigma2 for the pytest run (run from the
# repository root, changes the working tree - CI checkouts only):
# src/__init__.py sets up enigma2's gettext, YouTubeVideoUrl.py reads three
# config values; they become fixed test values. Some test videos are forced
# through the watch page / without DASH to cover those code paths.
set -e
echo "" > src/__init__.py
sed -i 's/from Components/# from Components/g' src/YouTubeVideoUrl.py
sed -i 's/config.plugins.YouTube.maxResolution.value/"22"/g' src/YouTubeVideoUrl.py
sed -i 's/config.plugins.YouTube.useDashMP4.value/video_id not in ("bWgPKTOMoSY", "YDvsBbKfLPA")/g' src/YouTubeVideoUrl.py
sed -i 's/!= video_id/!= video_id or video_id in ("bWgPKTOMoSY", "YDvsBbKfLPA", "Q_Nf4YoYY7E")/g' src/YouTubeVideoUrl.py
sed -i 's/config.plugins.YouTube.searchLanguage.value/"en"/g' src/YouTubeVideoUrl.py

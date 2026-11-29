#!/usr/bin/env bash
# Render a new, fabricated tour from the aligned English recording. Never touches a compositor.
set -eu -o pipefail
: "${MAKE_VIDEO:?set MAKE_VIDEO to the installed make-video directory}"
if [[ $# != 3 ]]; then echo 'usage: render.sh AUDIO_DIR NEW_WORK_DIR NEW_OUTPUT.mp4' >&2; exit 2; fi
src=$(cd "$(dirname "$0")" && pwd); audio=$(realpath "$1"); work=$(realpath -m "$2"); dst=$(realpath -m "$3")
[[ ! -e $dst && ! -L $dst ]] || { echo 'output exists' >&2; exit 2; }
mkdir "$work"; cd "$work"
python3 "$src/compose.py" "$audio/timing.json" page.html
python3 "$src/sound.py" "$audio/timing.json" bed.wav
duration=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["duration"])' "$audio/timing.json")
node "$MAKE_VIDEO/scripts/capture.mjs" page.html --fps 24 --size 1280x720 --duration "$duration" --out silent.mp4 --workers "${WORKERS:-3}"
python3 "$MAKE_VIDEO/scripts/finish.py" --video silent.mp4 --voice "$audio/voice.wav" --music bed.wav --music-db "${MUSIC_DB:--4}" --crf 17 --out mixed.mp4 > finish.json
# Remove free-text metadata without another lossy encode. Captions are part of the picture.
ffmpeg -n -loglevel error -i mixed.mp4 -map 0:v:0 -map 0:a:0 -map_metadata -1 -map_chapters -1 -c copy -fflags +bitexact -flags:v +bitexact -flags:a +bitexact -movflags +faststart "$dst"
ffmpeg -v error -xerror -i "$dst" -f null -
cat finish.json

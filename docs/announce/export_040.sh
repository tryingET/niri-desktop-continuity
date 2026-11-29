#!/usr/bin/env bash
# Usage: bash export_040.sh DIRECTOR_ENGINE DIRECTOR_CHECKOUT NEW_BUILD_DIR OUTPUT_DIR
# The final outputs must not already exist. No live desktop or network required.
set -euo pipefail
engine=$(realpath "$1")
checkout=$(realpath "$2")
mkdir "$3"
out=$(realpath "$3")
mkdir -p "$4"
dest=$(realpath "$4")
script=$(cd "$(dirname "$0")" && pwd)
python3 "$script/build_040.py" "$checkout" "$out"
"$engine" html check "$out/tour.html" > "$out/compile.json"
"$engine" check "$out/tour.html" --every .25 > "$out/check.json"
"$engine" render "$out/tour.html" -o "$out/master.mp4" > "$out/master.log" 2>&1
# Split on frame boundaries before x264 encoding: each excerpt starts on its own I-frame.
export_cut() {
    local name=$1 first=$2 end=$3
    local input="$out/master.mp4" destfile="$dest/niri-desktop-continuity-0.4.0${name}.mp4"
    ffmpeg -nostdin -loglevel error -n -i "$input" -vf "trim=start_frame=$first:end_frame=$end,setpts=PTS-STARTPTS,scale=in_range=full:out_range=tv,format=yuv420p" \
      -map 0:v:0 -an -c:v libx264 -threads 4 -preset slow -crf 17 -profile:v high "$out/encode${name}.mp4"
    ffmpeg -nostdin -loglevel error -n -i "$out/encode${name}.mp4" -map 0:v -c copy -map_metadata -1 \
      -fflags +bitexact -flags:v +bitexact -movflags +faststart "$destfile"
}
export_cut '' 0 936
export_cut '-hold' 0 216
export_cut '-ticket' 216 480
export_cut '-signal' 480 696
export_cut '-place' 696 936

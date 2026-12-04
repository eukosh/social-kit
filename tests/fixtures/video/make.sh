#!/bin/bash
# Rebuilds the video fixtures the shape probe is tested on (needs ffmpeg with libx264).
set -e
HERE="$(cd "$(dirname "$0")" && pwd)"
cd "$HERE"
ff() { ffmpeg -hide_banner -loglevel error -y "$@"; }
SRC=(-f lavfi -i)
X=(-c:v libx264 -preset ultrafast -pix_fmt yuv420p)
ff "${SRC[@]}" color=c=red:s=64x36:r=2:d=5 "${X[@]}" landscape.tmp.mp4
ff -display_rotation 90 -i landscape.tmp.mp4 -c copy rotated.mov
ff -display_rotation 270 -i landscape.tmp.mp4 -c copy -movflags +faststart rotated.mp4
rm landscape.tmp.mp4
ff "${SRC[@]}" color=c=red:s=64x36:r=2:d=5 "${X[@]}" moov-at-end.mp4
ff "${SRC[@]}" color=c=red:s=36x64:r=2:d=6 "${X[@]}" -g 2 -movflags frag_keyframe+empty_moov fragmented.mp4
ff "${SRC[@]}" color=c=red:s=36x64:r=2:d=4 "${SRC[@]}" anullsrc=r=8000:cl=mono -t 4 -map 1:a -map 0:v "${X[@]}" -c:a aac -b:a 8k audio-first.mp4
ff "${SRC[@]}" color=c=red:s=36x64:r=2:d=5 "${X[@]}" -video_track_timescale 1000000000 v1.tmp.mp4
python3 "$HERE/to_v1.py" v1.tmp.mp4 v1-boxes.mp4
rm v1.tmp.mp4
ff "${SRC[@]}" color=c=red:s=36x64:r=2:d=95 "${X[@]}" -g 2 -movflags frag_keyframe -frag_duration 1000000 fragmented-long.mp4
python3 "$HERE/add_mehd.py" fragmented-long.mp4 fragmented-mehd.mp4 95
for f in *.mp4 *.mov; do echo "== $f"; ffprobe -v error -show_entries stream=codec_type,width,height:stream_side_data_list:format=duration -of compact "$f"; done

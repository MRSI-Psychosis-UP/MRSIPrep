#!/usr/bin/env bash
# Render the MRSIPrep pipeline animation chapter by chapter, in parallel, and
# concatenate the chapters into one video.
#
#   ./render.sh            # 1080p60 -> mrsiprep_pipeline.mp4
#   QUALITY=l ./render.sh  # 480p15 preview
#   JOBS=4 ./render.sh     # parallel chapter renders (default 4)
#
# Needs manim (CE >= 0.19) with scipy and matplotlib, a LaTeX install and
# ffmpeg. With Pillow >= 11.3, manim 0.19.1 crashes on any image
# ("Invalid mode for data type"): use pillow < 11.3.
set -euo pipefail
cd "$(dirname "$0")"

MANIM=${MANIM:-manim}
QUALITY=${QUALITY:-h}
JOBS=${JOBS:-4}
OUT=${OUT:-mrsiprep_pipeline.mp4}
WORK=${WORK:-$(mktemp -d)}
SCENES=(Ch00Title Ch01Inputs Ch02Tissue Ch03SpikeFilter Ch04T1Correction Ch05Quality Ch06Registration
        Ch07PVC Ch08Parcellation Ch09Profiles Ch10Connectivity Ch11Reports)

# One media dir per scene: concurrent manim processes otherwise race on the
# shared Text/LaTeX SVG cache.
printf '%s\n' "${SCENES[@]}" | xargs -P "$JOBS" -I{} sh -c \
  "$MANIM -q$QUALITY --disable_caching --media_dir '$WORK/{}' mrsiprep_pipeline.py {} > '$WORK/{}.log' 2>&1 \
   && echo 'rendered {}' || { echo 'FAILED {} (see $WORK/{}.log)'; exit 255; }"

: > "$WORK/list.txt"
for s in "${SCENES[@]}"; do
  f=$(find "$WORK/$s/videos" -name "$s.mp4" | head -1)
  echo "file '$f'" >> "$WORK/list.txt"
done
ffmpeg -v error -y -f concat -safe 0 -i "$WORK/list.txt" -c copy "$OUT"
echo "wrote $OUT ($(ffprobe -v error -show_entries format=duration -of csv=p=0 "$OUT") s)"

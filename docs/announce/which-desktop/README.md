# Which desktop comes back?

[Watch the MP4](../which-desktop.mp4). A nine-scene English film for someone about to use
`NDC restore`. Paper ticket A is the capture held for the login; B is a newer timer save.
They differ in letter, label, outline and illustration as well as colour. The same two-note
figure accompanies A both times. B gets a different sound. When nothing launches, there is no
launch sound. Open captions and illustrated command lines carry the story with audio muted.

## Production, not product dependencies

- `script.json`: one sentence, one picture cue, one unique anchor word per scene.
- `voice.py`: generate speech locally with a fictional English VoiceDesign reference and
  Qwen3-TTS. Independently recognize the recordings with faster-whisper; reject unmatched
  words. The accepted timings include pauses; they are not based on characters per second.
- `picture.html`, `compose.py`: frame-seekable HTML/SVG rendered in **real Chromium**. The
  compiler refuses stale scripts, ambiguous picture cues and invalid word intervals.
- `sound.py`: original stereo score and effects driven by the aligned anchor words.
- `render.sh`: capture with the `make-video` Chromium helper, duck the score under the voice,
  finish with FFmpeg, strip free-text metadata without re-encoding, and decode-check the file.

Start with a new private audio directory. The optional voice and alignment interpreters need
Qwen3-TTS with GPU support and faster-whisper respectively. Provide local model directories
and an appropriate synthetic voice card. Never substitute a recording of a real person.
Use the same working directory for synthesis and alignment; if a hearing disagrees, inspect
and replace only the rejected take before realigning. From this directory:

```sh
"$TTS_PYTHON" voice.py synth "$AUDIO" --model "$TTS_MODEL" --card "$FICTIONAL_CARD"
"$ALIGN_PYTHON" voice.py align "$AUDIO" --model "$WHISPER_MODEL"
MAKE_VIDEO="$MAKE_VIDEO_SKILL" ./render.sh "$AUDIO" "$NEW_WORK_DIR" "$NEW_OUTPUT_MP4"
```

The last step needs Node, Chromium, Python and FFmpeg. The work directory and output MP4 must
not already exist. Rendering from the measured timeline and speech WAV does not require a
GPU. The film opens no desktop windows, reads no snapshots and does not invoke NDC. Keep
model weights, working audio, timing reports and renders-in-progress out of the repository.

# Cripedit 2.0
Cripedit is a Linux-first offline video editor built with Python, CustomTkinter, a Tkinter Canvas timeline, and FFmpeg.

## Requirements

- Python 3.11+
- FFmpeg and FFprobe installed on the system
- CustomTkinter and Pillow in the virtual environment

## Quick start

Windows:

```bat
run.bat
```

Linux/macOS:

```bash
chmod +x run.sh
./run.sh
```

Both launch scripts use an existing `.venv`/`venv` when available and check Python, dependencies, FFmpeg, and FFprobe before starting. Install dependencies with `python -m pip install -r requirements.txt` (use `py -3` on Windows) if needed.

## First-phase features

- Three default tracks: VIDEO 1, AUDIO 1, and TEXT 1
- Add unlimited VIDEO, AUDIO, and TEXT lanes from the timeline toolbar
- STT transcription creates editable subtitle clips on the selected text lane
- Sequential video clips stay on VIDEO 1, with embedded audio preserved
- Explicitly detach embedded audio to AUDIO 1 without creating extra tracks
- Import and edit multiple audio clips, including waveform, volume, and fades
- Add and edit timeline text with font, colors, opacity, alignment, position, and duration
- Preview timed text overlays and render them into exports
- Select, move, trim, split, undo, and redo timeline clips
- Shared ruler/playhead, zoom, and horizontal scrolling
- Frame-based timeline model shared by preview and FFmpeg export
- Direct Preview selection, move, resize, rotate, and transform inspection
- Background FFmpeg frame decoding with bounded buffering, seek support, and rendered-FPS reporting
- FFmpeg MP4 rendering; no Canvas screenshots are used as video output
- New Project presets for YouTube, Shorts, TikTok, Reels, Stories, Portrait, and Square formats
- Custom resolution, FPS, display aspect ratio, background color, and audio sample rate
- Aspect-ratio selection updates portrait, landscape, and square project dimensions
- Inspector controls are grouped into Clip, Transform, Audio, Chroma, Text, and Effects tabs
- Interface language can be switched between Uzbek, English, and Russian from the top bar
- AI Transcription can create editable timestamped transcripts from audio/video, export TXT/SRT/VTT, and add subtitle clips to the timeline
- AI Cut uses Google Gemini to find unnecessary sections in a selected video clip, remove them, and ripple later timeline clips; the operation can be undone
- Transcription runs locally with faster-whisper; install its optional dependencies with `python -m pip install -r requirements-transcription.txt`. Pick a model size in the transcription window; the first run downloads it, so no API key is needed. A local model folder can be selected for offline use.
- Effects catalog covers 30 video, 45 text, and 15 image effects with search, category filters, per-clip intensity, reset/remove, undo/redo, and Preview rendering
- CripEdit projects can be saved and reopened as `.cripedit` files, including clip effects
- The Effects panel labels effects that have an FFmpeg export implementation; effects marked “Preview only” are not applied during export
- Project Settings can change formats without removing clips; timeline timing is preserved across FPS changes
- Project-aware Fit to Window and Original Size preview modes with visible format bounds
- Export controls for MP4/MOV, H.264/H.265, video bitrate, audio codec, audio bitrate, and sample rate

## Notes

This is a practical first-stage implementation, not a full CapCut replacement. Several catalog effects are still Preview-only; the panel identifies these rather than implying they are exported.

AI Transcription requires FFmpeg and the optional `faster-whisper` package. Install it with `python -m pip install -r requirements-transcription.txt`, then choose a model size in the transcription window. The selected model is downloaded and cached on its first use; this requires an internet connection but no API key. To work offline, select an already downloaded local model folder instead. Model accuracy varies with language, recording quality, and model size. Speaker separation is not provided by the current transcription backend.

AI Cut requires the Google Gemini API package from `requirements.txt` and a Gemini API key. Select one video clip and choose **AI Cut**; the selected video is uploaded to Google for analysis. Enter the key in the dialog or set `GEMINI_API_KEY` in the environment. The key is not saved in the project. Later timeline clips are moved earlier to close removed sections, and Undo restores the previous timeline.

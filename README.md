# Khmer AI Voice Studio

A professional desktop application (PyQt6) for translating text, audio and
video into **Khmer**, with natural AI voice generation and subtitle/video
dubbing — built on Faster-Whisper, Deep Translator, Edge-TTS/Coqui TTS and
FFmpeg, backed by SQLite.

![theme](https://img.shields.io/badge/theme-dark%20%2F%20light-7fc7ff)

---

## ✨ Features

| Module | What it does |
|---|---|
| **Dashboard** | KPI cards (projects, translations, voices, exports) + recent activity |
| **Text Translator** | Any supported language → Khmer, side-by-side view, copy/edit/save, searchable history |
| **Voice Generator** | Two original Microsoft Khmer voices: Piseth and Sreymom; adjustable speed & pitch |
| **Video & Subtitle Studio** | Import video → extract audio → transcribe (Whisper) → translate → generate Khmer voice per line → merge dubbed track → export MP4. Full subtitle table editor (search/replace, per-line regenerate), SRT/TXT import & export, log console, audio timeline |
| **Settings** | Dark/Light theme, default STT model & voice, clear history, open data folders |
| **Motion Banner Studio** | Six Promo templates, product images, Khmer title, phone/Page, animated preview, repeat timing, subtitle clearance and MP4 export. Independent from the existing Logo inspector. |

### Phone editing workspace and motion banners

The studio opens with a 9:16 preview on the left, stacked source/Khmer subtitle
rows in the center, the timeline below, and inspectors on the right. The project
menu still provides other pages and Ctrl+B opens navigation. Right-click a subtitle
to edit its source, keep original audio, regenerate its voice, duplicate or delete it.

In **Promo**, choose Modern White, Luxury Gold, Neon Glow, Glass, 3D Product or
Minimal. Upload one product image, or select several to cycle products. Set title,
phone, animation, speed, position, width and start/end time. The default is **Pop Up**,
**Bottom center**, **85%** width. Expand **Page, logo & repeat** for Facebook Page,
Khmer benefits text, an optional banner logo and repeat interval in minutes
(zero disables repetition). **Avoid subtitles** reserves space above a lower banner
in both preview and export. **Preview Banner** plays the animation even while the
video is paused. **Export Video** includes the banner with original or dubbed audio.

The separate **Logo** tab retains its upload, corner position, size, opacity and
timing controls. Banner timing can also be moved or trimmed on its timeline track
with Undo/Redo support. 3D Rotation is a stylized rotation of a flat image; it does
not reconstruct unseen sides of a product or load 3D models.

Hold **Alt** and drag the body of a **Motion Banner** clip to copy it to another
time. Each copy keeps the product, template and animation settings and has its own
timing. Move or trim copies normally, double-click a copy to enter exact times,
and use Delete, Ctrl+Z / Ctrl+Y to delete or undo/redo. Alt-click without dragging
does not create a copy. All copies appear in live playback and Export Video.

Drag a visible banner directly in the video preview to place it freely, including
in the black padding of the phone canvas. The Position field changes to **Custom
(drag)**; selecting a preset restores automatic placement. Each copied banner has
its own placement, and preview drags support Ctrl+Z / Ctrl+Y. With output size
**Original**, custom placement exports on a canvas matching the preview's aspect
ratio (up to 1080 pixels wide), using padding to preserve the source image.

**Upload Banner**, beside **Replace Image**, imports a finished PNG/JPG/WebP/BMP
banner from your device. It preserves the image's proportions and transparency
and uses the complete artwork in preview and export. Position, size, animation,
timing, repetition and Alt-drag copies remain available. Text/logo fields are
disabled while using finished artwork. Select a visual template or use Replace
Image to return to composing a banner from a product photo.

### Microsoft Khmer voices

All standard voice menus offer exactly two original Microsoft neural voices:

- **Piseth (ប្រុស)** — `km-KH-PisethNeural`
- **Sreymom (ស្រី)** — `km-KH-SreymomNeural`

These are the names in Microsoft's [supported voice list](https://learn.microsoft.com/en-us/azure/ai-services/speech-service/language-support).
Microsoft does not list a Khmer voice named Nimol. The app uses the actual
Microsoft voice IDs without substituting Kiri or local speakers. Edge speech
requires internet and `edge-tts>=7.4.1,<8`; no API key is needed.
Existing custom voice profiles remain available separately.

Subtitle generation runs up to eight requests in parallel, deduplicates
identical lines, and saves successful speech immediately. Generate again to
resume missing lines or reuse completed audio. Changing an unrelated Kiri key
does not invalidate Microsoft speech. Normal Voice Generator requests also
reuse this persistent cache. Speed, pitch and voice changes produce separate
cache entries; per-line Regenerate still explicitly requests fresh audio.

Interrupted Microsoft connections retry the complete passage with reduced
concurrency and backoff. Partial audio is discarded. A completed request with
no audio is treated as a passage failure and does not cancel other subtitle
lines. Each passage has bounded retries, and successful audio remains cached.

At default pitch, ready-to-play Microsoft MP3 audio is preserved without a
per-line loudness re-encode. This avoids an FFmpeg process for each generated
subtitle. Pitch adjustments and final audio/video assembly still process
audio when necessary. Network latency and service throttling affect total time.

### Auto Detect Speaker and burned subtitles

Enable **Auto Detect Speaker**, then click **Generate Voice**. The app analyzes
the original video's/audio's subtitle intervals with the local
[WeSpeaker model](https://huggingface.co/Wespeaker/wespeaker-voxceleb-resnet34-LM)
(CC BY 4.0), groups similar voices and assigns one synthesis voice per group.
The first group uses the selected AI Voice; subsequent groups use other voices
from the same provider. Single-speaker providers reuse that one voice. Cached
audio includes each row's assigned voice, so identical words spoken by different
speakers remain distinct. Detection is cached by source file and timings.
Hover the Voice cell to see its speaker group; double-click it to change the
assigned voice and use that row's **Generate** button to regenerate it.
This groups voices, without recognizing identities or cloning them. Noise,
overlaps, short lines and speaker changes within one subtitle can cause errors.

**Burn Subtitles into Video** applies to Preview Dubbed and Export Video.
Checked: outlined Khmer captions are rendered into frames. Unchecked: export
keeps a selectable subtitle track. Captions can be previewed/exported over the
original audio without generating a dub; generated speech is optional. Import
or transcribe subtitle lines first, then translate/edit their text as needed.

### Sound effects and timeline editing

Click **+ → Add sound effect** in the timeline, or drop WAV, MP3, M4A, AAC,
OGG, FLAC, WMA or Opus files onto it. Sound clips have separate tracks and can
overlap. Drag a clip to move it, drag either edge to trim it, and double-click
to set its volume, source trim, speed, fades, mute state and track (up to 16).
Edits preserve the original media files.

Select a sound clip and press **S** to split it at the playhead, **Ctrl+D** to
duplicate it, or **Delete** to remove it. **Ctrl+Z / Ctrl+Y** undo and redo timeline
edits. The chain button enables snapping; hold **Alt** while dragging to bypass it.
Subtitle and generated-voice blocks can also be dragged or trimmed to adjust their
shared subtitle timing; merge the voice track again after a timing change.

Sound effects play with the video transport. **Preview Dubbed** renders the full
mix, and **Export Video** includes the same sound edits, including when no AI voice
has been generated. Sounds extending past the video hold its final frame in the
rendered output. The **+** menu also saves/opens sound timelines as JSON (relative
links to the source audio files) and exports the timeline mix as WAV. Keep those
source files with the saved timeline. The microphone button starts/stops a new
recording using the system's default microphone, when one is available.

This is a dubbing and sound-editing timeline. Multi-video montage, transitions,
video keyframes, and CapCut project import/export are outside its current feature set.

### Short subtitles for each spoken phrase

Recognition defaults to **medium**, instead of tiny. Change the model and
**Source audio language** in **Subtitle Editor → •••**, or in **Settings →
Default Engines**. Both choices are saved and Settings changes apply to the open
studio. For Chinese narration, select **Chinese / 中文** to keep the recognizer
on the intended language. **large-v3** is also available; larger models need more
memory and processing time, and download on first use. Changing models reloads
the recognizer, so a previously loaded tiny model cannot override your choice.

**Transcribe SRT** requests word timestamps from Faster-Whisper and the OpenAI
Whisper fallback. It builds individual captions at sentence endings, pauses and
word boundaries, with a target maximum of six seconds and two lines of text.
Chinese, Khmer and Latin punctuation are supported. A 30-second recognition block
is separated into short rows using the words' actual start/end times. Existing
uploaded SRT files retain their original segmentation. Transcribe an existing
video again to replace old paragraph-sized rows. Adjacent fragments shorter than
1.2 seconds are joined within the same cue limits, without crossing sentence
endings or gaps over 0.3 seconds. Both recognition engines flag low-confidence,
possible non-speech and repetitive output as **Needs Review**; these markers
remain attached when fragments are joined. Recognition uses beam search and
resets text context between decoding windows to reduce repetition loops.

Faster-Whisper also checks transcript gaps of at least 1.6 seconds for speech.
Gaps containing at least 0.55 seconds of VAD-detected speech are decoded again,
with confidence and repetition filtering. Recovered word times stay within the
gap, and already decoded words are excluded to prevent overlapping recovery rows.
Unsupported zero-duration words at a recovered segment's end are omitted and
the retained text is marked **Needs Review**; final punctuation is preserved.
This addresses dialogue skipped at decoding-window boundaries in narration with
background music; it does not guarantee that every recognized word is correct.

**Settings → Default Engines → Speech recognition device** offers CPU (the
default) or NVIDIA GPU (CUDA), applied on the next transcription. CUDA needs a
compatible GPU and runtime; on Windows the app can find the project's installed
`.cache/seed_cuda_runtime/Lib/site-packages/torch/lib` DLLs automatically.
Faster-Whisper uses `int8_float16` for large CUDA models to reduce VRAM use.
The Python API keeps `SpeechToText(device="cpu")` as its default.

Long segments without usable word alignment report an error rather than inventing
equally spaced timings. Recognition and alignment still depend on the model and
audio quality; individual long words cannot be split without new timing evidence.
See [Faster-Whisper word timestamps](https://github.com/SYSTRAN/faster-whisper#word-level-timestamps)
and [Whisper alignment options](https://github.com/openai/whisper/blob/main/whisper/transcribe.py).

### Subtitle translation in the app or with Gemini web

After transcription, every subtitle appears in the table. Two buttons below it
translate **all** rows, including rows hidden by search:

- **១- បកប្រែក្នុងកម្មវិធី** uses the app's configured translation engines.
- **២- បកប្រែជាមួយ Gemini** splits subtitles into batches of **up to 100 lines**
  (1–100, 101–200, and so on) and opens Gemini web.
  The studio opens a dedicated Chrome/Edge window, fills the current batch and the
  Khmer translation instructions with native browser input, then checks that the
  entire prompt is present. **Press Enter for each batch** in Gemini to start translating.
  No browser extension or Gemini API key is needed.

Chrome or Edge must be installed. The studio uses its own persistent browser profile
under `.cache/gemini_browser`; sign in to Gemini in that window once if needed. Your
ordinary browser profile is not attached or read. Sign-in and welcome/consent screens
are completed by you. The studio waits for Gemini's editor before inserting text and
reports an error if it cannot verify the complete prompt. Browser policies may prevent
the local connection. The **Gemini help** link below the table explains the workflow.

Keep the desktop app running. Once Gemini finishes, the studio automatically reads
its complete JSON reply, validates it, and imports translations into their original
rows without pressing Copy. The next batch is filled in the **same Gemini chat**;
progress shows the batch number and line range. Cancel stops future batches and
keeps translations already imported.
If automatic reading or the browser connection fails, the current batch's complete
prompt remains on the clipboard.
Use **Open Gemini manually**, paste with Ctrl+V, then press Enter; automatic import
after Copy still works and prepares the next batch.

Each request includes unique row IDs, a request ID and millisecond timestamps.
Missing/duplicate rows, altered timestamps, malformed translation fields, incomplete
JSON, and replies for a table that has since changed leave the current batch untouched.
If a complete, aligned reply contains empty or untranslated dialogue, usable Khmer
rows are imported immediately and the remaining row numbers are shown below the table.
Existing text and audio for those pending rows are preserved. Ask Gemini to correct
the complete JSON reply; automatic reading or Copy imports the corrections and then
prepares the next batch. Cancel keeps translations already imported. Out-of-order
responses are mapped by ID. Original floating-point timestamps are retained exactly;
only translation text changes, and affected generated audio is invalidated.
Gemini's translation quality, sign-in, service limits and response-size limits still
apply. This preserves timing and row alignment; it cannot guarantee linguistic accuracy.

### Story narration / អានតាមសាច់រឿង

The Voice Generator defaults to **📖 Story (អានតាមសាច់រឿង)**. It uses the
script's punctuation to vary pitch and tempo gently: questions, exclamations,
ellipsis pauses, and paragraph breaks. Insert `|||` for a longer pause and
adjust **Pause (ms)**. The same pacing is applied before custom voice conversion.
Choose **Normal** for continuous reading without these extra delivery cues.

Speech preparation preserves dialogue punctuation and valid Khmer words,
expands numbers and decimal digits, and avoids inserting country prefixes into
the script. These rules improve pronunciation inputs; they are not a complete
Khmer spelling checker or a model that understands a story's emotions. Listen
to names and uncommon words before exporting. Edge delivery controls follow
the [edge-tts documentation](https://github.com/rany2/edge-tts#changing-rate-volume-and-pitch);
Kiri story delivery uses small local pitch/tempo adjustments.

### Clone your voice with Kiri TTS

1. In **Settings**, save your **Kiri TTS API Key** and open **Clone My Voice / Manage Profiles**.
2. Select **Kiri TTS API**, enter a unique voice name, then upload or record a clear
   6–30 second sample. Eight seconds is recommended; longer uploads are trimmed.
3. Click **Clone with Kiri & Save Profile**. This uploads your recording to your
   Kiri account; an active plan with API access and credits is required.
4. In **Voice Generator**, select the profile, enable **Use My Voice**, and generate.

The app stores the returned voice ID and reuses it for subsequent speech requests.
Kiri profiles need no OpenVoice model or Edge TTS. API failures are shown without
substituting a preset voice. Existing local profiles keep using OpenVoice V2;
select **OpenVoice V2 (local)** to create another local profile. Removing a profile
only removes it from this app; manage online clones in your Kiri dashboard.
After a creation timeout, check the dashboard before retrying to avoid duplicates.

API fields and limits follow the [Kiri documentation](https://www.kiritts.com/docs).

### VoxPocket Khmer voice cloning (experimental, optional)

The [VoxPocket-TTS-Khmer model](https://huggingface.co/muyleanging/VoxPocket-TTS-Khmer)
by Ing Muyleang is available as an optional local profile engine. The existing
Piseth/Sreymom defaults and saved OpenVoice, Seed-VC and Kiri profiles are retained.

1. Open **AI Voice → Manage Profiles** and select **VoxPocket Khmer (local, experimental)**.
2. Click **Set Up Voice Cloning**, or run `python scripts/setup_voxpocket.py`.
   Setup downloads the main checkpoint and installs VoxCPM in
   `.cache/voxpocket_runtime`; it does not upgrade packages in the studio's environment.
3. Upload a clean **6–9 second** recording (or use the 8-second Record button) and
   enter **exactly the words spoken in it**, in the recording's original language.
   Longer references are rejected for this provider so the transcript stays aligned.
4. Save the profile and select **Use My Voice**, or choose the saved profile in the
   Subtitle Studio voice menu before **Generate Voice**.

VoxPocket reads Khmer directly from the reference and transcript. It does not use
Edge or a separate Khmer VITS base voice. After setup, inference uses local files
only; a missing model raises a setup error without substituting another voice.
Subtitle batches serialize requests, and the worker keeps the model loaded between
lines. Speed, pitch and narration pacing use the existing audio processing controls.
Long inputs are split at sentence boundaries; individual sentences over 400
characters require additional punctuation. Model revision is pinned to
`7c4390ed1813b56a5b4c36d5ec29ee6d12eccbcb`, with VoxCPM `2.0.3` and its original
output sample rate read from the loaded model.

The model card lists Apache-2.0. The integration has automated routing, persistence
and audio pipeline tests; the actual checkpoint's pronunciation, speaker similarity
and Chinese-reference-to-Khmer quality still need listening tests with your samples.
Compare the same ten Khmer phrases and check each generated duration against its
SRT interval before choosing a default. Setup is a multi-GB download; GPU memory
requirements and CPU speed depend on your machine.

### Reliable, resumable subtitle voices

**Generate Voice** defaults to Fast (up to eight requests). Khmer VITS starts
the selected number together, sharing one model. Available CPU cores and GPU
memory can reduce that limit. Edge ramps up after healthy responses; Kiri stays
capped at two requests and local Coqui at one. In **Settings → Default Engines →
Generate Voice processing**, choose Fast (8, default), Fast (6), Balanced (4),
or Low load (2).
Completed audio is saved immediately under `audio/subtitle_cache/`; repeated lines share
one request. Running Generate Voice again, including after restarting the app,
reuses matching audio and requests only missing or changed lines. Cache matching
includes the script, voice, speed, pitch and engine configuration. A row's own
**Generate** button explicitly regenerates that row and updates its cached audio.

Longer passages start first to reduce the wait for the final unfinished row.
Concurrent requests for the same cached utterance share the completed result.
Kiri reuses one HTTP connection pool per worker throughout the batch; pools close
when the batch finishes, including failures. Existing cached voices remain reusable.

Subtitle batches own all Edge connection retries: each batch attempt sends one
request per phrase, with at most three batch attempts, instead of nesting four
provider attempts inside each batch attempt. Long subtitles divide the selected
request limit between workers, so parallel lines cannot each open eight more
requests. Standalone Edge synthesis allows at most two attempts.

Connection and rate-limit failures reduce concurrency immediately and retry the
missing passage after a shared cooldown. Healthy responses restore concurrency
gradually; repeated failures among recent responses keep the batch at one request.
Successful clips are saved before waiting for the cooldown.
HTTP `Retry-After` is respected; waits longer than one minute are deferred for a
later manual resume. A persistent outage gets only a bounded number of recovery
checks instead of sending every remaining subtitle to an unavailable service.
Invalid keys, exhausted credits and unconfirmed Kiri response timeouts stop new
requests. Downloads of already-created Kiri audio are retried at the existing
URL, without submitting another speech creation request.

An isolated failure is listed on its row while other rows continue. Edge
empty-audio responses trigger progressively smaller requests using the same
speaker. The completion dialog distinguishes failed requests from rows waiting
for service recovery, shows the real cause, and provides the full list under
**Show Details**. A diagnostic report is saved to
`audio/subtitle_cache/last_batch_report.json`, with API keys redacted.
Merge Audio requires speech for every nonempty row, so missing lines cannot
silently become gaps in the exported dub. Online service availability still
determines whether missing audio can be generated.

### Speech synchronized to subtitle times

Subtitle Studio now passes each row's **start and end** to the audio builder.
Every voice starts at its own subtitle start. Longer phrases use pitch-preserving
tempo adjustment to fit before the row ends or the next row starts, whichever
comes first. Short phrases keep their natural speed. Complete words, quiet
endings, interior pauses and gaps between scenes are preserved. Later rows never
accumulate timing drift from an earlier phrase.

Fitting automatically uses the tempo each row requires, including ratios above
2.5x. Chained pitch-preserving filters fit the complete phrase, and output length
is verified before publishing. Faster-than-2.5x rows are noted in the log; they
do not block the merge. Such lines sound fast; a shorter translation improves
readability. Existing synthesized/decoded audio is reused without new TTS requests.
Duplicate start times and invalid/out-of-video windows are still reported.
An explicit tempo limit remains available for programmatic callers.

Decoded/trimmed PCM and tempo-adjusted clips are cached by actual audio content and
available subtitle time. Preparation runs in parallel. Changing only timestamps
reuses synthesized speech; merging again reuses prepared audio without more FFmpeg
conversions. Repeated Generate Voice with an unchanged completed preview replays
it without rebuilding or remuxing the video. Per-row duration probes are skipped.

Voice Speed now applies to Kiri subtitle speech as well. Pitch adjustment first
normalizes the sample rate so 24 kHz Edge speech keeps its intended duration.
Only older clips affected by those delivery corrections rebuild once. Changing
voice, speed or pitch invalidates the current track while retaining cached files.
Re-export existing videos to apply corrected audio and subtitle timing.

### Scrolling the workspace

Click the small **◀ / ▶** handle beside the sidebar to hide or show the navigation
menu, or press **Ctrl+B**. The handle remains available while the menu is hidden;
the current workspace and video playback are retained.

Dashboard, Text Translator, Voice Generator, and Video & Subtitle Studio scroll
when their controls need more room than the window provides. Use the right-hand
scrollbar or the mouse wheel over the page background to move up/down. Click the
page background before using Page Up / Page Down. A bottom scrollbar appears
when controls need more width. The sidebar stays in place, and each page keeps
its scroll position when switching sections. Tables and text editors retain
their own scrolling; Settings continues to use its existing scroll area.

### Video size / platform aspect ratios

In **Video & Subtitle Studio → Video Size / សមាមាត្រ**, open the dark dropdown
to select **Original**, **Custom**, or a preset: 16:9, 4:3, 2.35:1, 2:1,
1.85:1, 9:16, 3:4, 5.8-inch, 1:1, and 4:5. Each preset shows a frame outline
and a platform or usage hint. The selected output dimensions appear beside it.
The 5.8-inch option represents a 9:19.5 phone canvas (900 × 1950 pixels);
physical screen size alone does not define an aspect ratio.

**Fit · Black bars** preserves the entire picture. **Fill · Center crop** fills
the canvas by cropping the center. **Custom** accepts even pixel dimensions from
16 to 4096 per side. **Original** retains the source size. Presets use fixed
pixel dimensions, so smaller sources may be upscaled.

Use **Preview Size** to render and play the selected format. **Export Resized
Video** retains original audio and needs no transcription or generated voice.
**Preview Dubbed**, **Export Video**, and **Export Masked Video** also use the
selected dimensions. Masks apply before resizing and new burned subtitles apply
afterward. Changing the size clears the previous video preview while retaining
generated voices and merged audio.

Platform names are format hints; upload duration and file limits still depend on
the destination. See [YouTube aspect ratios](https://support.google.com/youtube/answer/6375112)
and [TikTok vertical video guidance](https://ads.tiktok.com/business/library/Top_Tips_One_Pager_SMB.pdf).

### Automatic merge and video preview

Video Preview uses painted Qt video frames so the picture and caption overlay
remain visible while scrolling, resizing, or hiding/showing the sidebar. Both
sets of Play/Pause controls operate the video player, and the timeline displays
its actual position and duration. Playback errors appear below the preview and
in the log. This uses Qt's [video sink](https://doc.qt.io/qt-6/qvideosink.html)
and [frame painting](https://doc.qt.io/qt-6/qvideoframe.html#paint) APIs.

After **Generate Voice** completes every nonempty subtitle, the studio runs
**Merge Audio**, creates a temporary MP4 preview with the generated voice track,
and plays that video automatically. Khmer captions follow the player's playback
clock, including seeking. No intermediate success dialog or save
dialog is required. Regenerating an individual row follows the same sequence
when all other rows already have audio. Preview uses the same subtitle rendering
and blur order as export, and skips the expensive export loudness pass. A failed or missing row keeps the
completed voices available for retry before merging.

**Preview Dubbed** replays the prepared video; if only a merged WAV is available,
it prepares a video preview first. Preview files are separate from saved exports
and superseded previews are cleaned up. Use **Export Video** to choose where to
save the final video. **Burn Subtitles into Video** is enabled by default: outlined
Khmer phrases become part of both the preview and exported picture. Uncheck it
to attach a selectable subtitle track instead. A matching SRT sidecar is saved.
Exports are published only after FFmpeg succeeds, preserving an existing file if
encoding fails. Burned-in subtitles already present in the original video can
be covered using **Edit Masks**, as described below.

### Khmer phrase captions over Blur

Translate the subtitle rows into Khmer, or upload a Khmer SRT. Each phrase appears
at its row's start time and disappears at its end; pauses remain blank, and
seeking or pausing the video preserves the correct phrase. Overlapping rows stop
at the next row's start rather than showing two phrases at once.

Add a lower subtitle cover in **Edit Masks** and enable **បាំង Subtitle / Logo
(Blur)**. White Khmer text with a black outline is centered over that cover;
small corner-logo regions do not move the captions. Without a subtitle cover,
captions use the lower center of the picture. Placement follows portrait,
landscape, Fit padding, and Fill cropping.

Keep **Burn Subtitles into Video** checked, then use **Preview Dubbed** and
**Export Video**. Blur is applied first and captions last so the new text stays
sharp. The player does not draw a second overlay over a burned preview/export.
Translated rows can also be previewed over the source video before generating
voices. **Export Masked Video** remains the original-audio, covers-only export.

### Cover original subtitles, logos and watermarks

For videos you have permission to edit, open **Video & Subtitle Studio**, import
the video, then choose **កំណត់តំបន់បាំង / Edit Masks**.

1. Add **Subtitle (bottom)** or **Logo (top right)**. Add more regions to cover
   multiple areas (up to 12).
2. Select a region in the list and drag a rectangle over the video frame to
   replace its bounds. Left, Top, Width and Height also support precise percentage
   adjustments. Coordinates follow the displayed video, including portrait videos.
3. Choose **Blur** and adjust its strength, or **Solid black** for complete
   coverage. Blur may leave lettering recognizable. Both methods cover pixels;
   neither reconstructs the scene hidden beneath the original text or logo.
4. Change **Preview time** to inspect different scenes. **Compare original**
   shows the source frame. Frame previews run in the background using the same
   FFmpeg mask filters as export. Choose **Apply Masks** to save the regions, or
   Cancel to leave your settings unchanged.

The **បាំង Subtitle / Logo (Blur)** checkbox enables or disables all regions.
Masks apply throughout the entire video, before new burned-in Khmer captions,
and are included in **Preview Dubbed** and **Export Video**. Editing masks keeps
generated voices and the merged voice track; only the processed video must be
rebuilt. Importing a different video clears the regions to avoid misplaced covers.

Use **Export Masked Video** to export just the covers with the original audio,
without transcription, translation or generated voices. For a dubbed export,
continue with the normal Generate Voice / Export Video workflow. Both export
paths preserve the original file and only replace an existing output after
successful encoding. These edits do not remove copyright or guarantee any
platform's copyright detection result.

### Keep background music and sounds

In **Video & Subtitle Studio**, enable **Keep Background Music & Sounds (AI)**
and set **Background Volume** (default 50%). Preview and MP4 export mix the
generated Khmer voice with an AI-separated background track, reducing the
original spoken voice. Changing this setting keeps generated voices and only
requires a new preview/export. Uncheck it for the existing voice-only output.

Install optional dependencies with the same Python used to launch the app:

```powershell
python -m pip install -r requirements-background.txt
```

If you launch the app with `venv311`, install into that environment explicitly:

```powershell
.\venv311\Scripts\python.exe -m pip install -r requirements-background.txt
.\venv311\Scripts\python.exe main.py
```

Installing into a different Python environment does not enable separation in
the running app. Missing-dependency errors show the exact interpreter and
installation command for the app's environment.

The [Demucs model](https://github.com/facebookresearch/demucs) separates vocals
from the other sources. First use downloads model weights into `models/demucs/`
(an existing cached checkpoint is reused). Processing runs outside the GUI;
CPU separation can take several minutes. Separated stereo tracks are cached in
`audio/background_cache/` and reused across preview/export and volume changes.
AI separation is approximate: some original dialogue can remain, and some
ambient sounds or effects can be softened. Review the preview before exporting.
If separation fails, the app reports the error without replacing a previous export.

---

## 📁 Folder Structure

```
KhmerAIVoiceStudio/
│
├── assets/
│   ├── icons/
│   ├── images/
│   └── styles/            # style.qss (dark), style_light.qss (light) - light-blue accent buttons
│
├── database/
│   └── app.db              # created automatically on first run
│
├── audio/                  # generated/extracted audio
├── videos/                 # working video files
├── subtitles/               # generated .srt / .txt
├── exports/                # final exported deliverables
│
├── modules/
│   ├── speech_to_text.py     # Faster-Whisper (+ OpenAI Whisper fallback)
│   ├── translator.py         # Gemini Flash + Google Translate fallback
│   ├── text_to_speech.py     # Edge-TTS (+ Coqui TTS alt engine), pitch/speed via ffmpeg
│   ├── subtitle_generator.py  # SRT build / parse / export
│   ├── video_processor.py     # ffmpeg: extract audio, build dub track, mux video
│   ├── database_manager.py    # SQLite persistence layer
│   └── export_manager.py      # TXT / DOCX / PDF / media export
│
├── ui/
│   ├── main_window.py     # sidebar + stacked pages
│   ├── dashboard.py
│   ├── translator_page.py
│   ├── voice_page.py
│   ├── subtitle_page.py    # the main video-dubbing workspace
│   ├── settings_page.py
│   ├── widgets.py         # SidebarButton, DropZone, StatCard, ToastLabel
│   └── worker.py          # QThread wrapper so the UI never freezes
│
├── main.py
├── requirements.txt
└── README.md
```

---

## 🚀 Setup

### 1. Install system dependency: FFmpeg
- Windows: download from https://ffmpeg.org/download.html and add to PATH
  (or skip this — `imageio-ffmpeg` bundles a portable binary as a fallback).
- macOS: `brew install ffmpeg`
- Linux: `sudo apt install ffmpeg`

### 2. Install Python dependencies
```bash
python -m venv venv
source venv/bin/activate        # Windows: venv\Scripts\activate
pip install -r requirements.txt
```

> 💡 **Lighter install option:** `faster-whisper`, `edge-tts`, `requests`, PyQt6,
> and `imageio-ffmpeg` run the pipeline; add `google-genai` for Gemini Flash. `openai-whisper`
> and `TTS` (Coqui) are optional fallback/alternate engines — the app
> detects what's installed and degrades gracefully if they're missing.

### 3. Run
```bash
python main.py
```

The SQLite database, and the `audio/`, `videos/`, `subtitles/`, `exports/`
folders, are created automatically on first launch.

---

## 🎨 Theming

Buttons use a **light-blue** accent (`#7fc7ff`) on a dark navy background by
default, matching the studio's toolbar look. Switch to Light Mode any time
from **Settings → Appearance**.

---

## Reference voice cloning (8-second samples)

Install the local voice model once, using the application's Python environment:

```powershell
.\venv311\Scripts\python.exe scripts\setup_voice_cloning.py
.\venv311\Scripts\python.exe main.py
```

You can also click **Set Up Voice Cloning** inside **Manage Profiles**. Setup
downloads the pinned [OpenVoice source](https://github.com/myshell-ai/OpenVoice)
and the publisher's [OpenVoice V2 converter](https://huggingface.co/myshell-ai/OpenVoiceV2).
The checkpoint is about 131 MB and is checked against its published SHA-256.
The existing PyTorch installation is reused; CPU works, and CUDA is used when available.

1. Open **Voice Generator → Manage Profiles**.
2. Enter a profile name and upload a recording. An **8-second** clip is supported;
   upload at least 6 seconds, with at least 3 seconds of audible content.
   Longer recordings are automatically reduced to a reference of up to 30
   seconds, selecting audible content within the first two minutes.
   Use one speaker in a quiet room without music. Uploads are decoded and
   prepared in the background; the original file is preserved.
3. **Save Profile**, close the dialog, select the profile and enable **Use My Voice**.
4. Enter Khmer text and click **Generate Voice**. Start with speed **1.0x** and
   pitch **0** to avoid changing the converted voice. Download as WAV or MP3.

This uses Edge TTS for Khmer pronunciation, followed by local OpenVoice V2
conversion using the uploaded speaker reference. The reference recording stays
local; the text is sent to Edge TTS, so generation requires internet access.
OpenVoice transfers voice timbre. It does not guarantee identical accent,
emotion, delivery, or **100% speaker similarity**. Signal validation checks
duration, silence and clipping; it cannot identify music or multiple speakers.
Old profile pitch/speed offsets are ignored during cloning. A model or conversion
failure produces an error instead of silently substituting a preset voice.

Edge speech requests are split into small segments using the escaped UTF-8
byte count, including Khmer text without spaces. Temporary network or empty-audio
responses are retried with a delay, preserving the requested speech speed.
For cloning, if one Khmer base voice remains unavailable, the other Khmer base
voice is tried before applying the uploaded reference. Partial downloads are
discarded; an output is saved only when every segment succeeds. An online service
outage can still prevent generation; the app reports it without changing the profile.

Long passages that receive an empty-audio response are immediately retried in
shorter phrases with the same voice and speed. Short passages use at most two
standalone attempts or three attempts managed by the subtitle batch. Smart
pacing forwards retry progress, converts
speech and pauses to matching PCM audio, and publishes the completed file only
after joining succeeds. It also uses bundled FFmpeg when system FFmpeg is absent.

XTTS v2 is not used for Khmer cloning because its supported languages exclude
Khmer. Optional Coqui TTS remains available for the existing standard TTS path.

Run the offline audio regression checks with:

```powershell
.\venv311\Scripts\python.exe -m unittest discover -s tests -v
```

## Fast Chinese → Khmer translation

1. Install dependencies with the app's interpreter:
   `.\venv311\Scripts\python.exe -m pip install "google-genai>=1.30,<2"`.
2. Open **Settings → Gemini Flash**, paste your
   [Google AI Studio API key](https://aistudio.google.com/app/apikey), and click **Save Key**.
   Do not put the key in source code. Restart after installing the SDK.
3. In **Text Translator**, select **Chinese** or **Auto Detect** and translate.
   **Video & Subtitle Studio → Translate Khmer** uses the same engine and key.

The default model is `gemini-2.5-flash`, using the supported `google-genai` SDK.
The old `gemini-2.0-flash` endpoint has been retired; see Google's
[model lifecycle documentation](https://ai.google.dev/gemini-api/docs/deprecations?hl=en).
Thinking is disabled to reduce latency, following Google's
[thinking configuration](https://ai.google.dev/gemini-api/docs/generate-content/thinking?hl=en).

Translation goes directly from Chinese into Khmer with instructions to preserve
meaning, names, numbers and dialogue context. Up to 30 short lines share a request,
with two requests running concurrently and a character limit for long passages.
JSON ids keep subtitle rows aligned, including multiline and missing responses.
Repeated text is reused within a batch; a bounded in-memory cache reuses successful
translations until the app closes or the key changes. Truncated output and
untranslated Chinese are rejected. Failed lines remain empty for manual retry.

Without a key, or when Gemini fails, **offline NLLB** is tried first. This
translates directly from Chinese (and other supported languages) into Khmer on
your CPU, without API keys or online translation requests. Install the updated
`requirements.txt` using the app's interpreter. The first translation downloads
about 630 MB of model files into `models/nllb-600M-int8`; later runs reuse them
without a network connection. To download and check the model before opening
the app, run `.\venv311\Scripts\python.exe scripts/setup_offline_translation.py`.
Restart the app after installing dependencies. Review local translations for
meaning and names; a Khmer output check cannot guarantee translation accuracy.

The local model is Meta's [NLLB-200 distilled 600M](https://huggingface.co/facebook/nllb-200-distilled-600M),
using the [INT8 conversion](https://huggingface.co/JustFrederik/nllb-200-distilled-600M-ct2-int8)
by JustFrederik and [CTranslate2](https://opennmt.net/CTranslate2/guides/transformers.html#nllb).
It is licensed **CC BY-NC 4.0, for non-commercial use**. See `assets/licenses/NLLB.txt`.
The download is pinned to a revision and SHA-256 checked before loading.

Google Translate is the final fallback for missing results or an unavailable
local model. This keyless fallback uses Google's JSON transport with connection/read timeouts
and sends one request at a time, at least one second apart across app pages.
HTTP 429 pauses and retries the same line, up to three attempts, honoring
`Retry-After` seconds or HTTP dates. Without that header, waits start at 15 seconds
and increase on repeated rate limits. The cooldown also applies to subsequent
jobs. Progress shows the wait; server delays over 60 seconds stop the job with
the required wait instead of leaving it waiting indefinitely. This transport is
unofficial and may still be unavailable. An exhausted rate limit, access denial
or connection outage stops further requests and shows the reason. Progress includes
translated and failed counts, and a failed batch never shows a success dialog.
The translator displays the actual engine used and the subtitle log records
fallbacks. Gemini and Google receive the text they translate; local NLLB
inference keeps source text on your computer. API quotas,
connection speed and source transcript quality affect speed and accuracy; review
names and numbers in noisy Chinese transcripts. No Gemini key is bundled.

## Original fight sounds and reactions

In Subtitle Studio, **Keep Fight / Reaction Sounds** is enabled under Background
Audio. With **Keep Background Music Sounds (AI)** on, dialogue windows use the
AI-separated background while the gaps use the original audio, retaining fights,
screams, laughter and crying. The background volume controls this sound bed in
both Preview Dubbed and Export Video. Short fades avoid clicks at transitions.

Tick the checkbox beside a **Source Text** row to keep that row's original audio
without translating it or generating an AI voice. This also works when background
separation is disabled. Explicit sound-only annotations such as `[screaming]`,
`[laughter]` and `[打斗声]` are selected automatically when importing SRT or
transcribing. Ordinary dialogue and mixed dialogue/sound captions remain eligible
for translation. Uncheck a row to translate and dub it again.

Gap restoration follows subtitle timestamps; it does not recognize fight scenes
visually. Correct inaccurate timestamps and mark any reaction transcribed as
dialogue. Reactions overlapping spoken dialogue can still be reduced by the
separation model; select the row to retain all its original sound instead.

## 🗣️ Khmer Voices

Saved custom voice profiles also appear as **👤 Profile name** in the Subtitle
Studio's **AI Voice** menu and each row's **Voice** editor. Select a profile and
use Generate Voice to synthesize new text with its reference voice. Manage saved
profiles in Settings → Clone My Voice / Manage Profiles; return to the studio
to refresh the menu. Native Microsoft voices retain their own speaker identities.
Local OpenVoice conversion keeps the reference recording on your computer and
uses Edge for Khmer pronunciation. Voice similarity varies with the recording.

**Seed-VC (local, Fast / Quality)** is an optional profile engine. Set it up with
`.\venv311\Scripts\python.exe scripts\setup_seed_voice.py`, then select it in
Manage Profiles. Its dependencies live in `vendor/seedvc_runtime`, separately
from the app's packages. Models are downloaded from their official repositories
and verified by checksum. Conversion runs offline in a persistent worker; Edge
still receives the synthesis text for Khmer pronunciation. The reference audio
is not uploaded. This uses the [Seed-VC project](https://github.com/Plachtaa/seed-vc)
at a pinned revision; its upstream GPL-3.0 license is retained in the runtime.

In **Settings → Standard Seed-VC profiles**, **Fast** uses 8 diffusion steps and a
6-second speech prompt; Balanced uses 15 steps/8 seconds, and Quality uses
25 steps/10 seconds. Fast is the default. Fewer steps can reduce speaker detail;
choose Quality when the result needs more refinement. Cache identities include
the mode so outputs from different settings are not confused.
Fast/Balanced also shorten Whisper's padded encoder window for short subtitle
clips, with a small context margin. Quality retains the original full window.

Profiles marked **Seed-VC · Fine-tuned** use Quality automatically. Each profile
has a prepared WAV and its own local weights in `models/seed_vc/finetuned/`.
The worker checks that the weights match both the reference and the installed
base model. It restores the base weights when changing profiles. The audio
cache distinguishes different checkpoints even when the text and WAV match.
Editing a profile's notes retains its weights. Uploading a different recording
creates a standard reference voice when saved. Keep the original profile if
you want to continue using its trained voice.

Reference speech detection and semantic/mel/style/length-regulator features are
cached across subtitle lines, including when prepared recordings have different
temporary filenames. Two base-speech producers overlap pronunciation with one
serialized converter; the model's mutable inference buffers are never used by
two conversion requests simultaneously.

For an NVIDIA GPU, run `python scripts/setup_seed_cuda.py` once. It installs
the [matching PyTorch CUDA packages](https://pytorch.org/get-started/previous-versions/)
in `.cache/seed_cuda_runtime`, leaving the studio's main Python environment in
place. After the CUDA tensor check succeeds, new Seed-VC workers automatically
select that runtime and report the GPU name in Console. Without it, the worker
continues on CPU. Restart the studio after saving any unsaved subtitles to use
updated worker code in an already-running generation session.

For a fully offline voice profile, choose **Local Khmer VITS (offline)** under
**Khmer reading** in Manage Profiles. The reading engine is saved with the profile
and included in its audio cache identity. This route synthesizes the text locally
before voice conversion; it never falls back to Edge if the local model fails.
The local pronunciation model must already be installed with
`scripts/setup_khmer_vits.py`. Existing profiles retain their previous Edge
pronunciation choice until changed. The alternative **Microsoft Edge** choice
sends the synthesis text to Microsoft's service.

To improve an existing video using a separately saved narration track, run
`scripts/improve_cloned_video.py --help`. It converts only the narration, sets
consistent speech loudness in two passes, gently ducks the music during speech,
and writes a new video. Use an isolated, already timed voice track and an aligned
music/effects bed. Voice similarity depends on the recording and model; it cannot
be guaranteed to match a speaker perfectly.

Custom voices limit subtitle fitting to **1.5×** so crowded lines do not destroy
the reference voice's delivery. If a row cannot fit, shorten its translation or
adjust its subtitle timing, then generate it again. Voice conversion preserves
phrase duration and leaves a short vocoder tail before removing only added silence.

Edge-TTS ships two native Khmer neural voices:
- `km-KH-PisethNeural` (Male)
- `km-KH-SreymomNeural` (Female)

"Child Voice" is simulated by pitch-shifting the female voice up (+4
semitones) via FFmpeg, since no native Khmer child voice model currently
exists in Edge-TTS or Coqui.

---

## ⚠️ Known limitations / next steps

- **Speaker Diarization** ("Detect Speakers") is not wired to a model in this
  build; it remains an extension point using `pyannote.audio`.
- **PDF export** needs a Khmer-capable Unicode TTF font registered (see
  `export_manager.export_pdf(..., khmer_font_path=...)`) or Khmer glyphs
  will render as placeholder boxes — this is a `reportlab` limitation, not
  a bug in the app.
- Internet access is required for Edge-TTS and Google-Translate-backed
  translation. Faster-Whisper transcription and FFmpeg processing work
  fully offline once the Whisper model is downloaded once.

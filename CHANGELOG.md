# Changelog

## 2.0.0

### Fixed
- The same topic is no longer published repeatedly. Topics are compared by subject instead of sentence
  template, categories rotate, and a run without a new topic is skipped and reported.
- Retired Gemini models were still in the cascade. The list is updated, and dead models are reported.
- Malformed AI answers are retried; the raw topic is never used as a title any more.
- Pushing to `master` no longer publishes videos.
- Lines in `topics_queue.txt` are produced once, also on GitHub Actions. Failed entries are retried.
- The publishing history is stored on the `automation-state` branch, also after a failed run.
- Captions use the real timing of each word.
- Photos are cropped instead of stretched, and match the video orientation.
- A revoked YouTube token fails at once instead of waiting for a browser.

### Added
- New visual style: a picture change with every phrase, camera moves, transitions with sound, animated captions.
- AI-drawn pictures in one consistent style per video, from the free Cloudflare allowance.
- Archive pictures from Wikimedia Commons, footage from Pixabay, a more natural voice.
- Scripts researched on Wikipedia, opened with the best of 8 hooks, then fact-checked and edited by a second pass.
- Topic ideas from what people read on Wikipedia today.
- Quality gate, resumable uploads, thumbnails, chapters, playlists, background music.
- Approval mode, exact publishing time, Telegram and Discord messages, HTML report.
- View counts guide new topics. Channel profiles, several voices, Bangla support.
- `doctor`, `auth`, `add`, `approve`, `report`, `state` commands; dry runs; tests and CI.

### Changed
- Python 3.11 or newer is required. The code moved into the `yt_automator` package.
- `setup_secrets.py` was removed; settings come from repository variables.

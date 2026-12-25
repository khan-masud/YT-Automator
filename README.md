# YT Automator: free AI YouTube automation for Shorts and long videos

[![CI](https://github.com/khan-masud/YT-Automator/actions/workflows/ci.yml/badge.svg)](https://github.com/khan-masud/YT-Automator/actions/workflows/ci.yml)
[![License: MIT](https://img.shields.io/badge/license-MIT-green.svg)](LICENSE)
![Python 3.11+](https://img.shields.io/badge/python-3.11%2B-blue.svg)

**YT Automator is a free, open-source Python tool that runs a faceless YouTube channel.** It finds a topic, researches
it on Wikipedia, writes and fact-checks a script, narrates it, draws the pictures, adds captions, renders the video and
uploads it to YouTube. It makes vertical Shorts (9:16) and long videos (16:9), and runs every day on GitHub Actions, so
no server or paid API is needed.

![Five frames of a YouTube Short made by YT Automator, with AI-drawn scenes and highlighted captions](docs/example-short.jpg)

*Frames from a 43-second Short that the tool made without manual editing.*

**Contents:** [Features](#features) · [How it works](#how-it-works) · [Setup](#setup) · [Use](#use) ·
[Free services](#free-by-design) · [GitHub Actions](#github-actions) · [FAQ](#faq) · [Development](#development)

## Features

- **Topics that do not repeat.** New topics are compared with everything already published, by subject and by
  meaning. If nothing new is found, the video is skipped and you are told.
- **Researched scripts.** Scripts are based on Wikipedia articles, open with the best of eight hooks, and are revised
  after an editorial and factual review. Sources are linked in the description.
- **AI pictures or free footage.** Scenes are drawn in one consistent art style, or taken from Pexels, Pixabay and
  Wikimedia Commons.
- **Edited to the narration.** The picture changes with each phrase, with camera moves, transitions with sound,
  and captions that highlight the spoken word.
- **Checked before upload.** Script length, facts, title, duration, resolution and audio. The fact check is done
  by AI: it lowers the risk of mistakes but does not replace your own review.
- **Publishing.** Resumable uploads, scheduled publishing time, thumbnails and chapters for long videos, playlists,
  and an approval mode that uploads privately first.
- **Messages.** Telegram, Discord and the GitHub run page show the result, including the reason for failures.
- **More than one channel or language.** Each channel has its own profile, voices and niche.

## How it works

```text
queue / AI topic -> research -> script -> review -> voice -> shots -> pictures -> render -> quality gate -> YouTube
      ^                                                                                              |
      +---------------------- history, view counts (automation-state branch) <-----------------------+
```

| Step | Built with |
|---|---|
| Topic, script, fact check | Google Gemini API, Wikipedia |
| Voice and word timing | Microsoft Edge-TTS, gTTS as fallback |
| Pictures | FLUX.2 on Cloudflare Workers AI, Pexels, Pixabay, Wikimedia Commons |
| Captions, motion, sound, rendering | FFmpeg and libass |
| Upload, playlists, view counts | YouTube Data API v3 |
| Daily schedule | GitHub Actions |

## Setup

Requires Python 3.11+, FFmpeg, and the fonts Montserrat and Noto
(`sudo apt install ffmpeg fonts-montserrat fonts-noto-core`).

```bash
git clone https://github.com/khan-masud/YT-Automator.git
cd YT-Automator
python -m venv venv && source venv/bin/activate   # Windows: venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env                               # then add your keys
```

1. Create a [Gemini key](https://aistudio.google.com/apikey) and a [Pexels key](https://www.pexels.com/api/).
2. In the [Google Cloud Console](https://console.cloud.google.com/) enable **YouTube Data API v3**, create an
   OAuth client of type *Desktop app* and save it as `client_secrets.json`.
3. Sign in and check everything:

```bash
python -m yt_automator auth
python -m yt_automator doctor
```

## Use

| Command | Effect |
|---|---|
| `python -m yt_automator run --dry-run` | Render into `output/` without uploading |
| `python -m yt_automator run` | Produce and publish the daily videos |
| `python -m yt_automator run --shorts 1 --longs 0` | Choose the numbers for this run |
| `python -m yt_automator add topic short "Why octopuses have three hearts"` | Queue a topic |
| `python -m yt_automator approve VIDEO_ID` | Make a private video public |
| `python -m yt_automator report` | Write `output/report.html` |

Topics can also be written into `topics_queue.txt` as `type|format|content`. Each line is produced once; lines
do not need to be removed. With `script` instead of `topic`, your text is spoken word for word.

All settings are listed in [.env.example](.env.example).

## Free by design

The project uses only services that cost nothing, and it has no paid option.

| Task | Service | Free limit |
|---|---|---|
| Topics, scripts, checks | Gemini API | Daily request limits; when one model is used up, the next one takes over |
| Facts, popular subjects | Wikipedia | No key needed |
| AI pictures (optional) | Cloudflare Workers AI | 10,000 neurons a day, about 60 pictures |
| Footage | Pexels, Pixabay (optional), Wikimedia Commons | Request limits far above daily use |
| Voice | Edge-TTS, gTTS as fallback | Unofficial services, no key needed |
| Rendering | GitHub Actions | Free for public repositories |

**Keep billing switched off** in the Google Cloud project that owns the Gemini key. Without billing, requests over
the limit fail; with billing, Google charges for text requests too.

### Switch on AI pictures

1. Create a free account at [Cloudflare](https://dash.cloudflare.com/sign-up). No card is needed; stay on the
   Workers **Free** plan.
2. Open *Workers AI > Use REST API*, copy the account ID and create an API token.
3. Save them as the secrets `CLOUDFLARE_ACCOUNT_ID` and `CLOUDFLARE_API_TOKEN`.

The tool counts its use and stops before the free allowance ends. If pictures cannot be drawn, the video is made
with footage and the summary says so. The built-in styles are clearly not realistic. If you choose a photorealistic
style, set `DECLARE_SYNTHETIC_MEDIA=true` where
[YouTube's rules](https://support.google.com/youtube/answer/14328491) require it.

## GitHub Actions

Add these **secrets** under *Settings > Secrets and variables > Actions*:

| Secret | Value |
|---|---|
| `GEMINI_API_KEY`, `PEXELS_API_KEY` | Your keys |
| `YOUTUBE_CLIENT_SECRETS` | Contents of `client_secrets.json` |
| `YOUTUBE_TOKEN` | Contents of `youtube_token.json` |
| `CLOUDFLARE_ACCOUNT_ID`, `CLOUDFLARE_API_TOKEN` | Optional: free AI pictures |
| `PIXABAY_API_KEY` | Optional: more footage |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `DISCORD_WEBHOOK_URL` | Optional messages |

Other settings go into the **Variables** tab under their names from `.env.example`.

The pipeline runs daily. A manual run (*Actions > Daily YouTube Automation Pipeline > Run workflow*) is a dry run
unless you untick the box; its video is attached to the run for 7 days.

The history is kept on the `automation-state` branch. Do not delete that branch: without it, old topics can repeat.

**Tokens from version 1** can still upload. For view counts, playlists and `approve`, run
`python -m yt_automator auth` once more and update `YOUTUBE_TOKEN`.

**A second channel:** copy `channels/example.toml`, and run the pipeline with `CHANNEL` set to its name and that
channel's own `YOUTUBE_TOKEN`.

## FAQ

### Is YT Automator really free?

Yes. It uses free plans and open data only, and has no paid option. Keep billing switched off in the Google project of
your Gemini key, as described in [Free by design](#free-by-design). The free plans have daily limits, which are enough
for the default of one Short and one long video a day; their providers can change them.

### Can it run without my computer being on?

Yes. The included GitHub Actions workflow produces and uploads the videos every day. In a test run, one Short and one
long video took about 12 minutes together.

### Do I need to show my face or record my voice?

No. The narration is synthetic speech and the pictures are AI-drawn scenes or free footage.

### Can I use my own topic or script?

Yes. Add it with `python -m yt_automator add` or in `topics_queue.txt`. A script is spoken word for word.

### Can I check a video before it goes public?

Yes. Set `APPROVAL_MODE=true`. Videos are then uploaded privately, and `python -m yt_automator approve VIDEO_ID`
publishes them. A dry run renders videos without uploading anything.

### Does it work in languages other than English?

Yes. Set `CONTENT_LANGUAGE` and a matching Edge-TTS voice in `TTS_VOICES`, for example `Bangla` and
`bn-BD-NabanitaNeural`. Choose a `CAPTION_FONT` that contains the script of your language. English is tested most.

### Why do my uploads stay private?

YouTube restricts videos uploaded through API projects that have not passed its audit. See the note in the
[YouTube API documentation](https://developers.google.com/youtube/v3/docs/videos/insert).

### Can I monetise videos made with it?

That is YouTube's decision, and automation does not guarantee it. Its
[monetisation policies](https://support.google.com/youtube/answer/1311392) exclude mass-produced and repetitive content.
Review the videos, add your own ideas and choose a clear niche.

### When is another tool a better choice?

YT Automator makes new explainer videos from a topic. It does not cut clips out of existing videos or streams, does not
animate talking avatars, and has no graphical interface.

## Development

```bash
pip install -r requirements-dev.txt
ruff check . && pytest
```

`requirements*.txt` are generated from `pyproject.toml`:

```bash
uv pip compile pyproject.toml --python-version 3.11 --universal -o requirements.txt
uv pip compile pyproject.toml --extra dev --python-version 3.11 --universal -c requirements.txt -o requirements-dev.txt
```

Bug reports and pull requests are welcome: see [CONTRIBUTING.md](CONTRIBUTING.md) and the
[changelog](CHANGELOG.md).

## License

MIT, see [LICENSE](LICENSE).

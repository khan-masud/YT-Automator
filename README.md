# YT Automator

Produces, renders and publishes YouTube Shorts (9:16) and long videos (16:9) without manual work:
topic, script, fact check, voice, pictures, captions, sound, upload.

```text
queue / AI topic -> script -> fact check -> voice -> shots -> pictures -> render -> quality gate -> YouTube
      ^                                                                                              |
      +---------------------- history, view counts (automation-state branch) <-----------------------+
```

## What it does

- **Never repeats itself.** New topics are compared with everything already published, by subject and by
  meaning. If nothing new is found, the video is skipped and you are told.
- **Edited to the narration.** The picture changes with each phrase, with camera moves, transitions with sound,
  and captions that highlight the spoken word.
- **Two looks.** Free Pexels footage, or illustrated scenes in one consistent art style (`VISUAL_MODE=ai`).
- **Checked before upload.** Script length, facts, title, duration, resolution and audio. The fact check is done
  by AI: it lowers the risk of mistakes but does not replace your own review.
- **Tells you.** Telegram, Discord and the GitHub run page show the result, including the reason for failures.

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

## AI pictures and their cost

`VISUAL_MODE=ai` needs a Gemini key with billing. The price below was about $0.034 per picture in December 2026;
check [the current price](https://ai.google.dev/gemini-api/docs/pricing).

| Video | Pictures (highest number) | About |
|---|---|---|
| Short | `AI_IMAGES_SHORT=10` | $0.34 |
| Long | `AI_IMAGES_LONG=24` | $0.81 |

If pictures cannot be drawn, the video is made with stock footage and the summary says so.
The built-in styles are clearly not realistic. If you choose a photorealistic style, set
`DECLARE_SYNTHETIC_MEDIA=true` where [YouTube's rules](https://support.google.com/youtube/answer/14328491) require it.

## GitHub Actions

Add these **secrets** under *Settings > Secrets and variables > Actions*:

| Secret | Value |
|---|---|
| `GEMINI_API_KEY`, `PEXELS_API_KEY` | Your keys |
| `YOUTUBE_CLIENT_SECRETS` | Contents of `client_secrets.json` |
| `YOUTUBE_TOKEN` | Contents of `youtube_token.json` |
| `TELEGRAM_BOT_TOKEN`, `TELEGRAM_CHAT_ID`, `DISCORD_WEBHOOK_URL` | Optional messages |

Other settings go into the **Variables** tab under their names from `.env.example`.

The pipeline runs daily. A manual run (*Actions > Daily YouTube Automation Pipeline > Run workflow*) is a dry run
unless you untick the box; its video is attached to the run for 7 days.

The history is kept on the `automation-state` branch. Do not delete that branch: without it, old topics can repeat.

**Tokens from version 1** can still upload. For view counts, playlists and `approve`, run
`python -m yt_automator auth` once more and update `YOUTUBE_TOKEN`.

**A second channel:** copy `channels/example.toml`, and run the pipeline with `CHANNEL` set to its name and that
channel's own `YOUTUBE_TOKEN`.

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

## License

MIT, see [LICENSE](LICENSE).

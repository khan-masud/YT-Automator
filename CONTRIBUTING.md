# Contributing

Bug reports, ideas and pull requests are welcome.

## Rules of the project

- **Free only.** Every service must work without paying, and paid options are not accepted, not even switched off.
- **No secrets.** Never put keys, tokens or `client_secrets.json` into issues, logs or commits.
- **Optional keys stay optional.** If one is missing, the video is still made another way.

## Set up

Install Python 3.11+, FFmpeg and the fonts named in the [README](README.md#setup), then:

```bash
pip install -r requirements-dev.txt
ruff check . && pytest
```

The tests need no keys and upload nothing. To see a result, run `python -m yt_automator run --dry-run`.

## Pull requests

Keep one topic per pull request, add a test for changed behaviour, and add a line to `CHANGELOG.md` if users notice it.
For changes to captions, pictures or motion, attach a frame or a short clip.

"""Command line interface."""

from __future__ import annotations

import argparse
import logging
import re
import sys
from logging.handlers import RotatingFileHandler
from pathlib import Path

from googleapiclient.errors import HttpError

from yt_automator import __version__, notifier, youtube
from yt_automator.ai_client import AIClient
from yt_automator.config import FORMATS, Settings, load_settings
from yt_automator.database import Database
from yt_automator.errors import PipelineError
from yt_automator.media import ensure_ffmpeg, run
from yt_automator.pipeline import Pipeline
from yt_automator.report import write_report
from yt_automator.topic_queue import ENTRY_TYPES

logger = logging.getLogger("yt_automator")


def setup_logging(settings: Settings) -> None:
    if hasattr(sys.stdout, "reconfigure"):
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")
    logging.basicConfig(
        level=logging.INFO, format="[%(asctime)s] [%(levelname)s] %(name)s: %(message)s", force=True,
        handlers=[logging.StreamHandler(sys.stdout),
                  RotatingFileHandler(settings.logs_dir / "run.log", maxBytes=2_000_000, backupCount=5,
                                      encoding="utf-8")])
    for noisy in ("httpx", "httpx2", "google_genai", "googleapiclient.discovery_cache", "urllib3"):
        logging.getLogger(noisy).setLevel(logging.WARNING)


def _count(value: str) -> int:
    number = int(value)
    if not 0 <= number <= 20:
        raise argparse.ArgumentTypeError("must be between 0 and 20")
    return number


def build_parser() -> argparse.ArgumentParser:
    parser = argparse.ArgumentParser(prog="yt-automator", description="Automated YouTube video production")
    parser.add_argument("--version", action="version", version=__version__)
    parser.add_argument("--channel", help="channel profile from channels/<name>.toml")
    commands = parser.add_subparsers(dest="command", required=True)

    cmd = commands.add_parser("run", help="produce and publish the daily videos")
    cmd.add_argument("--dry-run", action="store_true", help="render only: no upload, no history entry")
    cmd.add_argument("--shorts", type=_count, help="number of Shorts (default: DAILY_SHORTS_COUNT)")
    cmd.add_argument("--longs", type=_count, help="number of long videos (default: DAILY_LONGFORM_COUNT)")

    cmd = commands.add_parser("add", help="queue a topic or a finished script")
    cmd.add_argument("type", choices=ENTRY_TYPES)
    cmd.add_argument("format", choices=list(FORMATS))
    cmd.add_argument("content")

    cmd = commands.add_parser("approve", help="make a private video public")
    cmd.add_argument("video_id")

    cmd = commands.add_parser("state", help="export or import the database as JSON lines")
    cmd.add_argument("action", choices=("export", "import"))
    cmd.add_argument("file", type=Path)

    commands.add_parser("auth", help="sign in to YouTube in a browser")
    commands.add_parser("doctor", help="check tools, keys, models and the YouTube token")
    commands.add_parser("report", help="write output/report.html")
    return parser


def cmd_run(settings: Settings, args: argparse.Namespace) -> int:
    shorts = settings.shorts_count if args.shorts is None else args.shorts
    longs = settings.longs_count if args.longs is None else args.longs
    jobs = ["short"] * shorts + ["long"] * longs
    if not jobs:
        logger.info("Nothing to do: both video counts are 0")
        return 0
    notes: list[str] = []
    try:
        settings.require("gemini_api_key", "pexels_api_key")
        db = Database(settings.db_file)
        ai = AIClient(settings.gemini_api_key, settings.gemini_models, settings.gemini_writer_models)
        client = None
        if not args.dry_run:
            # Checked first: a revoked token should fail in seconds, not after rendering.
            youtube.write_secret_files(settings)
            client = youtube.YouTube(settings)
            if not db.history(limit=1):
                notes.append("The publishing history is empty, so earlier topics may be repeated")
            _refresh_statistics(db, client)
        results = Pipeline(settings, db, ai, youtube=client).run(jobs)
    except Exception as exc:
        logger.exception("The run could not start")
        notifier.notify(settings, f"❌ YT Automator ({settings.channel}) could not start: {exc}")
        return 1
    notes += [f"Gemini model {model}: {reason}" for model, reason in ai.unavailable.items()]
    summary = notifier.format_summary(settings.channel, results, notes)
    logger.info("Finished\n%s", summary)
    write_report(db, settings.channel, settings.output_dir / "report.html")
    notifier.notify(settings, summary)
    return 0 if all(r.ok for r in results) else 1


def _refresh_statistics(db: Database, client: youtube.YouTube) -> None:
    if not client.can_manage:
        logger.info("Statistics are off: the YouTube token may only upload. Run 'auth' again to enable them.")
        return
    try:
        db.update_stats(client.statistics([h["youtube_video_id"] for h in db.history(limit=300)
                                           if h["youtube_video_id"]]))
    except (HttpError, OSError) as exc:
        logger.warning("Statistics could not be updated: %s", type(exc).__name__)


def cmd_add(settings: Settings, args: argparse.Namespace) -> int:
    Database(settings.db_file).enqueue(args.type, args.format, args.content)
    print("Added to the queue")
    return 0


def cmd_approve(settings: Settings, args: argparse.Namespace) -> int:
    if not re.fullmatch(r"[\w-]{11}", args.video_id):
        raise PipelineError(f"'{args.video_id}' is not a YouTube video id")
    youtube.write_secret_files(settings)
    youtube.YouTube(settings).publish(args.video_id)
    Database(settings.db_file).set_video_status(args.video_id, "published")
    print(f"Published: https://youtu.be/{args.video_id}")
    return 0


def cmd_state(settings: Settings, args: argparse.Namespace) -> int:
    db = Database(settings.db_file)
    count = db.export_state(args.file) if args.action == "export" else db.import_state(args.file)
    print(f"{args.action}: {count} rows")
    return 0


def cmd_auth(settings: Settings, _: argparse.Namespace) -> int:
    youtube.authorize(settings)
    print(f"Saved {settings.token_file}. Copy its contents into the YOUTUBE_TOKEN secret for GitHub Actions.")
    return 0


def cmd_report(settings: Settings, _: argparse.Namespace) -> int:
    out = settings.output_dir / "report.html"
    write_report(Database(settings.db_file), settings.channel, out)
    print(out)
    return 0


def cmd_doctor(settings: Settings, _: argparse.Namespace) -> int:
    """Runs every check, so that one pass shows everything that needs attention."""
    def keys() -> str:
        settings.require("gemini_api_key", "pexels_api_key")
        return "set"

    def models() -> str:
        ai = AIClient(settings.gemini_api_key, settings.gemini_models, settings.gemini_writer_models)
        missing = ai.missing_models()
        if missing:
            raise PipelineError(f"not available: {', '.join(missing)}")
        return ", ".join(dict.fromkeys(settings.gemini_models + settings.gemini_writer_models))

    def pictures() -> str:
        return "AI pictures (Cloudflare)" if settings.draws_pictures else "footage (no Cloudflare account set)"

    def font() -> str:
        found = run(["fc-match", settings.caption_font], timeout=20).stdout.strip()
        if settings.caption_font.split()[0].lower() not in found.lower():
            raise PipelineError(f"'{settings.caption_font}' is not installed; {found} would be used")
        return found

    def token() -> str:
        youtube.write_secret_files(settings)
        manage = youtube.MANAGE_SCOPE in (youtube.load_credentials(settings).scopes or [])
        return "valid" if manage else "valid, upload only (no statistics, playlists or 'approve')"

    failed = False
    checks = [("FFmpeg", lambda: ensure_ffmpeg() or "installed"), ("API keys", keys), ("Gemini models", models),
              ("Pictures", pictures), ("Caption font", font), ("YouTube token", token)]
    for name, check in checks:
        try:
            print(f"OK    {name}: {check()}")
        except Exception as exc:
            failed = True
            print(f"FAIL  {name}: {exc}")
    return int(failed)


_COMMANDS = {"run": cmd_run, "add": cmd_add, "approve": cmd_approve, "state": cmd_state, "auth": cmd_auth,
             "doctor": cmd_doctor, "report": cmd_report}


def main(argv: list[str] | None = None) -> int:
    args = build_parser().parse_args(argv)
    try:
        settings = load_settings(args.channel)
        setup_logging(settings)
        return _COMMANDS[args.command](settings, args)
    except PipelineError as exc:
        print(f"Error: {exc}", file=sys.stderr)
        return 1

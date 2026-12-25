"""A self-contained HTML page with the publishing history."""

from __future__ import annotations

from datetime import UTC, datetime
from html import escape
from pathlib import Path

from yt_automator.database import Database

_PAGE = """<!doctype html>
<html lang="en"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width">
<title>{title}</title><style>
:root{{color-scheme:light dark}}
body{{font:15px/1.5 system-ui,sans-serif;max-width:1100px;margin:2rem auto;padding:0 1rem}}
.wrap{{overflow-x:auto}} table{{border-collapse:collapse;width:100%}}
th,td{{text-align:left;padding:.5rem .7rem;border-bottom:1px solid color-mix(in srgb,currentColor 18%,transparent)}}
td.n,th.n{{text-align:right;font-variant-numeric:tabular-nums}} td.d{{white-space:nowrap}}
</style></head><body><h1>{title}</h1><p>{summary}</p><h2>Videos</h2><div class="wrap"><table>
<tr><th>Date</th><th>Format</th><th>Title</th><th>Category</th><th>Status</th>
<th class="n">Views</th><th class="n">Likes</th></tr>{rows}</table></div>
<h2>Queue</h2><div class="wrap"><table>
<tr><th>Format</th><th>Type</th><th>Content</th><th>Status</th><th>Last error</th></tr>{queue}</table></div>
</body></html>"""


def write_report(db: Database, channel: str, out: Path) -> None:
    videos = db.history()
    counted = [v for v in videos if v["views"] is not None]

    def number(value: int | None) -> str:
        return "" if value is None else f"{value:,}"

    rows = "".join(
        f"<tr><td class='d'>{escape(str(v['created_at'])[:10])}</td><td>{escape(v['video_format'])}</td>"
        f"<td><a href='https://youtu.be/{escape(v['youtube_video_id'])}'>{escape(v['title'])}</a></td>"
        f"<td>{escape(v['category'] or '')}</td><td>{escape((v['status'] or '').replace('_', ' '))}</td>"
        f"<td class='n'>{number(v['views'])}</td><td class='n'>{number(v['likes'])}</td></tr>" for v in videos)
    queue = "".join(
        f"<tr><td>{escape(q['video_format'])}</td><td>{escape(q['entry_type'])}</td>"
        f"<td>{escape(q['content'][:120])}</td><td>{escape(q['status'])}</td>"
        f"<td>{escape(q['last_error'] or '')}</td></tr>" for q in db.queue())
    summary = f"{len(videos)} videos. "
    if counted:
        summary += f"{sum(v['views'] for v in counted):,} views across the {len(counted)} videos with statistics. "
    summary += f"Updated {datetime.now(UTC):%Y-%m-%d %H:%M} UTC."
    out.parent.mkdir(parents=True, exist_ok=True)
    out.write_text(_PAGE.format(title=escape(f"YT Automator: {channel}"), summary=summary, rows=rows, queue=queue),
                   encoding="utf-8")

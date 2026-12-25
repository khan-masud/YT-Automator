"""Burnt-in captions with the spoken word highlighted, and the matching thumbnail text."""

from __future__ import annotations

from pathlib import Path

from yt_automator.models import Word

_MAX_PORTRAIT_CHARS = 16  # fits on one line, so captions stay at one height
_MAX_GAP = 0.6  # a longer pause starts a new caption
_WHITE = "&HFFFFFF&"
_YELLOW = "&H00FFFF&"
_GREEN = "&H7DFF5A&"  # numbers stay highlighted, because they carry the surprise


def ass_time(seconds: float) -> str:
    cs = max(0, round(seconds * 100))
    return f"{cs // 360000}:{cs // 6000 % 60:02d}:{cs // 100 % 60:02d}.{cs % 100:02d}"


def ass_escape(text: str) -> str:
    """Neutralises characters that ASS would read as formatting."""
    return text.replace("\\", "/").replace("{", "(").replace("}", ")").replace("\n", " ").strip()


def _header(size: tuple[int, int], style: str) -> str:
    return (f"[Script Info]\nScriptType: v4.00+\nPlayResX: {size[0]}\nPlayResY: {size[1]}\nWrapStyle: 0\n"
            "ScaledBorderAndShadow: yes\n\n[V4+ Styles]\n"
            "Format: Name, Fontname, Fontsize, PrimaryColour, OutlineColour, BackColour, Bold, BorderStyle, "
            "Outline, Shadow, Alignment, MarginL, MarginR, MarginV, Encoding\n"
            f"Style: {style}\n\n[Events]\nFormat: Layer, Start, End, Style, Text\n")


def group_words(words: list[Word], per_caption: int, max_chars: int = 1000) -> list[list[Word]]:
    groups: list[list[Word]] = []
    for word in words:
        if (groups and len(groups[-1]) < per_caption and word.start - groups[-1][-1].end <= _MAX_GAP
                and len(" ".join(w.text for w in [*groups[-1], word])) <= max_chars
                and groups[-1][-1].text[-1:] not in ".!?।,;:"):
            groups[-1].append(word)
        else:
            groups.append([word])
    return groups


def write_captions(words: list[Word], out: Path, size: tuple[int, int], font: str, per_caption: int) -> None:
    width, height = size
    portrait = height > width
    show = (lambda t: ass_escape(t).upper()) if portrait else ass_escape
    font_size, margin = (106, 500) if portrait else (62, 84)
    style = (f"Default,{font},{font_size},&H00FFFFFF,&H00000000,&H80000000,-1,1,5,2,2,"
             f"{width // 12},{width // 12},{margin},1")
    lines = []
    groups = group_words(words, per_caption, _MAX_PORTRAIT_CHARS if portrait else 1000)
    for number, group in enumerate(groups):
        limit = groups[number + 1][0].start if number + 1 < len(groups) else float("inf")
        for i, word in enumerate(group):
            # Each word is shown until the next one starts, so the caption never flickers.
            end = group[i + 1].start if i + 1 < len(group) else min(word.end + 0.15, limit)
            if end <= word.start:
                continue
            # The whole caption pops in once. Resizing single words would push their neighbours around.
            pop = "{\\fscx85\\fscy85\\t(0,90,\\fscx100\\fscy100)}" if i == 0 else ""
            text = pop + " ".join(
                f"{{\\c{_YELLOW}}}{show(w.text)}{{\\c{_WHITE}}}"
                if w is word else f"{{\\c{_GREEN}}}{show(w.text)}{{\\c{_WHITE}}}" if any(c.isdigit() for c in w.text)
                else show(w.text)
                for w in group)
            lines.append(f"Dialogue: 0,{ass_time(word.start)},{ass_time(end)},Default,{text}")
    out.write_text(_header(size, style) + "\n".join(lines) + "\n", encoding="utf-8")


def write_thumbnail_text(text: str, out: Path, size: tuple[int, int], font: str) -> None:
    style = (f"Default,{font},{size[1] // 5},&H0000FFFF,&H00000000,&H80000000,-1,1,10,4,5,"
             f"{size[0] // 16},{size[0] // 16},0,1")
    body = f"Dialogue: 0,0:00:00.00,0:00:10.00,Default,{ass_escape(text).upper()}\n"
    out.write_text(_header(size, style) + body, encoding="utf-8")

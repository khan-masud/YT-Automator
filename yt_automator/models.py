"""Data passed between pipeline stages."""

from __future__ import annotations

from dataclasses import dataclass, field


@dataclass
class Word:
    text: str
    start: float
    duration: float

    @property
    def end(self) -> float:
        return self.start + self.duration


@dataclass
class Section:
    heading: str
    text: str


@dataclass
class Script:
    title: str
    sections: list[Section]
    description: str
    tags: list[str]
    thumbnail_text: str = ""
    source_urls: list[str] = field(default_factory=list)

    @property
    def text(self) -> str:
        return "\n\n".join(s.text.strip() for s in self.sections)

    @property
    def word_count(self) -> int:
        return len(self.text.split())


@dataclass
class Topic:
    title: str
    category: str = ""


@dataclass
class Clip:
    path: str
    kind: str  # "video" or "image"
    credit: str = ""
    move: str = "push_in"
    fit: bool = False  # show the whole picture on a blurred background instead of cropping it
    transition: str = ""  # xfade name for the change into this shot; empty means a hard cut


@dataclass
class Shot:
    """A stretch of narration that is covered by one picture."""

    start: float
    end: float
    text: str


@dataclass
class JobResult:
    video_format: str
    status: str  # "published", "pending_approval", "scheduled", "rendered", "skipped" or "failed"
    title: str = ""
    video_id: str = ""
    path: str = ""
    error: str = ""
    warnings: list[str] = field(default_factory=list)

    @property
    def ok(self) -> bool:
        return self.status not in ("failed", "skipped")

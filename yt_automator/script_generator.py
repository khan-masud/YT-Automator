"""Writes, fact-checks and describes scripts."""

from __future__ import annotations

import logging

from pydantic import BaseModel

from yt_automator.ai_client import AIClient
from yt_automator.config import FORMATS, FormatSpec, Settings
from yt_automator.errors import QualityError
from yt_automator.models import Script, Section

logger = logging.getLogger(__name__)
MAX_DRAFTS = 3


class SectionOut(BaseModel):
    heading: str
    text: str


class Metadata(BaseModel):
    title: str
    description: str
    tags: list[str]
    thumbnail_text: str


class ScriptOut(Metadata):
    sections: list[SectionOut]


class FactIssue(BaseModel):
    claim: str
    problem: str


class FactReport(BaseModel):
    issues: list[FactIssue]


_METADATA_RULES = """\
- title: accurate and specific, under 80 characters, no clickbait the script does not deliver, no hashtags
- description: 2-3 sentences on what the viewer learns, then one short invitation to subscribe
- tags: 5 to 10 relevant search tags
- thumbnail_text: 2 to 4 words"""


class ScriptGenerator:
    def __init__(self, settings: Settings, ai: AIClient):
        self.settings, self.ai = settings, ai

    def write(self, topic: str, video_format: str, avoid_titles: list[str] | None = None) -> Script:
        """Drafts until a script passes the length and fact checks."""
        spec = FORMATS[video_format]
        feedback: list[str] = []
        for draft in range(1, MAX_DRAFTS + 1):
            out = self.ai.generate(self._prompt(topic, spec, avoid_titles or [], feedback), ScriptOut)
            script = _to_script(out)
            feedback = self._review(script, spec, avoid_titles or [])
            if not feedback:
                return script
            logger.warning("Draft %d/%d rejected: %s", draft, MAX_DRAFTS, " | ".join(feedback))
        raise QualityError(f"No acceptable script for '{topic}' after {MAX_DRAFTS} drafts: {feedback[0]}")

    def describe(self, text: str) -> Script:
        """Writes metadata for a script supplied by the user. The text itself is not changed."""
        meta = self.ai.generate(
            f"Write YouTube metadata in {self.settings.language} for the script below. Use only facts from it.\n"
            f"{_METADATA_RULES}\n\nSCRIPT:\n{text}", Metadata)
        return Script(_clean(meta.title), [Section("", text)], meta.description.strip(), meta.tags,
                      _clean(meta.thumbnail_text))

    def _prompt(self, topic: str, spec: FormatSpec, avoid_titles: list[str], feedback: list[str]) -> str:
        if spec.name == "short":
            structure = "exactly 1 section"
            storytelling = """\
- hook: the first sentence has at most 12 words and states something concrete that sounds impossible, dangerous or
  wrong. Never open with "Did you know", "Imagine", "Have you ever", a greeting, or the topic name
- tension: raise a question at once and withhold its answer until the last third
- escalation: every sentence adds something new or stranger; cut every sentence that only comments
- ending: finish on the strongest detail, phrased so that it leads back into the first sentence. No summary"""
        else:
            structure = ("5 to 7 sections: a hook, 3 to 5 distinct points in logical order, and a conclusion. "
                         "Headings are 2 to 5 words and are shown as chapter names, never spoken")
            storytelling = """\
- hook: open inside one specific scene, moment or contradiction, then promise what the viewer will find out
- tension: end each section except the last on an open question that the next section answers
- specifics: prefer people, places, objects and consequences over abstract statements
- ending: resolve the opening hook, then stop"""
        prompt = f"""\
Write a YouTube narration in {self.settings.language} about: {topic}
Channel niche: {self.settings.niche}

- length: {spec.min_words + 10} to {spec.max_words - 15} words in total
- structure: {structure}
{storytelling}
- rhythm: mix very short sentences with longer ones; address the viewer directly
- text: natural spoken language only; no stage directions, markdown, emoji, or section names
- facts: only well-established ones. Never invent numbers, names, studies or quotes; leave out what is uncertain
- do not ask viewers to subscribe inside the narration
{_METADATA_RULES}"""
        if avoid_titles:
            prompt += "\n\nThese titles are taken. Write a clearly different one:\n" + "\n".join(
                f"- {t}" for t in avoid_titles[:60])
        if feedback:
            prompt += "\n\nYour previous draft was rejected. Fix this:\n" + "\n".join(f"- {f}" for f in feedback)
        return prompt

    def _review(self, script: Script, spec: FormatSpec, avoid_titles: list[str]) -> list[str]:
        problems = []
        if not spec.min_words <= script.word_count <= spec.max_words:
            problems.append(f"The narration has {script.word_count} words; "
                            f"it must have {spec.min_words} to {spec.max_words}")
        if not 10 <= len(script.title) <= 91:
            problems.append(f"The title has {len(script.title)} characters; it must have 10 to 91")
        if script.title.lower() in {t.lower() for t in avoid_titles}:
            problems.append(f"The title '{script.title}' is already used")
        if not problems and self.settings.fact_check:
            report = self.ai.generate(
                "You are a strict fact checker. List only claims in this narration that are false, misleading, "
                "or stated as certain although experts dispute them. Ignore style and simplification that does "
                f"not mislead. Return an empty list if there are none.\n\n{script.text}",
                FactReport, temperature=0)
            problems = [f"Factual problem: '{i.claim}' - {i.problem}" for i in report.issues]
        return problems


def _clean(text: str) -> str:
    return " ".join(text.split()).strip("\"'*# ")


def _to_script(out: ScriptOut) -> Script:
    sections = [Section(_clean(s.heading), s.text.strip()) for s in out.sections if s.text.strip()]
    return Script(_clean(out.title), sections, out.description.strip(), out.tags, _clean(out.thumbnail_text))

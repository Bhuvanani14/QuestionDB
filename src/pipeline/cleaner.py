"""Content Cleaner: Strips residual HTML, repairs unicode/mojibake, normalizes whitespace, filters broken artifacts."""

from __future__ import annotations

import html
import re
import unicodedata
from typing import List, Optional, Tuple

from src.models import RawQuestion

HTML_TAG_RE = re.compile(r"</?(?:p|div|span|br|b|i|u|strong|em|sub|sup|font|table|tr|td|th|ul|ol|li|a|img|h[1-6])[^>]*>", re.IGNORECASE)
WHITESPACE_RE = re.compile(r"[ \t\r\f\v]+")
MULTINEWLINE_RE = re.compile(r"\n{3,}")
BROKEN_VISUAL_RE = re.compile(
    r"\b(?:in the (?:figure|diagram|picture|image|graph|chart|map) (?:below|above|shown|given)|"
    r"refer to the (?:figure|diagram|image|picture)|shown in (?:fig\.|figure)\s*\d*|"
    r"look at the (?:picture|diagram|image|graph) below|based on the image)\b",
    re.IGNORECASE,
)
URL_ONLY_RE = re.compile(r"^https?://\S+$", re.IGNORECASE)


def clean_text(text: Optional[str]) -> str:
    if not text:
        return ""
    s = html.unescape(str(text))
    s = HTML_TAG_RE.sub(" ", s)
    s = unicodedata.normalize("NFKC", s)
    # Remove replacement character & non-printable control chars (keep newline/tab)
    s = s.replace("\ufffd", " ").replace("\x00", "")
    s = "".join(ch for ch in s if ch == "\n" or ch == "\t" or ord(ch) >= 32)
    # Normalize spaces line-by-line to preserve code indentation when needed
    lines = [WHITESPACE_RE.sub(" ", ln).strip() for ln in s.splitlines()]
    s = "\n".join(lines).strip()
    s = MULTINEWLINE_RE.sub("\n\n", s)
    return s


class ContentCleaner:
    """Cleans RawQuestion content and flags unrecoverable formatting/artifact defects."""

    def clean(self, raw: RawQuestion) -> Tuple[Optional[RawQuestion], List[str]]:
        reasons: List[str] = []

        q_text = clean_text(raw.question_text)
        context = clean_text(raw.context) or None
        ans = clean_text(raw.correct_answer)
        exp = clean_text(raw.explanation) or None
        opts = [clean_text(o) for o in raw.options]

        if len(q_text) < 12:
            reasons.append("question_too_short")
        if len(q_text) > 4000:
            reasons.append("question_too_long")
        if URL_ONLY_RE.match(q_text):
            reasons.append("question_is_url_only")
        if not ans:
            reasons.append("empty_correct_answer")

        # Reject broken visual references unless context actually provides textual data/table
        if BROKEN_VISUAL_RE.search(q_text) and not (context and len(context) > 60):
            reasons.append("missing_referenced_image_or_diagram")

        # Clean options for MCQ
        ans_idx = raw.correct_option_index
        if raw.question_type == "mcq":
            if len(opts) < 2:
                reasons.append("insufficient_mcq_options")
            elif any(not o for o in opts):
                reasons.append("empty_mcq_option")
            else:
                if ans_idx is not None and 0 <= ans_idx < len(opts):
                    ans = opts[ans_idx]
                else:
                    # Try matching answer text to option
                    lower_opts = [o.lower() for o in opts]
                    if ans.lower() in lower_opts:
                        ans_idx = lower_opts.index(ans.lower())
                        ans = opts[ans_idx]
                    else:
                        reasons.append("mcq_answer_not_in_options")

        if reasons:
            return None, reasons

        cleaned = raw.model_copy(
            update={
                "question_text": q_text,
                "context": context,
                "options": opts,
                "correct_answer": ans,
                "correct_option_index": ans_idx,
                "explanation": exp,
                "raw_subject": clean_text(raw.raw_subject) or None,
                "raw_topic": clean_text(raw.raw_topic) or None,
            }
        )
        return cleaned, []

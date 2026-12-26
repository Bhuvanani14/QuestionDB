"""Content Parsers: Converts HTML (BeautifulSoup), Markdown quizzes, and PDF question papers into RawQuestion records."""

from __future__ import annotations

import re
from pathlib import Path
from typing import List, Optional, Tuple
from urllib.parse import urlparse

from bs4 import BeautifulSoup
from pypdf import PdfReader

from src.models import RawQuestion

LETTER_TO_IDX = {"A": 0, "B": 1, "C": 2, "D": 3, "E": 4, "F": 5}


def parse_indiabix_html(
    html: str,
    url: str,
    source_id: str = "indiabix_live",
    source_category: str = "Competitive exam portals",
    raw_subject: Optional[str] = None,
    raw_topic: Optional[str] = None,
) -> Tuple[List[RawQuestion], List[str]]:
    """Extracts MCQ records and pagination links from IndiaBIX HTML using BeautifulSoup."""
    soup = BeautifulSoup(html, "lxml")

    path_parts = [p for p in urlparse(url).path.strip("/").split("/") if p]
    if not raw_subject and len(path_parts) >= 1:
        raw_subject = path_parts[0].replace("-", " ").title()
    if not raw_topic and len(path_parts) >= 2:
        raw_topic = path_parts[1].replace("-", " ").title()

    direction_el = soup.select_one("div.bix-div-direction")
    direction_text = direction_el.get_text(" ", strip=True) if direction_el else None

    records: List[RawQuestion] = []
    for idx, block in enumerate(soup.select("div.bix-div-container")):
        q_el = block.select_one(".bix-td-qtxt")
        if not q_el:
            continue
        # Skip questions that rely on unrenderable local images
        if q_el.select("img"):
            continue

        q_text = q_el.get_text(" ", strip=True)
        opt_els = block.select(".bix-td-option-val")
        if any(o.select("img") for o in opt_els):
            continue
        options = [o.get_text(" ", strip=True) for o in opt_els if o.get_text(" ", strip=True)]

        ans_inp = block.select_one("input.jq-hdnakq")
        ans_letter = (ans_inp.get("value") or "").strip().upper() if ans_inp else ""
        ans_idx = LETTER_TO_IDX.get(ans_letter)
        if not options or ans_idx is None or ans_idx >= len(options):
            continue

        exp_el = block.select_one(".bix-ans-description")
        exp_text = exp_el.get_text(" ", strip=True) if exp_el else ""
        if exp_text.lower().startswith("no answer description is available"):
            exp_text = ""

        records.append(
            RawQuestion(
                source_id=source_id,
                source_category=source_category,
                source_url=url,
                external_id=f"indiabix_{abs(hash((url, idx, q_text))) % 10**10}",
                question_type="mcq",
                question_text=q_text,
                context=direction_text if direction_text and len(direction_text) > 25 else None,
                options=options,
                correct_answer=options[ans_idx],
                correct_option_index=ans_idx,
                explanation=exp_text or None,
                raw_subject=raw_subject,
                raw_topic=raw_topic,
            )
        )

    next_links: List[str] = []
    for a in soup.select("ul.pagination a[href]"):
        href = (a.get("href") or "").strip()
        if href.startswith("http") and "indiabix.com" in href:
            next_links.append(href)
    return records, list(dict.fromkeys(next_links))


def parse_github_markdown_quiz(
    md_text: str,
    url: str,
    topic: str,
    source_id: str = "github_linkedin_quizzes",
    source_category: str = "Public github datasets",
) -> List[RawQuestion]:
    """Parses technical MCQs from open GitHub Markdown skill-assessment quiz files."""
    # Split on #### Q1. / #### Q23. headings
    sections = re.split(r"(?m)^####\s+Q\d+\.?\s*", md_text)
    records: List[RawQuestion] = []

    for sec_idx, sec in enumerate(sections[1:], start=1):
        lines = sec.strip().splitlines()
        if not lines:
            continue

        # Skip image-dependent questions
        if "![" in sec or "<img" in sec.lower():
            continue

        q_lines: List[str] = []
        options: List[str] = []
        correct_indices: List[int] = []
        exp_lines: List[str] = []
        in_options = False
        after_options = False
        in_code = False

        for line in lines:
            stripped = line.strip()
            if stripped.startswith("```"):
                in_code = not in_code
                if not in_options:
                    q_lines.append(line)
                elif after_options:
                    exp_lines.append(line)
                continue

            if not in_code:
                opt_match = re.match(r"^-\s*\[([ xX])\]\s*(.+)$", stripped)
                if opt_match:
                    in_options = True
                    is_correct = opt_match.group(1).lower() == "x"
                    opt_val = opt_match.group(2).strip()
                    opt_val = re.sub(r"`([^`]+)`", r"\1", opt_val)
                    if opt_val:
                        if is_correct:
                            correct_indices.append(len(options))
                        options.append(opt_val)
                    continue

            if not in_options:
                q_lines.append(line)
            else:
                after_options = True
                if stripped and not stripped.startswith("[Reference") and not stripped.startswith("Reference"):
                    exp_lines.append(stripped)

        if len(options) < 2 or len(correct_indices) != 1:
            continue

        q_text = "\n".join(q_lines).strip()
        q_text = re.sub(r"\n{3,}", "\n\n", q_text)
        if len(q_text) < 12:
            continue

        ans_idx = correct_indices[0]
        exp_text = " ".join(exp_lines).strip()
        exp_text = re.sub(r"^\*\*Explanation:?\*\*\s*", "", exp_text, flags=re.I)

        clean_topic = topic.replace("-", " ").title()
        records.append(
            RawQuestion(
                source_id=source_id,
                source_category=source_category,
                source_url=url,
                external_id=f"gh_{topic}_q{sec_idx}",
                question_type="mcq",
                question_text=q_text,
                options=options,
                correct_answer=options[ans_idx],
                correct_option_index=ans_idx,
                explanation=exp_text if len(exp_text) > 15 else None,
                raw_subject=clean_topic,
                raw_topic=clean_topic,
            )
        )

    return records


def parse_pdf_question_paper(
    pdf_path: Path | str,
    source_id: str = "university_pdf_papers",
    source_category: str = "University question papers",
    raw_subject: str = "Engineering",
) -> List[RawQuestion]:
    """Parses numbered MCQ blocks (Q1. ... A) ... B) ... Answer: ...) from university exam PDFs."""
    path = Path(pdf_path)
    reader = PdfReader(str(path))
    full_text = "\n".join(page.extract_text() or "" for page in reader.pages)

    pattern = re.compile(
        r"(?:Q\.?\s*\d+|\d+\.)\s*(?P<q>.+?)\n"
        r"\s*(?:\(A\)|A[.)])\s*(?P<a>.+?)\n"
        r"\s*(?:\(B\)|B[.)])\s*(?P<b>.+?)\n"
        r"\s*(?:\(C\)|C[.)])\s*(?P<c>.+?)\n"
        r"\s*(?:\(D\)|D[.)])\s*(?P<d>.+?)\n"
        r"\s*(?:Answer|Ans|Correct)\s*[:\-]\s*\(?(?P<ans>[A-D])\)?",
        re.IGNORECASE | re.DOTALL,
    )

    records: List[RawQuestion] = []
    for idx, m in enumerate(pattern.finditer(full_text), start=1):
        opts = [m.group("a").strip(), m.group("b").strip(), m.group("c").strip(), m.group("d").strip()]
        ans_letter = m.group("ans").upper()
        ans_idx = LETTER_TO_IDX.get(ans_letter)
        if ans_idx is None:
            continue
        records.append(
            RawQuestion(
                source_id=source_id,
                source_category=source_category,
                source_url=f"file://{path.as_posix()}",
                external_id=f"pdf_{path.stem}_{idx}",
                question_type="mcq",
                question_text=re.sub(r"\s+", " ", m.group("q")).strip(),
                options=opts,
                correct_answer=opts[ans_idx],
                correct_option_index=ans_idx,
                raw_subject=raw_subject,
                raw_topic=path.stem.replace("_", " ").title(),
            )
        )
    return records

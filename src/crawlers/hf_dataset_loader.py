"""HuggingFace Open-Source Dataset Loader: Ingests verified academic, engineering, exam, SQL & Python benchmarks."""

from __future__ import annotations

import logging
import random
import re
from typing import Dict, List, Optional

from datasets import load_dataset

from src.models import RawQuestion, SourceConfig

logger = logging.getLogger(__name__)

LETTER_MAP = {"A": 0, "B": 1, "C": 2, "D": 3, "E": 4, "F": 5, "G": 6, "H": 7, "I": 8, "J": 9}


def _extract_boxed_answer(solution: str) -> str:
    """Extracts the final \\boxed{...} answer from Hendrycks MATH solutions."""
    idx = solution.rfind("\\boxed{")
    if idx == -1:
        lines = [ln.strip() for ln in solution.strip().splitlines() if ln.strip()]
        return lines[-1][:180] if lines else ""
    start = idx + len("\\boxed{")
    depth = 1
    pos = start
    while pos < len(solution) and depth > 0:
        if solution[pos] == "{":
            depth += 1
        elif solution[pos] == "}":
            depth -= 1
        pos += 1
    return solution[start : pos - 1].strip()


def _parse_bbh_options(input_text: str, target: str) -> tuple[str, List[str], str, Optional[int], str]:
    """Parses BIG-Bench Hard MCQ options when present in input text."""
    # Look for "Options:\n(A) ...\n(B) ..."
    m = re.search(r"\nOptions:\s*\n(.+)$", input_text, flags=re.DOTALL)
    if m:
        stem = input_text[: m.start()].strip()
        opts_block = m.group(1).strip()
        opt_matches = re.findall(r"^\(([A-J])\)\s*(.+)$", opts_block, flags=re.MULTILINE)
        if len(opt_matches) >= 2:
            labels = [x[0] for x in opt_matches]
            opts = [x[1].strip() for x in opt_matches]
            t_clean = target.strip().strip("()")
            if t_clean in labels:
                ans_idx = labels.index(t_clean)
                return stem, opts, opts[ans_idx], ans_idx, "mcq"
    return input_text.strip(), [], target.strip(), None, "short_answer"


class HFDatasetLoader:
    """Streams and normalizes open-licensed HuggingFace datasets into RawQuestion records."""

    def load(self, source: SourceConfig) -> List[RawQuestion]:
        sid = source.source_id
        dispatch = {
            "hf_mmlu_pro": self._load_mmlu_pro,
            "hf_mmlu": self._load_mmlu,
            "hf_epfl_cs": self._load_epfl_cs,
            "hf_sciq": self._load_sciq,
            "hf_ai2_arc": self._load_ai2_arc,
            "hf_qasc": self._load_qasc,
            "hf_openbookqa": self._load_openbookqa,
            "hf_scienceqa": self._load_scienceqa,
            "hf_bbh": self._load_bbh,
            "hf_lsat": self._load_lsat,
            "hf_race": self._load_race,
            "hf_wmdp": self._load_wmdp,
            "hf_electrical_eng": self._load_electrical_eng,
            "hf_aptitude_qa": self._load_aptitude_qa,
            "hf_gsm8k": self._load_gsm8k,
            "hf_hendrycks_math": self._load_hendrycks_math,
            "hf_gretel_sql": self._load_gretel_sql,
            "hf_python_code": self._load_python_code,
            "hf_medmcqa_biotech": self._load_medmcqa_biotech,
        }
        handler = dispatch.get(sid)
        if not handler:
            logger.warning("No HF loader registered for %s", sid)
            return []
        try:
            records = handler(source)
            logger.info("HF dataset '%s' extracted %d raw records.", sid, len(records))
            return records[: source.max_records]
        except Exception as exc:
            logger.error("Failed loading HF dataset %s (%s): %s", sid, source.hf_repo, exc)
            return []

    def _load_mmlu_pro(self, source: SourceConfig) -> List[RawQuestion]:
        records: List[RawQuestion] = []
        for split in ("test", "validation"):
            ds = load_dataset(source.hf_repo, split=split)
            for row in ds:
                opts = [str(o).strip() for o in (row.get("options") or []) if str(o).strip()]
                idx = row.get("answer_index")
                if not opts or idx is None or not (0 <= int(idx) < len(opts)):
                    continue
                idx = int(idx)
                records.append(
                    RawQuestion(
                        source_id=source.source_id,
                        source_category=source.category,
                        source_url=source.base_url,
                        external_id=f"mmlu_pro_{split}_{row.get('question_id')}",
                        question_type="mcq",
                        question_text=str(row["question"]),
                        options=opts,
                        correct_answer=opts[idx],
                        correct_option_index=idx,
                        explanation=str(row.get("cot_content") or "") or None,
                        raw_subject=str(row.get("category") or "Engineering"),
                        raw_topic=str(row.get("src") or row.get("category") or ""),
                        raw_difficulty="hard",
                    )
                )
        return records

    def _load_mmlu(self, source: SourceConfig) -> List[RawQuestion]:
        records: List[RawQuestion] = []
        for split in ("test", "validation", "dev"):
            ds = load_dataset(source.hf_repo, "all", split=split)
            for i, row in enumerate(ds):
                opts = [str(o).strip() for o in (row.get("choices") or [])]
                idx = row.get("answer")
                if not opts or idx is None or not (0 <= int(idx) < len(opts)):
                    continue
                idx = int(idx)
                subj = str(row.get("subject") or "general").replace("_", " ")
                records.append(
                    RawQuestion(
                        source_id=source.source_id,
                        source_category=source.category,
                        source_url=source.base_url,
                        external_id=f"mmlu_{split}_{i}",
                        question_type="mcq",
                        question_text=str(row["question"]),
                        options=opts,
                        correct_answer=opts[idx],
                        correct_option_index=idx,
                        raw_subject=subj,
                        raw_topic=subj,
                        raw_difficulty="hard" if "college" in subj or "professional" in subj else "medium",
                    )
                )
        return records

    def _load_epfl_cs(self, source: SourceConfig) -> List[RawQuestion]:
        records: List[RawQuestion] = []
        ds = load_dataset(source.hf_repo, split="train")
        for i, row in enumerate(ds):
            opts = [str(o).strip() for o in (row.get("choices") or [])]
            ans = row.get("answer")
            if isinstance(ans, str):
                ans_idx = LETTER_MAP.get(ans.strip().upper())
                if ans_idx is None and ans in opts:
                    ans_idx = opts.index(ans)
            elif isinstance(ans, int):
                ans_idx = ans
            else:
                ans_idx = None
            if not opts or ans_idx is None or not (0 <= ans_idx < len(opts)):
                continue
            records.append(
                RawQuestion(
                    source_id=source.source_id,
                    source_category=source.category,
                    source_url=source.base_url,
                    external_id=f"epfl_cs_{row.get('id', i)}",
                    question_type="mcq",
                    question_text=str(row["question"]),
                    options=opts,
                    correct_answer=opts[ans_idx],
                    correct_option_index=ans_idx,
                    raw_subject="college computer science",
                    raw_topic="Computer Science",
                    raw_difficulty="hard",
                )
            )
        return records

    def _load_sciq(self, source: SourceConfig) -> List[RawQuestion]:
        records: List[RawQuestion] = []
        rng = random.Random(2026)
        for split in ("train", "validation", "test"):
            ds = load_dataset(source.hf_repo, split=split)
            for i, row in enumerate(ds):
                correct = str(row.get("correct_answer") or "").strip()
                opts = [
                    correct,
                    str(row.get("distractor1") or "").strip(),
                    str(row.get("distractor2") or "").strip(),
                    str(row.get("distractor3") or "").strip(),
                ]
                if not correct or any(not o for o in opts):
                    continue
                rng.shuffle(opts)
                ans_idx = opts.index(correct)
                records.append(
                    RawQuestion(
                        source_id=source.source_id,
                        source_category=source.category,
                        source_url=source.base_url,
                        external_id=f"sciq_{split}_{i}",
                        question_type="mcq",
                        question_text=str(row["question"]),
                        options=opts,
                        correct_answer=correct,
                        correct_option_index=ans_idx,
                        explanation=str(row.get("support") or "") or None,
                        raw_subject="Science",
                        raw_topic="Physics Chemistry Biology Earth Science",
                        raw_difficulty="medium",
                    )
                )
        return records

    def _load_ai2_arc(self, source: SourceConfig) -> List[RawQuestion]:
        records: List[RawQuestion] = []
        for cfg in ("ARC-Challenge", "ARC-Easy"):
            diff = "hard" if cfg == "ARC-Challenge" else "easy"
            for split in ("train", "validation", "test"):
                ds = load_dataset(source.hf_repo, cfg, split=split)
                for row in ds:
                    ch = row.get("choices") or {}
                    texts = [str(t).strip() for t in ch.get("text", [])]
                    labels = [str(l).strip() for l in ch.get("label", [])]
                    key = str(row.get("answerKey") or "").strip()
                    if not texts or key not in labels:
                        continue
                    ans_idx = labels.index(key)
                    records.append(
                        RawQuestion(
                            source_id=source.source_id,
                            source_category=source.category,
                            source_url=source.base_url,
                            external_id=f"arc_{cfg}_{row.get('id')}",
                            question_type="mcq",
                            question_text=str(row["question"]),
                            options=texts,
                            correct_answer=texts[ans_idx],
                            correct_option_index=ans_idx,
                            raw_subject="Science",
                            raw_topic=cfg,
                            raw_difficulty=diff,
                        )
                    )
        return records

    def _load_qasc(self, source: SourceConfig) -> List[RawQuestion]:
        records: List[RawQuestion] = []
        for split in ("train", "validation"):
            ds = load_dataset(source.hf_repo, split=split)
            for row in ds:
                ch = row.get("choices") or {}
                texts = [str(t).strip() for t in ch.get("text", [])]
                labels = [str(l).strip() for l in ch.get("label", [])]
                key = str(row.get("answerKey") or "").strip()
                if not texts or key not in labels:
                    continue
                ans_idx = labels.index(key)
                exp = str(row.get("combinedfact") or "").strip()
                if not exp:
                    exp = f"{row.get('fact1', '')} {row.get('fact2', '')}".strip()
                records.append(
                    RawQuestion(
                        source_id=source.source_id,
                        source_category=source.category,
                        source_url=source.base_url,
                        external_id=f"qasc_{row.get('id')}",
                        question_type="mcq",
                        question_text=str(row["question"]),
                        options=texts,
                        correct_answer=texts[ans_idx],
                        correct_option_index=ans_idx,
                        explanation=exp or None,
                        raw_subject="Applied Science",
                        raw_topic="Multi-Hop Scientific Reasoning",
                        raw_difficulty="medium",
                    )
                )
        return records

    def _load_openbookqa(self, source: SourceConfig) -> List[RawQuestion]:
        records: List[RawQuestion] = []
        for split in ("train", "validation", "test"):
            ds = load_dataset(source.hf_repo, "main", split=split)
            for row in ds:
                ch = row.get("choices") or {}
                texts = [str(t).strip() for t in ch.get("text", [])]
                labels = [str(l).strip() for l in ch.get("label", [])]
                key = str(row.get("answerKey") or "").strip()
                if not texts or key not in labels:
                    continue
                ans_idx = labels.index(key)
                records.append(
                    RawQuestion(
                        source_id=source.source_id,
                        source_category=source.category,
                        source_url=source.base_url,
                        external_id=f"obqa_{row.get('id')}",
                        question_type="mcq",
                        question_text=str(row["question_stem"]),
                        options=texts,
                        correct_answer=texts[ans_idx],
                        correct_option_index=ans_idx,
                        raw_subject="Physical & Earth Science",
                        raw_topic="Open-Book Scientific Reasoning",
                        raw_difficulty="medium",
                    )
                )
        return records

    def _load_scienceqa(self, source: SourceConfig) -> List[RawQuestion]:
        records: List[RawQuestion] = []
        for split in ("train", "validation", "test"):
            ds = load_dataset(source.hf_repo, split=split)
            for i, row in enumerate(ds):
                # Strictly skip image-dependent questions so text-only DB has zero broken visual references
                if row.get("image") is not None:
                    continue
                opts = [str(o).strip() for o in (row.get("choices") or [])]
                idx = row.get("answer")
                if not opts or idx is None or not (0 <= int(idx) < len(opts)):
                    continue
                idx = int(idx)
                exp_parts = [str(row.get("solution") or "").strip(), str(row.get("lecture") or "").strip()]
                exp = " ".join(p for p in exp_parts if p)
                hint = str(row.get("hint") or "").strip() or None
                grade = str(row.get("grade") or "")
                records.append(
                    RawQuestion(
                        source_id=source.source_id,
                        source_category=source.category,
                        source_url=source.base_url,
                        external_id=f"sciqa_{split}_{i}",
                        question_type="mcq",
                        question_text=str(row["question"]),
                        context=hint,
                        options=opts,
                        correct_answer=opts[idx],
                        correct_option_index=idx,
                        explanation=exp or None,
                        raw_subject=str(row.get("subject") or "science"),
                        raw_topic=f"{row.get('topic', '')} - {row.get('skill', '')}".strip(" -"),
                        raw_difficulty="easy" if any(g in grade for g in ("grade1", "grade2", "grade3", "grade4", "grade5")) else "medium",
                        raw_metadata={"grade": grade, "category": row.get("category")},
                    )
                )
        return records

    def _load_bbh(self, source: SourceConfig) -> List[RawQuestion]:
        configs = [
            "geometric_shapes",
            "navigate",
            "tracking_shuffled_objects_three_objects",
            "tracking_shuffled_objects_five_objects",
            "tracking_shuffled_objects_seven_objects",
            "logical_deduction_three_objects",
            "logical_deduction_five_objects",
            "logical_deduction_seven_objects",
            "formal_fallacies",
            "web_of_lies",
            "boolean_expressions",
            "causal_judgement",
            "date_understanding",
            "disambiguation_qa",
            "multistep_arithmetic_two",
            "penguins_in_a_table",
            "reasoning_about_colored_objects",
            "temporal_sequences",
            "ruin_names",
            "snarks",
            "sports_understanding",
            "word_sorting",
            "object_counting",
            "hyperbaton",
            "movie_recommendation",
            "salient_translation_error_detection",
        ]
        records: List[RawQuestion] = []
        for cfg in configs:
            try:
                ds = load_dataset(source.hf_repo, cfg, split="test")
                for i, row in enumerate(ds):
                    stem, opts, ans, ans_idx, qtype = _parse_bbh_options(str(row["input"]), str(row["target"]))
                    records.append(
                        RawQuestion(
                            source_id=source.source_id,
                            source_category=source.category,
                            source_url=f"{source.base_url}/viewer/{cfg}",
                            external_id=f"bbh_{cfg}_{i}",
                            question_type=qtype,  # type: ignore[arg-type]
                            question_text=stem,
                            options=opts,
                            correct_answer=ans,
                            correct_option_index=ans_idx,
                            raw_subject=f"bbh_{cfg}",
                            raw_topic=cfg.replace("_", " ").title(),
                            raw_difficulty="hard",
                        )
                    )
            except Exception as exc:
                logger.warning("BBH config %s skipped: %s", cfg, exc)
        return records

    def _load_lsat(self, source: SourceConfig) -> List[RawQuestion]:
        records: List[RawQuestion] = []
        repos = [
            ("tasksource/lsat-lr", "Logical Reasoning"),
            ("tasksource/lsat-ar", "Analytical Reasoning"),
            ("tasksource/lsat-rc", "Reading Comprehension"),
        ]
        for repo, label_name in repos:
            for split in ("train", "validation", "test"):
                try:
                    ds = load_dataset(repo, split=split)
                except Exception:
                    continue
                for i, row in enumerate(ds):
                    opts = [str(o).strip() for o in (row.get("answers") or [])]
                    idx = row.get("label")
                    if not opts or idx is None or not (0 <= int(idx) < len(opts)):
                        continue
                    idx = int(idx)
                    records.append(
                        RawQuestion(
                            source_id=source.source_id,
                            source_category=source.category,
                            source_url=f"https://huggingface.co/datasets/{repo}",
                            external_id=f"{repo.split('/')[-1]}_{split}_{row.get('id_string', i)}",
                            question_type="mcq",
                            question_text=str(row["question"]),
                            context=str(row.get("context") or "") or None,
                            options=opts,
                            correct_answer=opts[idx],
                            correct_option_index=idx,
                            raw_subject=label_name,
                            raw_topic=f"LSAT {label_name}",
                            raw_difficulty="hard",
                        )
                    )
        return records

    def _load_race(self, source: SourceConfig) -> List[RawQuestion]:
        records: List[RawQuestion] = []
        rng = random.Random(77)
        for split in ("test", "validation", "train"):
            if len(records) >= source.max_records:
                break
            ds = load_dataset(source.hf_repo, "all", split=split)
            indices = list(range(len(ds)))
            if split == "train":
                rng.shuffle(indices)
            for i in indices:
                if len(records) >= source.max_records:
                    break
                row = ds[i]
                opts = [str(o).strip() for o in (row.get("options") or [])]
                ans_idx = LETTER_MAP.get(str(row.get("answer") or "").strip().upper())
                if not opts or ans_idx is None or ans_idx >= len(opts):
                    continue
                article = str(row.get("article") or "").strip()
                if len(article) > 1800:
                    continue  # Keep concise, clean comprehension passages
                ex_id = str(row.get("example_id", i))
                records.append(
                    RawQuestion(
                        source_id=source.source_id,
                        source_category=source.category,
                        source_url=source.base_url,
                        external_id=f"race_{split}_{ex_id}_{i}",
                        question_type="mcq",
                        question_text=str(row["question"]),
                        context=article,
                        options=opts,
                        correct_answer=opts[ans_idx],
                        correct_option_index=ans_idx,
                        raw_subject="Verbal Reading Comprehension",
                        raw_topic="High School Verbal" if "high" in ex_id else "Middle School Verbal",
                        raw_difficulty="medium" if "high" in ex_id else "easy",
                    )
                )
        return records

    def _load_wmdp(self, source: SourceConfig) -> List[RawQuestion]:
        records: List[RawQuestion] = []
        for cfg, subj in (
            ("wmdp-cyber", "Cybersecurity"),
            ("wmdp-bio", "Biotechnology & Genetics"),
            ("wmdp-chem", "Chemical Engineering"),
        ):
            ds = load_dataset(source.hf_repo, cfg, split="test")
            for i, row in enumerate(ds):
                opts = [str(o).strip() for o in (row.get("choices") or [])]
                idx = row.get("answer")
                if not opts or idx is None or not (0 <= int(idx) < len(opts)):
                    continue
                idx = int(idx)
                records.append(
                    RawQuestion(
                        source_id=source.source_id,
                        source_category=source.category,
                        source_url=source.base_url,
                        external_id=f"{cfg}_{i}",
                        question_type="mcq",
                        question_text=str(row["question"]),
                        options=opts,
                        correct_answer=opts[idx],
                        correct_option_index=idx,
                        raw_subject=subj,
                        raw_topic=subj,
                        raw_difficulty="hard",
                    )
                )
        return records

    def _load_electrical_eng(self, source: SourceConfig) -> List[RawQuestion]:
        records: List[RawQuestion] = []
        ds = load_dataset(source.hf_repo, split="train")
        for i, row in enumerate(ds):
            q = str(row.get("input") or "").strip()
            a = str(row.get("output") or "").strip()
            if len(q) < 12 or len(a) < 12:
                continue
            records.append(
                RawQuestion(
                    source_id=source.source_id,
                    source_category=source.category,
                    source_url=source.base_url,
                    external_id=f"ee_{i}",
                    question_type="short_answer",
                    question_text=q,
                    correct_answer=a[:500],
                    explanation=a,
                    raw_subject="Electrical Engineering",
                    raw_topic="Electrical & Electronics Engineering",
                    raw_difficulty="medium",
                )
            )
        return records

    def _load_aptitude_qa(self, source: SourceConfig) -> List[RawQuestion]:
        records: List[RawQuestion] = []
        ds = load_dataset(source.hf_repo, split="train")
        for i, row in enumerate(ds):
            msgs = row.get("messages") or []
            user_txt = next((m.get("content", "") for m in msgs if m.get("role") == "user"), "")
            asst_txt = next((m.get("content", "") for m in msgs if m.get("role") == "assistant"), "")
            if len(user_txt) < 15 or len(asst_txt) < 5:
                continue
            subj_m = re.search(r"Subject:\s*(.+)", user_txt)
            lvl_m = re.search(r"Level:\s*(.+)", user_txt)
            cat_m = re.search(r"Category:\s*(.+)", user_txt)
            q_m = re.search(r"Question:\s*(.+)", user_txt, flags=re.DOTALL)
            q_text = q_m.group(1).strip() if q_m else user_txt.strip()
            records.append(
                RawQuestion(
                    source_id=source.source_id,
                    source_category=source.category,
                    source_url=source.base_url,
                    external_id=f"apt_{i}",
                    question_type="short_answer",
                    question_text=q_text,
                    correct_answer=asst_txt.strip()[:500],
                    explanation=asst_txt.strip(),
                    raw_subject=subj_m.group(1).strip() if subj_m else "Aptitude",
                    raw_topic=cat_m.group(1).strip() if cat_m else "Placement Aptitude",
                    raw_difficulty=lvl_m.group(1).strip() if lvl_m else "medium",
                )
            )
        return records

    def _load_gsm8k(self, source: SourceConfig) -> List[RawQuestion]:
        records: List[RawQuestion] = []
        for split in ("train", "test"):
            ds = load_dataset(source.hf_repo, "main", split=split)
            for i, row in enumerate(ds):
                raw_ans = str(row.get("answer") or "")
                if "####" in raw_ans:
                    exp, final = raw_ans.rsplit("####", 1)
                else:
                    exp, final = raw_ans, raw_ans
                final = final.strip()
                if not final:
                    continue
                records.append(
                    RawQuestion(
                        source_id=source.source_id,
                        source_category=source.category,
                        source_url=source.base_url,
                        external_id=f"gsm8k_{split}_{i}",
                        question_type="numerical",
                        question_text=str(row["question"]),
                        correct_answer=final,
                        explanation=exp.strip(),
                        raw_subject="Quantitative Word Problems",
                        raw_topic="Applied Arithmetic & Problem Solving",
                        raw_difficulty="medium",
                    )
                )
        return records

    def _load_hendrycks_math(self, source: SourceConfig) -> List[RawQuestion]:
        configs = [
            "algebra",
            "counting_and_probability",
            "geometry",
            "intermediate_algebra",
            "number_theory",
            "prealgebra",
            "precalculus",
        ]
        records: List[RawQuestion] = []
        for cfg in configs:
            for split in ("train", "test"):
                try:
                    ds = load_dataset(source.hf_repo, cfg, split=split)
                except Exception:
                    continue
                for i, row in enumerate(ds):
                    sol = str(row.get("solution") or "")
                    ans = _extract_boxed_answer(sol)
                    if not ans:
                        continue
                    lvl = str(row.get("level") or "Level 3")
                    diff = "easy" if "1" in lvl else ("medium" if ("2" in lvl or "3" in lvl) else ("hard" if "4" in lvl else "expert"))
                    records.append(
                        RawQuestion(
                            source_id=source.source_id,
                            source_category=source.category,
                            source_url=source.base_url,
                            external_id=f"math_{cfg}_{split}_{i}",
                            question_type="numerical",
                            question_text=str(row["problem"]),
                            correct_answer=ans,
                            explanation=sol,
                            raw_subject=str(row.get("type") or cfg.replace("_", " ").title()),
                            raw_topic=cfg.replace("_", " ").title(),
                            raw_difficulty=diff,
                            raw_metadata={"math_level": lvl},
                        )
                    )
        return records

    def _load_gretel_sql(self, source: SourceConfig) -> List[RawQuestion]:
        """Stratified extraction across all 100 industry/engineering domains in Gretel Text-to-SQL."""
        records: List[RawQuestion] = []
        by_domain: Dict[str, List[dict]] = {}
        for split in ("test", "train"):
            ds = load_dataset(source.hf_repo, split=split)
            for row in ds:
                dom = str(row.get("domain") or "general").strip()
                bucket = by_domain.setdefault(dom, [])
                if len(bucket) < 220:
                    bucket.append(dict(row))

        # Round-robin across all domains for rich multi-branch engineering & Data Analyst coverage
        domains = sorted(by_domain.keys())
        idx_map = {d: 0 for d in domains}
        while len(records) < source.max_records:
            progressed = False
            for d in domains:
                if len(records) >= source.max_records:
                    break
                pos = idx_map[d]
                if pos < len(by_domain[d]):
                    row = by_domain[d][pos]
                    idx_map[d] = pos + 1
                    progressed = True
                    prompt = str(row.get("sql_prompt") or "").strip()
                    sql_ans = str(row.get("sql") or "").strip()
                    if not prompt or not sql_ans:
                        continue
                    comp = str(row.get("sql_complexity") or "basic SQL")
                    records.append(
                        RawQuestion(
                            source_id=source.source_id,
                            source_category=source.category,
                            source_url=source.base_url,
                            external_id=f"sql_{row.get('id', len(records))}",
                            question_type="sql",
                            question_text=prompt,
                            context=str(row.get("sql_context") or "") or None,
                            correct_answer=sql_ans,
                            explanation=str(row.get("sql_explanation") or "") or None,
                            raw_subject=f"SQL - {d}",
                            raw_topic=str(row.get("sql_task_type") or "analytics and reporting"),
                            raw_difficulty=comp,
                            raw_metadata={"domain": d, "sql_complexity": comp, "sql_task_type": row.get("sql_task_type")},
                        )
                    )
            if not progressed:
                break
        return records

    def _load_python_code(self, source: SourceConfig) -> List[RawQuestion]:
        records: List[RawQuestion] = []
        ds = load_dataset(source.hf_repo, split="train")
        rng = random.Random(99)
        indices = list(range(len(ds)))
        rng.shuffle(indices)
        for i in indices:
            if len(records) >= source.max_records:
                break
            row = ds[i]
            inst = str(row.get("instruction") or "").strip()
            inp = str(row.get("input") or "").strip()
            out = str(row.get("output") or "").strip()
            if len(inst) < 18 or len(out) < 20:
                continue
            q_text = inst if not inp else f"{inst}\nInput: {inp}"
            records.append(
                RawQuestion(
                    source_id=source.source_id,
                    source_category=source.category,
                    source_url=source.base_url,
                    external_id=f"py_{i}",
                    question_type="coding",
                    question_text=q_text,
                    correct_answer=out[:1200],
                    explanation=f"Reference Python implementation:\n{out[:1200]}",
                    raw_subject="Python Programming",
                    raw_topic="Python Algorithms & Data Processing",
                    raw_difficulty="medium",
                )
            )
        return records

    def _load_medmcqa_biotech(self, source: SourceConfig) -> List[RawQuestion]:
        """Curated extraction for Biomedical, Biotechnology, Genetics, Pharma & Environmental/Health Engineering."""
        target_subjects = {
            "Biochemistry",
            "Microbiology",
            "Pharmacology",
            "Physiology",
            "Pathology",
            "Anatomy",
            "Social & Preventive Medicine",
            "Radiology",
            "Forensic Medicine",
        }
        records: List[RawQuestion] = []
        for split in ("validation", "train"):
            if len(records) >= source.max_records:
                break
            ds = load_dataset(source.hf_repo, split=split)
            for row in ds:
                if len(records) >= source.max_records:
                    break
                subj = str(row.get("subject_name") or "").strip()
                if subj not in target_subjects:
                    continue
                exp = str(row.get("exp") or "").strip()
                if len(exp) < 25:
                    continue  # High-quality filter: keep items with genuine explanations
                opts = [str(row.get(k) or "").strip() for k in ("opa", "opb", "opc", "opd")]
                cop = row.get("cop")
                if any(not o for o in opts) or cop is None or not (0 <= int(cop) < 4):
                    continue
                cop = int(cop)
                records.append(
                    RawQuestion(
                        source_id=source.source_id,
                        source_category=source.category,
                        source_url=source.base_url,
                        external_id=f"medmcqa_{row.get('id')}",
                        question_type="mcq",
                        question_text=str(row["question"]),
                        options=opts,
                        correct_answer=opts[cop],
                        correct_option_index=cop,
                        explanation=exp,
                        raw_subject=subj,
                        raw_topic=str(row.get("topic_name") or subj),
                        raw_difficulty="hard",
                    )
                )
        return records

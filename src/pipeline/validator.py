"""Validation & Quality Assurance Service: Enforces strict answer, option, schema, and quality gates."""

from __future__ import annotations

import re
from pathlib import Path
from typing import Dict, List, Set, Tuple

import yaml

from src.models import EnrichedQuestion

RESIDUAL_HTML_RE = re.compile(r"</?(?:div|span|p|br|table|tr|td|script|style|img|a)\b[^>]*>", re.IGNORECASE)
SQL_VERB_RE = re.compile(r"\b(?:SELECT|INSERT|UPDATE|DELETE|WITH|CREATE|ALTER|DROP|EXPLAIN)\b", re.IGNORECASE)
PLACEHOLDER_RE = re.compile(r"\b(?:lorem ipsum|todo:|tbd|placeholder|null_answer)\b", re.IGNORECASE)


class ValidationService:
    """Validates every EnrichedQuestion for answer correctness, option quality, taxonomy integrity, and quality_score >= 0.70."""

    def __init__(self, taxonomy_path: Path | str = "config/taxonomy.yaml", min_quality_score: float = 0.70) -> None:
        with Path(taxonomy_path).open("r", encoding="utf-8") as fh:
            taxonomy = yaml.safe_load(fh)

        self.min_quality_score = min_quality_score
        self.valid_branches: Set[str] = {
            b for branches in taxonomy["ug_branches"].values() for b in branches
        }
        self.valid_part_a: Set[str] = {m["name"] for m in taxonomy["part_a_core_reasoning"]}
        self.valid_levels: Dict[int, Dict[str, str]] = {
            int(k): v for k, v in taxonomy["part_b_role_skill_levels"].items()
        }
        self.valid_role_skills: Dict[str, Set[str]] = {
            role: set(meta["skills"]) for role, meta in taxonomy["target_roles"].items()
        }

    def validate(self, q: EnrichedQuestion) -> Tuple[bool, float, List[str]]:
        """Returns (is_approved, quality_score, list_of_failure_reasons)."""
        errors: List[str] = []

        # 1. Stem & Formatting Checks
        stem = q.question_text.strip()
        if len(stem) < 15:
            errors.append("stem_below_min_length_15")
        if len(stem) > 3800:
            errors.append("stem_exceeds_max_length")
        alnum_chars = sum(1 for c in stem if c.isalnum())
        if alnum_chars < 10:
            errors.append("stem_insufficient_alphanumeric_content")
        if "\ufffd" in stem or "\ufffd" in q.correct_answer:
            errors.append("encoding_mojibake_detected")
        if RESIDUAL_HTML_RE.search(stem) or RESIDUAL_HTML_RE.search(q.correct_answer):
            errors.append("residual_html_markup")
        if PLACEHOLDER_RE.search(stem) or PLACEHOLDER_RE.search(q.correct_answer):
            errors.append("placeholder_text_detected")

        # 2. Answer & Option Verification
        if not q.correct_answer or not q.correct_answer.strip():
            errors.append("missing_correct_answer")

        if q.question_type == "mcq":
            if not (2 <= len(q.options) <= 12):
                errors.append("invalid_mcq_option_count")
            else:
                norm_opts = [o.strip().lower() for o in q.options]
                if any(not o for o in norm_opts):
                    errors.append("blank_mcq_option")
                if len(set(norm_opts)) != len(norm_opts):
                    errors.append("duplicate_mcq_options_within_question")
                if q.correct_option_index is None or not (0 <= q.correct_option_index < len(q.options)):
                    errors.append("invalid_correct_option_index")
                elif q.options[q.correct_option_index].strip() != q.correct_answer.strip():
                    errors.append("correct_answer_mismatch_with_option_index")
        elif q.question_type == "sql":
            if not SQL_VERB_RE.search(q.correct_answer):
                errors.append("sql_answer_missing_sql_clause")
        elif q.question_type == "coding":
            if len(q.correct_answer.strip()) < 15:
                errors.append("coding_solution_too_short")

        # 3. Explanation & Taxonomy Integrity Checks
        if not q.explanation or len(q.explanation.strip()) < 20:
            errors.append("explanation_missing_or_too_short")
        if q.ug_branch not in self.valid_branches:
            errors.append(f"invalid_ug_branch:{q.ug_branch}")
        if q.part_a_primary_metric not in self.valid_part_a:
            errors.append(f"invalid_part_a_metric:{q.part_a_primary_metric}")
        if set(q.part_a_scores.keys()) != self.valid_part_a:
            errors.append("incomplete_part_a_8_metric_vector")
        if q.part_b_target_role not in self.valid_role_skills:
            errors.append(f"invalid_target_role:{q.part_b_target_role}")
        elif q.part_b_role_skill not in self.valid_role_skills[q.part_b_target_role]:
            errors.append(f"invalid_role_skill:{q.part_b_role_skill}")
        if q.part_b_skill_level not in self.valid_levels:
            errors.append(f"invalid_skill_level:{q.part_b_skill_level}")
        else:
            expected_meta = self.valid_levels[q.part_b_skill_level]
            if q.part_b_skill_level_name != expected_meta["name"]:
                errors.append("skill_level_name_mismatch")
            if q.part_b_skill_level_meaning != expected_meta["meaning"]:
                errors.append("skill_level_meaning_mismatch")

        # 4. Composite Quality Score (0.00 - 1.00)
        score = 0.0
        # Stem quality (0.25)
        if 25 <= len(stem) <= 1500:
            score += 0.25
        elif len(stem) >= 15:
            score += 0.18

        # Answer & Option Balance (0.25)
        if q.question_type == "mcq" and len(q.options) >= 4:
            score += 0.25
        elif q.question_type == "mcq" and len(q.options) >= 2:
            score += 0.20
        elif q.question_type in ("sql", "coding", "numerical", "short_answer") and len(q.correct_answer) >= 2:
            score += 0.23

        # Explanation Richness (0.20)
        if q.explanation and not q.explanation.startswith("Verified answer:") and not q.explanation.startswith("Verified solution:"):
            score += 0.20 if len(q.explanation) >= 50 else 0.15
        elif q.explanation and len(q.explanation) >= 40:
            score += 0.12

        # Taxonomy & Metric Confidence (0.15)
        if q.part_a_scores.get(q.part_a_primary_metric, 0.0) >= 0.80 and q.subject and q.topic:
            score += 0.15
        else:
            score += 0.10

        # Formatting & Context Cleanliness (0.15)
        if not errors:
            score += 0.15

        score = round(min(1.0, score), 3)
        if score < self.min_quality_score:
            errors.append(f"quality_score_below_threshold:{score:.3f}")

        return (len(errors) == 0), score, errors

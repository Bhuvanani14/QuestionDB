"""Interactive Web Viewer & CLI Inspector for QuestionDB (MongoDB Primary + SQLite Fallback).

Usage:
    .venv\\Scripts\\python.exe scripts\\view_questions.py                   # Live MongoDB web explorer at http://127.0.0.1:8765
    .venv\\Scripts\\python.exe scripts\\view_questions.py --backend sqlite  # Local SQLite fallback
    .venv\\Scripts\\python.exe scripts\\view_questions.py --sample 10       # Prints 10 random questions from MongoDB
"""

from __future__ import annotations

import argparse
import csv
import io
import json
import os
import sqlite3
import webbrowser
from http.server import BaseHTTPRequestHandler, ThreadingHTTPServer
from pathlib import Path
from typing import Any, Dict, List, Optional, Tuple
from urllib.parse import parse_qs, urlparse

from dotenv import load_dotenv
from pymongo import ASCENDING, MongoClient

DB_PATH = Path("output/question_bank_100k.db")

HTML_PAGE = """<!DOCTYPE html>
<html lang="en">
<head>
<meta charset="UTF-8" />
<meta name="viewport" content="width=device-width, initial-scale=1.0" />
<title>QuestionDB Explorer — MongoDB Live</title>
<style>
  :root { --bg: #0f172a; --card: #1e293b; --border: #334155; --text: #f1f5f9; --muted: #94a3b8; --accent: #38bdf8; --green: #22c55e; --amber: #f59e0b; }
  * { box-sizing: border-box; font-family: system-ui, -apple-system, Segoe UI, Roboto, sans-serif; }
  body { margin: 0; background: var(--bg); color: var(--text); }
  header { padding: 18px 28px; background: #0b1220; border-bottom: 1px solid var(--border); display: flex; justify-content: space-between; align-items: center; flex-wrap: wrap; gap: 12px; }
  header h1 { margin: 0; font-size: 20px; color: var(--accent); }
  .stats { font-size: 13px; color: var(--muted); }
  .container { max-width: 1360px; margin: 0 auto; padding: 20px 24px 48px; }
  .filters { display: grid; grid-template-columns: repeat(auto-fit, minmax(200px, 1fr)); gap: 12px; background: var(--card); padding: 16px; border-radius: 10px; border: 1px solid var(--border); margin-bottom: 18px; }
  .filters label { display: block; font-size: 11px; text-transform: uppercase; letter-spacing: 0.05em; color: var(--muted); margin-bottom: 5px; }
  .filters input, .filters select { width: 100%; padding: 8px 10px; border-radius: 6px; border: 1px solid var(--border); background: #0f172a; color: var(--text); font-size: 13px; }
  .actions { display: flex; gap: 10px; align-items: center; justify-content: space-between; margin-bottom: 14px; flex-wrap: wrap; }
  button { background: var(--accent); color: #0f172a; border: none; border-radius: 6px; padding: 8px 14px; font-weight: 600; cursor: pointer; font-size: 13px; }
  button.secondary { background: #334155; color: var(--text); }
  button:disabled { opacity: 0.45; cursor: not-allowed; }
  .q-card { background: var(--card); border: 1px solid var(--border); border-radius: 10px; padding: 18px; margin-bottom: 14px; }
  .q-meta { display: flex; flex-wrap: wrap; gap: 7px; margin-bottom: 10px; font-size: 12px; }
  .badge { padding: 3px 9px; border-radius: 999px; background: #0f172a; border: 1px solid var(--border); color: #cbd5e1; }
  .badge.part-a { border-color: #38bdf8; color: #7dd3fc; }
  .badge.part-b { border-color: #a855f7; color: #d8b4fe; }
  .badge.level { border-color: #f59e0b; color: #fcd34d; }
  .badge.branch { border-color: #22c55e; color: #86efac; }
  .q-context { background: #0b1220; border-left: 3px solid var(--accent); padding: 10px 12px; border-radius: 4px; margin-bottom: 10px; font-size: 13px; color: #cbd5e1; white-space: pre-wrap; max-height: 180px; overflow-y: auto; }
  .q-text { font-size: 15px; line-height: 1.5; margin-bottom: 12px; white-space: pre-wrap; }
  .opts { list-style: none; padding: 0; margin: 0 0 12px; display: grid; gap: 6px; }
  .opts li { padding: 8px 12px; border-radius: 6px; background: #0f172a; border: 1px solid var(--border); font-size: 13.5px; }
  .opts li.correct { border-color: var(--green); background: rgba(34, 197, 94, 0.12); color: #bbf7d0; font-weight: 600; }
  .ans-box { background: rgba(34, 197, 94, 0.1); border: 1px solid rgba(34, 197, 94, 0.45); padding: 10px 12px; border-radius: 6px; margin-bottom: 10px; font-size: 13px; white-space: pre-wrap; }
  .exp-box { background: #0b1220; padding: 10px 12px; border-radius: 6px; font-size: 13px; color: #cbd5e1; white-space: pre-wrap; }
  .scores { display: flex; flex-wrap: wrap; gap: 6px; margin-top: 10px; font-size: 11px; color: var(--muted); }
  .score-pill { background: #0f172a; padding: 3px 7px; border-radius: 4px; border: 1px solid #1e293b; }
  .pager { display: flex; gap: 10px; align-items: center; }
</style>
</head>
<body>
<header>
  <h1>QuestionDB Explorer</h1>
  <div class="stats" id="headerStats">Loading metadata...</div>
</header>
<div class="container">
  <div class="filters">
    <div>
      <label>Full-Text Search</label>
      <input id="q" type="text" placeholder="e.g. SQL JOIN, Carnot, DNA, probability..." />
    </div>
    <div>
      <label>Part A: Core Reasoning</label>
      <select id="part_a"><option value="">All 8 Metrics</option></select>
    </div>
    <div>
      <label>Part B: Target Role</label>
      <select id="role"><option value="">All Roles</option></select>
    </div>
    <div>
      <label>Part B: Role Skill</label>
      <select id="skill"><option value="">All Skills</option></select>
    </div>
    <div>
      <label>Part B: Skill Level (0–4)</label>
      <select id="level">
        <option value="">All Levels (0–4)</option>
        <option value="0">0 - Not yet (No working knowledge)</option>
        <option value="1">1 - Foundational (Knows the concepts)</option>
        <option value="2">2 - Working (Can do it with guidance)</option>
        <option value="3">3 - Job-ready (Can do it alone at entry level)</option>
        <option value="4">4 - Advanced (Beyond entry-level job)</option>
      </select>
    </div>
    <div>
      <label>UG Engineering Branch (31)</label>
      <select id="branch"><option value="">All 31 Branches</option></select>
    </div>
    <div>
      <label>Difficulty</label>
      <select id="difficulty">
        <option value="">All Difficulties</option>
        <option value="Easy">Easy</option>
        <option value="Medium">Medium</option>
        <option value="Hard">Hard</option>
        <option value="Expert">Expert</option>
      </select>
    </div>
    <div>
      <label>Source</label>
      <select id="source"><option value="">All Sources</option></select>
    </div>
  </div>

  <div class="actions">
    <div>
      <button onclick="page=1; loadQuestions()">Apply Filters</button>
      <button class="secondary" onclick="resetFilters()">Reset</button>
      <button class="secondary" onclick="exportCsv()">Export Filtered CSV (up to 5,000)</button>
    </div>
    <div class="pager">
      <button class="secondary" id="prevBtn" onclick="page--; loadQuestions()">Prev</button>
      <span id="pageInfo" style="font-size:13px;color:var(--muted);">Page 1</span>
      <button class="secondary" id="nextBtn" onclick="page++; loadQuestions()">Next</button>
    </div>
  </div>

  <div id="results"></div>
</div>

<script>
let page = 1;
const pageSize = 20;
let roleSkillMap = {};

function esc(s) {
  return String(s ?? '').replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;');
}

function getParams() {
  const p = new URLSearchParams();
  for (const id of ['q','part_a','role','skill','level','branch','difficulty','source']) {
    const v = document.getElementById(id).value.trim();
    if (v) p.set(id, v);
  }
  p.set('page', page);
  p.set('page_size', pageSize);
  return p;
}

async function initMeta() {
  const res = await fetch('/api/meta');
  const m = await res.json();
  document.getElementById('headerStats').textContent =
    `${m.backend} | ${m.total.toLocaleString()} Verified Unique Questions | ${m.branches.length} UG Branches | Avg Quality ${m.avg_quality}`;

  const fill = (id, arr) => {
    const sel = document.getElementById(id);
    arr.forEach(item => {
      const opt = document.createElement('option');
      opt.value = item.name;
      opt.textContent = `${item.name} (${item.count.toLocaleString()})`;
      sel.appendChild(opt);
    });
  };
  fill('part_a', m.part_a);
  fill('role', m.roles);
  fill('branch', m.branches);
  fill('source', m.sources);
  roleSkillMap = m.role_skills;
  updateSkillDropdown();
  document.getElementById('role').addEventListener('change', updateSkillDropdown);
  document.getElementById('q').addEventListener('keydown', e => { if (e.key === 'Enter') { page = 1; loadQuestions(); } });
  loadQuestions();
}

function updateSkillDropdown() {
  const role = document.getElementById('role').value;
  const sel = document.getElementById('skill');
  sel.innerHTML = '<option value="">All Skills</option>';
  const list = role ? (roleSkillMap[role] || []) : Object.values(roleSkillMap).flat();
  const seen = new Set();
  list.forEach(item => {
    if (seen.has(item.name)) return;
    seen.add(item.name);
    const opt = document.createElement('option');
    opt.value = item.name;
    opt.textContent = role ? `${item.name} (${item.count.toLocaleString()})` : item.name;
    sel.appendChild(opt);
  });
}

function resetFilters() {
  for (const id of ['q','part_a','role','skill','level','branch','difficulty','source']) {
    document.getElementById(id).value = '';
  }
  updateSkillDropdown();
  page = 1;
  loadQuestions();
}

function exportCsv() {
  window.location.href = '/api/export_csv?' + getParams().toString();
}

async function loadQuestions() {
  const res = await fetch('/api/questions?' + getParams().toString());
  const data = await res.json();
  const totalPages = Math.max(1, Math.ceil(data.total / pageSize));
  document.getElementById('pageInfo').textContent =
    `Showing ${data.items.length} of ${data.total.toLocaleString()} matches (Page ${page} / ${totalPages.toLocaleString()})`;
  document.getElementById('prevBtn').disabled = page <= 1;
  document.getElementById('nextBtn').disabled = page >= totalPages;

  const box = document.getElementById('results');
  if (!data.items.length) {
    box.innerHTML = '<div class="q-card">No matching questions found. Try clearing one or more filters.</div>';
    return;
  }

  box.innerHTML = data.items.map(item => {
    const opts = item.options || [];
    let optsHtml = '';
    if (opts.length) {
      optsHtml = '<ul class="opts">' + opts.map((o, i) => {
        const lbl = String.fromCharCode(65 + i);
        const cls = i === item.correct_option_index ? 'correct' : '';
        return `<li class="${cls}"><strong>${lbl}.</strong> ${esc(o)}${cls ? ' ✓' : ''}</li>`;
      }).join('') + '</ul>';
    } else {
      optsHtml = `<div class="ans-box"><strong>Verified Answer (${esc(item.question_type.toUpperCase())}):</strong>\n${esc(item.correct_answer)}</div>`;
    }
    const ctxHtml = item.context ? `<div class="q-context"><strong>Context / Schema:</strong>\n${esc(item.context)}</div>` : '';
    const scoresHtml = Object.entries(item.part_a_scores || {})
      .sort((a,b) => b[1] - a[1])
      .map(([k,v]) => `<span class="score-pill">${esc(k)}: ${v}</span>`).join('');

    return `
      <div class="q-card">
        <div class="q-meta">
          <span class="badge">${esc(item.question_uid)}</span>
          <span class="badge branch">${esc(item.ug_branch)}</span>
          <span class="badge part-a">Part A: ${esc(item.part_a_primary_metric)}</span>
          <span class="badge part-b">Part B: ${esc(item.part_b_target_role)} → ${esc(item.part_b_role_skill)}</span>
          <span class="badge level">Level ${item.part_b_skill_level}: ${esc(item.part_b_skill_level_name)}</span>
          <span class="badge">${esc(item.difficulty_level)} (${item.difficulty_score})</span>
          <span class="badge">Quality: ${item.quality_score}</span>
          <span class="badge">${esc(item.source_id)}</span>
        </div>
        ${ctxHtml}
        <div class="q-text">${esc(item.question_text)}</div>
        ${optsHtml}
        <div class="exp-box"><strong>Explanation:</strong> ${esc(item.explanation)}</div>
        <div class="scores">${scoresHtml}</div>
      </div>`;
  }).join('');
}

initMeta();
</script>
</body>
</html>
"""


class BackendAdapter:
    """Unified query adapter for MongoDB (primary) and SQLite (fallback)."""

    def __init__(self, backend: str = "mongodb") -> None:
        self.backend = backend
        self._meta_cache: Optional[Dict[str, Any]] = None
        self._mongo_client: Optional[MongoClient] = None
        self._mongo_db = None

        if backend == "mongodb":
            load_dotenv(".env")
            uri = os.getenv("MONGODB_URI") or "mongodb://localhost:27017"
            db_name = os.getenv("MONGODB_DB_NAME") or "question_db"
            self._mongo_client = MongoClient(uri, serverSelectionTimeoutMS=15000)
            self._mongo_client.admin.command("ping")
            self._mongo_db = self._mongo_client[db_name]
            self.backend_label = f"MongoDB ({db_name})"
        else:
            self.backend_label = f"SQLite ({DB_PATH.name})"

    def _mongo_filter(self, params: Dict[str, List[str]]) -> Dict[str, Any]:
        flt: Dict[str, Any] = {}
        q = (params.get("q") or [""])[0].strip()
        if q:
            flt["$text"] = {"$search": q}
        mapping = {
            "part_a": "part_a.primary_metric",
            "role": "part_b.target_role",
            "skill": "part_b.role_skill",
            "branch": "ug_branch",
            "difficulty": "difficulty_level",
            "source": "source_id",
        }
        for k, field in mapping.items():
            v = (params.get(k) or [""])[0].strip()
            if v:
                flt[field] = v
        lvl = (params.get("level") or [""])[0].strip()
        if lvl.isdigit():
            flt["part_b.skill_level"] = int(lvl)
        return flt

    def get_meta(self) -> Dict[str, Any]:
        if self._meta_cache is not None:
            return self._meta_cache

        if self.backend == "mongodb":
            col = self._mongo_db["questions"]
            total = col.estimated_document_count()
            avg_res = list(col.aggregate([{"$group": {"_id": None, "avg": {"$avg": "$quality_score"}}}]))
            avg_q = round(avg_res[0]["avg"], 3) if avg_res else 0.0

            def facet_counts(field: str) -> List[Dict[str, Any]]:
                return [
                    {"name": r["_id"], "count": r["c"]}
                    for r in col.aggregate([{"$group": {"_id": f"${field}", "c": {"$sum": 1}}}, {"$sort": {"c": -1}}])
                ]

            role_skills: Dict[str, List[Dict[str, Any]]] = {}
            for r in col.aggregate(
                [
                    {"$group": {"_id": {"role": "$part_b.target_role", "skill": "$part_b.role_skill"}, "c": {"$sum": 1}}},
                    {"$sort": {"c": -1}},
                ]
            ):
                role_skills.setdefault(r["_id"]["role"], []).append({"name": r["_id"]["skill"], "count": r["c"]})

            self._meta_cache = {
                "backend": self.backend_label,
                "total": total,
                "avg_quality": avg_q,
                "part_a": facet_counts("part_a.primary_metric"),
                "roles": facet_counts("part_b.target_role"),
                "branches": facet_counts("ug_branch"),
                "sources": facet_counts("source_id"),
                "role_skills": role_skills,
            }
            return self._meta_cache

        conn = sqlite3.connect(str(DB_PATH))
        try:
            total, avg_q = conn.execute("SELECT COUNT(*), ROUND(AVG(quality_score), 3) FROM questions").fetchone()
            part_a = [{"name": r[0], "count": r[1]} for r in conn.execute("SELECT part_a_primary_metric, COUNT(*) c FROM questions GROUP BY 1 ORDER BY c DESC")]
            roles = [{"name": r[0], "count": r[1]} for r in conn.execute("SELECT part_b_target_role, COUNT(*) c FROM questions GROUP BY 1 ORDER BY c DESC")]
            branches = [{"name": r[0], "count": r[1]} for r in conn.execute("SELECT ug_branch, COUNT(*) c FROM questions GROUP BY 1 ORDER BY c DESC")]
            sources = [{"name": r[0], "count": r[1]} for r in conn.execute("SELECT source_id, COUNT(*) c FROM questions GROUP BY 1 ORDER BY c DESC")]
            role_skills = {}
            for r in conn.execute("SELECT part_b_target_role, part_b_role_skill, COUNT(*) c FROM questions GROUP BY 1, 2 ORDER BY c DESC"):
                role_skills.setdefault(r[0], []).append({"name": r[1], "count": r[2]})
            self._meta_cache = {
                "backend": self.backend_label,
                "total": total,
                "avg_quality": avg_q,
                "part_a": part_a,
                "roles": roles,
                "branches": branches,
                "sources": sources,
                "role_skills": role_skills,
            }
            return self._meta_cache
        finally:
            conn.close()

    def query_questions(self, params: Dict[str, List[str]], page: int, page_size: int) -> Tuple[int, List[Dict[str, Any]]]:
        offset = (page - 1) * page_size

        if self.backend == "mongodb":
            col = self._mongo_db["questions"]
            flt = self._mongo_filter(params)
            total = col.estimated_document_count() if not flt else col.count_documents(flt)
            cursor = col.find(flt, {"_id": 0})
            if "$text" not in flt:
                cursor = cursor.sort("question_uid", ASCENDING)
            docs = list(cursor.skip(offset).limit(page_size))
            items = [
                {
                    "question_uid": d["question_uid"],
                    "source_id": d["source_id"],
                    "question_type": d["question_type"],
                    "question_text": d["question_text"],
                    "context": d.get("context"),
                    "options": d.get("options", []),
                    "correct_answer": d["correct_answer"],
                    "correct_option_index": d.get("correct_option_index"),
                    "explanation": d["explanation"],
                    "ug_branch": d["ug_branch"],
                    "subject": d["subject"],
                    "topic": d["topic"],
                    "part_a_primary_metric": d["part_a"]["primary_metric"],
                    "part_a_scores": d["part_a"]["scores"],
                    "part_b_target_role": d["part_b"]["target_role"],
                    "part_b_role_skill": d["part_b"]["role_skill"],
                    "part_b_skill_level": d["part_b"]["skill_level"],
                    "part_b_skill_level_name": d["part_b"]["skill_level_name"],
                    "difficulty_level": d["difficulty_level"],
                    "difficulty_score": d["difficulty_score"],
                    "quality_score": d["quality_score"],
                }
                for d in docs
            ]
            return total, items

        conn = sqlite3.connect(str(DB_PATH))
        conn.row_factory = sqlite3.Row
        try:
            clauses, args = [], []
            q = (params.get("q") or [""])[0].strip()
            if q:
                safe_q = '"' + q.replace('"', '""') + '"'
                clauses.append("question_uid IN (SELECT question_uid FROM questions_fts WHERE questions_fts MATCH ?)")
                args.append(safe_q)
            for pk, col_name in {
                "part_a": "part_a_primary_metric",
                "role": "part_b_target_role",
                "skill": "part_b_role_skill",
                "branch": "ug_branch",
                "difficulty": "difficulty_level",
                "source": "source_id",
            }.items():
                v = (params.get(pk) or [""])[0].strip()
                if v:
                    clauses.append(f"{col_name} = ?")
                    args.append(v)
            lvl = (params.get("level") or [""])[0].strip()
            if lvl.isdigit():
                clauses.append("part_b_skill_level = ?")
                args.append(int(lvl))
            where_sql = (" WHERE " + " AND ".join(clauses)) if clauses else ""
            total = conn.execute(f"SELECT COUNT(*) FROM questions{where_sql}", args).fetchone()[0]
            rows = conn.execute(
                f"SELECT * FROM questions{where_sql} ORDER BY id ASC LIMIT ? OFFSET ?",
                [*args, page_size, offset],
            ).fetchall()
            items = []
            for r in rows:
                d = dict(r)
                d["options"] = json.loads(d.pop("options_json"))
                d["part_a_scores"] = json.loads(d.pop("part_a_scores_json"))
                items.append(d)
            return total, items
        finally:
            conn.close()

    def sample(self, limit: int) -> List[Dict[str, Any]]:
        if self.backend == "mongodb":
            docs = list(self._mongo_db["questions"].aggregate([{"$sample": {"size": limit}}]))
            return [
                {
                    "question_uid": d["question_uid"],
                    "ug_branch": d["ug_branch"],
                    "part_a_primary_metric": d["part_a"]["primary_metric"],
                    "part_b_target_role": d["part_b"]["target_role"],
                    "part_b_role_skill": d["part_b"]["role_skill"],
                    "part_b_skill_level": d["part_b"]["skill_level"],
                    "part_b_skill_level_name": d["part_b"]["skill_level_name"],
                    "question_text": d["question_text"],
                    "options": d.get("options", []),
                    "correct_answer": d["correct_answer"],
                    "explanation": d["explanation"],
                }
                for d in docs
            ]
        _, items = self.query_questions({}, 1, limit)
        return items


ADAPTER: Optional[BackendAdapter] = None


class QuestionExplorerHandler(BaseHTTPRequestHandler):
    def log_message(self, format: str, *args: Any) -> None:
        return

    def _send_json(self, payload: Any, status: int = 200) -> None:
        body = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        self.send_response(status)
        self.send_header("Content-Type", "application/json; charset=utf-8")
        self.send_header("Content-Length", str(len(body)))
        self.end_headers()
        self.wfile.write(body)

    def do_GET(self) -> None:
        assert ADAPTER is not None
        parsed = urlparse(self.path)
        params = parse_qs(parsed.query)

        if parsed.path in ("/", "/index.html"):
            body = HTML_PAGE.encode("utf-8")
            self.send_response(200)
            self.send_header("Content-Type", "text/html; charset=utf-8")
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        if parsed.path == "/api/meta":
            self._send_json(ADAPTER.get_meta())
            return

        if parsed.path == "/api/questions":
            page = max(1, int((params.get("page") or ["1"])[0]))
            page_size = min(100, max(5, int((params.get("page_size") or ["20"])[0])))
            total, items = ADAPTER.query_questions(params, page, page_size)
            self._send_json({"total": total, "page": page, "page_size": page_size, "items": items})
            return

        if parsed.path == "/api/export_csv":
            _, items = ADAPTER.query_questions(params, 1, 5000)
            buf = io.StringIO()
            cols = [
                "question_uid", "ug_branch", "subject", "topic", "part_a_primary_metric",
                "part_b_target_role", "part_b_role_skill", "part_b_skill_level", "part_b_skill_level_name",
                "difficulty_level", "quality_score", "question_type", "question_text", "options",
                "correct_answer", "explanation", "source_id",
            ]
            writer = csv.writer(buf)
            writer.writerow(cols)
            for item in items:
                writer.writerow([json.dumps(item[c], ensure_ascii=False) if c == "options" else item.get(c, "") for c in cols])
            body = buf.getvalue().encode("utf-8-sig")
            self.send_response(200)
            self.send_header("Content-Type", "text/csv; charset=utf-8")
            self.send_header("Content-Disposition", 'attachment; filename="questiondb_mongodb_filtered.csv"')
            self.send_header("Content-Length", str(len(body)))
            self.end_headers()
            self.wfile.write(body)
            return

        self._send_json({"error": "Not found"}, status=404)


def main() -> None:
    global ADAPTER
    parser = argparse.ArgumentParser(description="Interactive Web Viewer for QuestionDB.")
    parser.add_argument("--backend", choices=["mongodb", "sqlite"], default="mongodb", help="Database backend (default: mongodb)")
    parser.add_argument("--port", type=int, default=8765, help="Port to serve web explorer (default: 8765)")
    parser.add_argument("--sample", type=int, default=0, help="Print N random questions to terminal instead of starting server")
    parser.add_argument("--no-browser", action="store_true", help="Do not auto-open browser tab")
    args = parser.parse_args()

    ADAPTER = BackendAdapter(backend=args.backend)

    if args.sample > 0:
        for i, r in enumerate(ADAPTER.sample(args.sample), 1):
            print(f"\n[{i}] {r['question_uid']} | {r['ug_branch']} | Part A: {r['part_a_primary_metric']} | "
                  f"Part B: {r['part_b_target_role']} -> {r['part_b_role_skill']} (L{r['part_b_skill_level']} {r['part_b_skill_level_name']})")
            print(f"Q: {r['question_text'][:240]}")
            for idx, o in enumerate(r.get("options", [])):
                print(f"   {chr(65+idx)}. {o}")
            print(f"Ans: {r['correct_answer'][:180]}")
            print(f"Exp: {r['explanation'][:200]}")
        return

    server = ThreadingHTTPServer(("127.0.0.1", args.port), QuestionExplorerHandler)
    url = f"http://127.0.0.1:{args.port}"
    print(f"QuestionDB Explorer ({ADAPTER.backend_label}) running at {url} (Press Ctrl+C to stop)")
    if not args.no_browser:
        webbrowser.open(url)
    try:
        server.serve_forever()
    except KeyboardInterrupt:
        print("\nStopped QuestionDB Explorer.")


if __name__ == "__main__":
    main()

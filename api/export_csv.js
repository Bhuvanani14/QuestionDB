const { getDb, buildFilter, mapDoc } = require("./_db");

function csvEscape(val) {
  if (val === null || val === undefined) return "";
  const s = typeof val === "object" ? JSON.stringify(val) : String(val);
  if (/[",\n\r]/.test(s)) {
    return '"' + s.replace(/"/g, '""') + '"';
  }
  return s;
}

module.exports = async (req, res) => {
  try {
    const db = await getDb();
    const col = db.collection("questions");
    const filter = buildFilter(req.query || {});

    let cursor = col.find(filter, { projection: { _id: 0 } });
    if (!filter.$text) {
      cursor = cursor.sort({ question_uid: 1 });
    }
    const docs = await cursor.limit(2000).toArray();

    const cols = [
      "question_uid",
      "ug_branch",
      "subject",
      "topic",
      "part_a_primary_metric",
      "part_b_target_role",
      "part_b_role_skill",
      "part_b_skill_level",
      "part_b_skill_level_name",
      "difficulty_level",
      "quality_score",
      "question_type",
      "question_text",
      "options",
      "correct_answer",
      "explanation",
      "source_id",
    ];

    const lines = [cols.join(",")];
    for (const d of docs) {
      const m = mapDoc(d);
      lines.push(cols.map((c) => csvEscape(m[c])).join(","));
    }

    const csvBody = "\uFEFF" + lines.join("\n");
    res.setHeader("Content-Type", "text/csv; charset=utf-8");
    res.setHeader("Content-Disposition", 'attachment; filename="questiondb_filtered.csv"');
    return res.status(200).send(csvBody);
  } catch (err) {
    console.error("Error in /api/export_csv:", err);
    return res.status(500).json({ error: err.message || "Internal server error" });
  }
};

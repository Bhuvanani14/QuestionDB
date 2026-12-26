const { MongoClient } = require("mongodb");

let cachedClient = null;
let cachedDb = null;

async function getDb() {
  if (cachedDb) return cachedDb;

  const uri = (process.env.MONGODB_URI || "").trim();
  const dbName = (process.env.MONGODB_DB_NAME || "question_db").trim();
  if (!uri) {
    throw new Error("MONGODB_URI environment variable is not configured.");
  }

  if (!cachedClient) {
    cachedClient = new MongoClient(uri, {
      maxPoolSize: 10,
      serverSelectionTimeoutMS: 10000,
    });
    await cachedClient.connect();
  }
  cachedDb = cachedClient.db(dbName);
  return cachedDb;
}

function buildFilter(query) {
  const filter = {};
  const q = (query.q || "").trim();
  if (q) {
    filter.$text = { $search: q };
  }

  const fieldMap = {
    part_a: "part_a.primary_metric",
    role: "part_b.target_role",
    skill: "part_b.role_skill",
    branch: "ug_branch",
    difficulty: "difficulty_level",
    source: "source_id",
  };

  for (const [param, field] of Object.entries(fieldMap)) {
    const val = (query[param] || "").trim();
    if (val) filter[field] = val;
  }

  const lvl = (query.level ?? "").toString().trim();
  if (lvl !== "" && /^[0-4]$/.test(lvl)) {
    filter["part_b.skill_level"] = parseInt(lvl, 10);
  }

  return filter;
}

function mapDoc(d) {
  return {
    question_uid: d.question_uid,
    source_id: d.source_id,
    source_category: d.source_category,
    question_type: d.question_type,
    question_text: d.question_text,
    context: d.context || null,
    options: d.options || [],
    correct_answer: d.correct_answer,
    correct_option_index:
      d.correct_option_index !== undefined && d.correct_option_index !== null
        ? d.correct_option_index
        : null,
    explanation: d.explanation,
    ug_branch: d.ug_branch,
    ug_branch_tier: d.ug_branch_tier,
    subject: d.subject,
    topic: d.topic,
    audience: d.audience,
    part_a_primary_metric: d.part_a?.primary_metric || "",
    part_a_secondary_metric: d.part_a?.secondary_metric || null,
    part_a_scores: d.part_a?.scores || {},
    part_b_target_role: d.part_b?.target_role || "",
    part_b_role_skill: d.part_b?.role_skill || "",
    part_b_skill_level: d.part_b?.skill_level ?? 0,
    part_b_skill_level_name: d.part_b?.skill_level_name || "",
    part_b_skill_level_meaning: d.part_b?.skill_level_meaning || "",
    difficulty_level: d.difficulty_level,
    difficulty_score: d.difficulty_score,
    quality_score: d.quality_score,
  };
}

module.exports = { getDb, buildFilter, mapDoc };

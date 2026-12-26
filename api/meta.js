const { getDb } = require("./_db");

module.exports = async (req, res) => {
  try {
    const db = await getDb();
    const col = db.collection("questions");

    const [total, avgArr, partA, roles, branches, sources, roleSkillDocs] = await Promise.all([
      col.estimatedDocumentCount(),
      col.aggregate([{ $group: { _id: null, avg: { $avg: "$quality_score" } } }]).toArray(),
      col.aggregate([{ $group: { _id: "$part_a.primary_metric", count: { $sum: 1 } } }, { $sort: { count: -1 } }]).toArray(),
      col.aggregate([{ $group: { _id: "$part_b.target_role", count: { $sum: 1 } } }, { $sort: { count: -1 } }]).toArray(),
      col.aggregate([{ $group: { _id: "$ug_branch", count: { $sum: 1 } } }, { $sort: { count: -1 } }]).toArray(),
      col.aggregate([{ $group: { _id: "$source_id", count: { $sum: 1 } } }, { $sort: { count: -1 } }]).toArray(),
      col
        .aggregate([
          { $group: { _id: { role: "$part_b.target_role", skill: "$part_b.role_skill" }, count: { $sum: 1 } } },
          { $sort: { count: -1 } },
        ])
        .toArray(),
    ]);

    const roleSkills = {};
    for (const r of roleSkillDocs) {
      const role = r._id.role;
      if (!roleSkills[role]) roleSkills[role] = [];
      roleSkills[role].push({ name: r._id.skill, count: r.count });
    }

    const avgQuality = avgArr.length ? Number(avgArr[0].avg.toFixed(3)) : 0.947;

    res.setHeader("Cache-Control", "s-maxage=300, stale-while-revalidate=600");
    return res.status(200).json({
      backend: `MongoDB Atlas (${db.databaseName})`,
      total,
      avg_quality: avgQuality,
      part_a: partA.map((x) => ({ name: x._id, count: x.count })),
      roles: roles.map((x) => ({ name: x._id, count: x.count })),
      branches: branches.map((x) => ({ name: x._id, count: x.count })),
      sources: sources.map((x) => ({ name: x._id, count: x.count })),
      role_skills: roleSkills,
    });
  } catch (err) {
    console.error("Error in /api/meta:", err);
    return res.status(500).json({ error: err.message || "Internal server error" });
  }
};

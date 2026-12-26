const { getDb, buildFilter, mapDoc } = require("./_db");

module.exports = async (req, res) => {
  try {
    const db = await getDb();
    const col = db.collection("questions");

    const filter = buildFilter(req.query || {});
    const page = Math.max(1, parseInt(req.query.page || "1", 10) || 1);
    const pageSize = Math.min(100, Math.max(5, parseInt(req.query.page_size || "20", 10) || 20));
    const offset = (page - 1) * pageSize;

    const isFiltered = Object.keys(filter).length > 0;
    const totalPromise = isFiltered ? col.countDocuments(filter) : col.estimatedDocumentCount();

    let cursor = col.find(filter, { projection: { _id: 0 } });
    if (!filter.$text) {
      cursor = cursor.sort({ question_uid: 1 });
    }

    const [total, docs] = await Promise.all([
      totalPromise,
      cursor.skip(offset).limit(pageSize).toArray(),
    ]);

    res.setHeader("Cache-Control", "s-maxage=30, stale-while-revalidate=60");
    return res.status(200).json({
      total,
      page,
      page_size: pageSize,
      items: docs.map(mapDoc),
    });
  } catch (err) {
    console.error("Error in /api/questions:", err);
    return res.status(500).json({ error: err.message || "Internal server error" });
  }
};

import os
from typing import List, Optional
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

import core

HERE = os.path.dirname(__file__)
app = FastAPI(title="Muraiyedu")
app.mount("/static", StaticFiles(directory=os.path.join(HERE, "static")), name="static")


@app.on_event("startup")
def startup():
    core.init_db()


@app.get("/")
def citizen():
    return FileResponse(os.path.join(HERE, "static", "index.html"))


@app.get("/admin")
def admin():
    return FileResponse(os.path.join(HERE, "static", "admin.html"))


# ---------- citizen API ----------
class TextIn(BaseModel):
    text: str = ""


class ComplaintIn(BaseModel):
    raw_text: str
    category: Optional[str] = None
    ward: Optional[int] = None
    landmark: Optional[str] = None
    duration: Optional[str] = None
    confidence: Optional[float] = None
    needs_review: bool = False


@app.post("/api/understand")
def understand(b: TextIn):
    return core.understand(b.text)


@app.post("/api/parse_ref")
def parse_ref(b: TextIn):
    return {"reference": core.parse_digits(b.text)}


@app.post("/api/complaints")
def create_complaint(c: ComplaintIn):
    with core.db() as con:
        return core.save_complaint(con, c.raw_text, c.category, c.ward, c.landmark,
                                   c.duration, c.confidence, c.needs_review)


@app.get("/api/status/{reference}")
def status(reference: str):
    with core.db() as con:
        r = con.execute("""SELECT c.reference, c.status, c.category, c.ward, i.count
                           FROM complaints c JOIN issues i ON i.id=c.issue_id WHERE c.reference=?""",
                        (reference,)).fetchone()
    if not r:
        raise HTTPException(404, "not found")
    return dict(r)


# ---------- officer API ----------
@app.get("/api/admin/issues")
def admin_issues():
    with core.db() as con:
        sp = core.spikes(con)
        rows = con.execute("""SELECT i.*, MIN(c.created_at) first_at, MAX(c.created_at) last_at,
            SUM(c.simulated) sim, GROUP_CONCAT(c.flags, ';') flags
            FROM issues i JOIN complaints c ON c.issue_id=i.id GROUP BY i.id""").fetchall()
    out = []
    for r in rows:
        s = sp.get((r["ward"], r["category"]), {"last24": 0, "avg7": 0, "spike": False})
        out.append({"id": r["id"], "category": r["category"], "ward": r["ward"], "count": r["count"],
                    "status": r["status"], "label": r["label"], "first_at": core.to_z(r["first_at"]),
                    "last_at": core.to_z(r["last_at"]), "simulated": bool(r["sim"]),
                    "flags": sorted({f for f in (r["flags"] or "").split(";") if f}),
                    "spike": s["spike"], "last24": s["last24"], "avg7": s["avg7"]})
    return out


@app.get("/api/admin/issues/{iid}/complaints")
def issue_complaints(iid: int):
    with core.db() as con:
        rows = con.execute("""SELECT id, reference, raw_text, category, ward, landmark, duration, confidence,
                              status, created_at, flags, simulated FROM complaints
                              WHERE issue_id=? ORDER BY created_at""", (iid,)).fetchall()
    return [{**dict(r), "created_at": core.to_z(r["created_at"])} for r in rows]


class StatusIn(BaseModel):
    status: str


@app.post("/api/admin/issues/{iid}/status")
def set_status(iid: int, b: StatusIn):
    if b.status not in core.STATUSES:
        raise HTTPException(400, "bad status")
    with core.db() as con:
        con.execute("UPDATE issues SET status=? WHERE id=?", (b.status, iid))
        con.execute("UPDATE complaints SET status=? WHERE issue_id=?", (b.status, iid))
    return {"ok": True}


class RelabelIn(BaseModel):
    label: Optional[str] = None
    category: Optional[str] = None
    ward: Optional[int] = None


@app.post("/api/admin/issues/{iid}/relabel")
def relabel(iid: int, b: RelabelIn):
    if b.category and b.category not in core.CATEGORIES:
        raise HTTPException(400, "bad category")
    with core.db() as con:
        cur = con.execute("SELECT * FROM issues WHERE id=?", (iid,)).fetchone()
        if not cur:
            raise HTTPException(404)
        cat, ward = b.category or cur["category"], b.ward if b.ward is not None else cur["ward"]
        con.execute("UPDATE issues SET label=?, category=?, ward=? WHERE id=?",
                    (b.label or None, cat, ward, iid))
        con.execute("UPDATE complaints SET category=?, ward=? WHERE issue_id=?", (cat, ward, iid))
    return {"ok": True}


class MergeIn(BaseModel):
    ids: List[int]
    into: int


@app.post("/api/admin/merge")
def merge(b: MergeIn):
    with core.db() as con:
        tgt = con.execute("SELECT * FROM issues WHERE id=?", (b.into,)).fetchone()
        if not tgt:
            raise HTTPException(404)
        for i in b.ids:
            if i == b.into:
                continue
            con.execute("UPDATE complaints SET issue_id=?, category=?, ward=? WHERE issue_id=?",
                        (b.into, tgt["category"], tgt["ward"], i))
            con.execute("DELETE FROM issues WHERE id=?", (i,))
        core.recount(con, b.into)
    return {"ok": True}


class SplitIn(BaseModel):
    complaint_ids: List[int]


@app.post("/api/admin/issues/{iid}/split")
def split(iid: int, b: SplitIn):
    with core.db() as con:
        src = con.execute("SELECT * FROM issues WHERE id=?", (iid,)).fetchone()
        if not src:
            raise HTTPException(404)
        n = con.execute("SELECT COUNT(*) FROM complaints WHERE issue_id=?", (iid,)).fetchone()[0]
        if not b.complaint_ids or len(b.complaint_ids) >= n:
            raise HTTPException(400, "select some, but not all, complaints")
        new = con.execute("INSERT INTO issues(category, ward, count, status) VALUES(?,?,0,'received')",
                          (src["category"], src["ward"])).lastrowid
        q = ",".join("?" * len(b.complaint_ids))
        con.execute(f"UPDATE complaints SET issue_id=? WHERE issue_id=? AND id IN ({q})",
                    [new, iid, *b.complaint_ids])
        core.recount(con, iid)
        core.recount(con, new)
    return {"ok": True, "issue_id": new}

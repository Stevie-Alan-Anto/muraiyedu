"""Muraiyedu core: understanding, masking, grouping, spikes, seed data."""
import os, re, random, sqlite3, difflib
from contextlib import contextmanager
from datetime import datetime, timedelta, timezone

DB_PATH = os.environ.get("MURAIYEDU_DB", os.path.join(os.path.dirname(__file__), "muraiyedu.db"))
CATEGORIES = ["water", "drainage", "lighting", "garbage", "road"]
STATUSES = ["received", "grouped", "assigned", "fixed"]

# ---------- time ----------
def now():
    return datetime.now(timezone.utc).replace(tzinfo=None, microsecond=0)

def iso(dt):
    return dt.isoformat(sep=" ")

def to_z(s):
    return s.replace(" ", "T") + "Z" if s else None

# ---------- db ----------
@contextmanager
def db():
    con = sqlite3.connect(DB_PATH)
    con.row_factory = sqlite3.Row
    try:
        yield con
        con.commit()
    finally:
        con.close()

def init_db():
    with db() as con:
        con.executescript("""
        CREATE TABLE IF NOT EXISTS issues(
          id INTEGER PRIMARY KEY AUTOINCREMENT, category TEXT, ward INTEGER,
          count INTEGER DEFAULT 1, status TEXT DEFAULT 'received', label TEXT);
        CREATE TABLE IF NOT EXISTS complaints(
          id INTEGER PRIMARY KEY AUTOINCREMENT, reference TEXT UNIQUE, raw_text TEXT,
          category TEXT, ward INTEGER, landmark TEXT, duration TEXT, confidence REAL,
          status TEXT, issue_id INTEGER, created_at TEXT,
          flags TEXT DEFAULT '', simulated INTEGER DEFAULT 0);
        CREATE INDEX IF NOT EXISTS ix_c_issue ON complaints(issue_id);
        CREATE INDEX IF NOT EXISTS ix_c_time ON complaints(created_at);
        """)
        if con.execute("SELECT COUNT(*) FROM complaints").fetchone()[0] == 0:
            seed(con)

# ---------- understanding ----------
TAMIL_DIGITS = str.maketrans("௦௧௨௩௪௫௬௭௮௯", "0123456789")

CAT_KW = {
    "water": ["thanni", "tanni", "thaneer", "taneer", "thanneer", "தண்ணீர்", "தண்ணி", "தன்னி", "குடிநீர்",
              "குழாய்", "kuzhai", "kuzhaai", "kulai", "kulaai", "kuzhay", "pipe", "pipeline", "tap", "water",
              "leak", "லீக்", "கசிவு", "kasivu", "gasivu", "motor", "மோட்டார்", "வாட்டர்", "பைப்", "நல்லி", "nalli"],
    "drainage": ["சாக்கடை", "சாக்கடி", "கழிவுநீர்", "கழிவு நீர்", "வடிகால்", "கால்வாய்", "sakkadai", "sakkadi",
                 "sakadai", "drain", "drainage", "டிரைனேஜ்", "டிரெயின்", "kalvai", "gutter", "sewage", "sewer",
                 "அடைப்பு", "adaipu", "adaichiduchu", "adaichuduchu", "adaichu", "நிரம்பி", "overflow", "கழிவு"],
    "lighting": ["தெருவிளக்கு", "விளக்கு", "லைட்", "vilakku", "street light", "streetlight", "light", "lite",
                 "bulb", "பல்பு", "எரியல", "எரியவில்லை", "eriyala", "eriyalai", "இருட்டு", "iruttu", "dark", "lamp"],
    "garbage": ["குப்பை", "kuppai", "kuppa", "garbage", "trash", "waste", "dustbin", "குப்பைத்தொட்டி", "edukala",
                "edukkala", "எடுக்கல", "எடுக்கவில்லை", "நாற்றம்", "naatram", "smell", "dump", "கார்பேஜ்"],
    "road": ["சாலை", "ரோடு", "road", "தார்", "pothole", "பள்ளம்", "pallam", "குழி", "kuzhi", "paving", "speed breaker"],
}

LANDMARKS = [  # (label, keywords) -- order = tie-break priority
    ("ரேஷன் கடை அருகில்", ["ரேஷன்", "ration"]),
    ("மசூதி அருகில்", ["பள்ளிவாசல்", "மசூதி", "mosque", "masjid"]),
    ("தேவாலயம் அருகில்", ["தேவாலயம்", "சர்ச்", "church"]),
    ("மருத்துவமனை அருகில்", ["மருத்துவமனை", "ஆஸ்பத்திரி", "aspathri", "hospital"]),
    ("பேருந்து நிலையம் அருகில்", ["பேருந்து நிலையம்", "பஸ் ஸ்டாண்ட்", "bus stand", "busstand", "bus stop", "பஸ் நிலையம்"]),
    ("பள்ளி அருகில்", ["பள்ளி", "palli", "school"]),
    ("கடை அருகில்", ["கடை", "kadai", "shop"]),
    ("கோயில் அருகில்", ["கோயில்", "கோவில்", "kovil", "koyil", "koil", "temple"]),
    ("அலுவலகம் அருகில்", ["அலுவலகம்", "பஞ்சாயத்து", "office", "panchayat"]),
]

NUM_WORDS = {
    "one": 1, "ஒன்று": 1, "onnu": 1, "ஒண்ணு": 1, "ஒரு": 1, "oru": 1,
    "two": 2, "இரண்டு": 2, "rendu": 2, "ரெண்டு": 2,
    "three": 3, "மூன்று": 3, "moonu": 3, "மூணு": 3,
    "four": 4, "நான்கு": 4, "naalu": 4, "நாலு": 4,
    "five": 5, "ஐந்து": 5, "anju": 5, "அஞ்சு": 5,
    "six": 6, "ஆறு": 6, "aaru": 6,
    "seven": 7, "ஏழு": 7, "ezhu": 7,
    "eight": 8, "எட்டு": 8, "ettu": 8,
    "nine": 9, "ஒன்பது": 9, "onbadhu": 9, "ஒம்பது": 9,
    "ten": 10, "பத்து": 10, "pathu": 10,
    "eleven": 11, "பதினொன்று": 11, "twelve": 12, "பன்னிரண்டு": 12, "பன்னிரெண்டு": 12, "pannirendu": 12,
    "thirteen": 13, "பதின்மூன்று": 13, "fourteen": 14, "பதினான்கு": 14, "fifteen": 15, "பதினைந்து": 15,
    "sixteen": 16, "பதினாறு": 16, "seventeen": 17, "பதினேழு": 17, "eighteen": 18, "பதினெட்டு": 18,
    "nineteen": 19, "பத்தொன்பது": 19, "twenty": 20, "இருபது": 20,
}
DIGIT_WORDS = {"zero": 0, "பூஜ்யம்": 0, "பூஜ்ஜியம்": 0, "poojyam": 0, "சுழியம்": 0}
DIGIT_WORDS.update({k: v for k, v in NUM_WORDS.items() if v <= 9 and k not in ("ஒரு", "oru")})

WARD_KW = ["வார்டு", "வார்ட்", "வாட்டு", "ward", "vard", "wart"]
WARD_FILLER = {"number", "no", "no.", "num", "எண்", "நம்பர்", "நெ", "எண்ணில்", "number."}
ORD_SUFFIX = ["ஆவது", "வது", "th", "nd", "st", "rd"]
UNITS = [("நாள்", "day"), ("நாளா", "day"), ("நாட்கள்", "day"), ("naal", "day"), ("day", "day"),
         ("வாரம்", "week"), ("vaaram", "week"), ("week", "week"),
         ("மாதம்", "month"), ("maasam", "month"), ("month", "month"),
         ("மணி", "hour"), ("hour", "hour")]


def norm(text):
    t = (text or "").lower().translate(TAMIL_DIGITS)
    return re.sub(r"[^\w\s.\u0B80-\u0BFF]", " ", t)


def _kw_search(text, kw):
    if re.search("[a-z]", kw):
        return re.search(r"(?<![a-z])" + re.escape(kw), text)
    return re.search("(?<!\u0BCD)" + re.escape(kw), text)  # not inside a conjunct, e.g. கடை in சாக்கடை


def find_category(text):
    best, best_key = None, None
    for cat, kws in CAT_KW.items():
        score, first = 0, 10 ** 9
        for kw in kws:
            m = _kw_search(text, kw)
            if m:
                score += len(kw)
                first = min(first, m.start())
        if score and (best_key is None or (-score, first) < best_key):
            best, best_key = cat, (-score, first)
    return best


def find_landmark(text):
    hits = []
    for prio, (label, kws) in enumerate(LANDMARKS):
        for kw in kws:
            m = _kw_search(text, kw)
            if m:
                hits.append((m.start(), prio, label))
    return min(hits)[2] if hits else None


def tok_num(tok):
    tok = tok.strip(".,")
    for s in ORD_SUFFIX:
        if tok.endswith(s) and len(tok) > len(s):
            tok = tok[: -len(s)]
            break
    if tok.isdigit():
        n = int(tok)
        return n if 1 <= n <= 99 else None
    return NUM_WORDS.get(tok)


def find_ward(text):
    toks = text.split()
    for i, tok in enumerate(toks):
        if not any(tok.startswith(k) for k in WARD_KW):
            continue
        j = i + 1
        while j < len(toks) and j <= i + 3 and toks[j] in WARD_FILLER:
            j += 1
        if j < len(toks) and tok_num(toks[j]):
            return tok_num(toks[j])
        for k in (i - 1, i - 2):
            if k >= 0 and tok_num(toks[k]):
                return tok_num(toks[k])
    return None


def find_duration(text):
    toks = text.split()
    for i, tok in enumerate(toks):
        for key, unit in UNITS:
            if (key in tok) if not key.isascii() else re.fullmatch(key + r"(s|a|aa|ah)?", tok):
                n = tok_num(toks[i - 1]) if i > 0 else None
                if n is None:
                    return f"several {unit}s"
                return f"{n} {unit}" + ("" if n == 1 else "s")
    return None


def understand(text):
    t = norm(text)
    return {"category": find_category(t), "ward": find_ward(t),
            "landmark": find_landmark(t), "duration": find_duration(t)}


def parse_digits(text):
    t = norm(text)
    out = ""
    for tok in re.split(r"[\s,.\-]+", t):
        if tok.isdigit():
            out += tok
        elif tok in DIGIT_WORDS:
            out += str(DIGIT_WORDS[tok])
    return out if len(out) == 4 else None


def mask(text):
    t = (text or "").translate(TAMIL_DIGITS)
    t = re.sub(r"(?:\+?91[\s-]?)?[6-9]\d{4}[\s-]?\d{5}", "[PHONE]", t)
    t = re.sub(r"(?:my name is|என் பெயர்|எனது பெயர்|en peyar|peyar|பெயர்)\s+\S+", "[NAME]", t, flags=re.I)
    return t


# ---------- saving + grouping ----------
def similarity(a, b):
    return difflib.SequenceMatcher(None, norm(a), norm(b)).ratio()


def new_reference(con):
    for _ in range(500):
        r = str(random.randint(1000, 9999))
        if not con.execute("SELECT 1 FROM complaints WHERE reference=?", (r,)).fetchone():
            return r
    raise RuntimeError("reference numbers exhausted")


def find_issue(con, category, ward, landmark, text, t):
    if ward is None or category == "unclear":
        return None
    since = iso(t - timedelta(days=7))
    rows = con.execute("""SELECT c.raw_text, c.landmark, c.issue_id FROM complaints c
        JOIN issues i ON i.id=c.issue_id
        WHERE i.category=? AND i.ward=? AND i.status!='fixed' AND c.created_at>=?""",
                       (category, ward, since)).fetchall()
    for r in rows:
        if (landmark and r["landmark"] == landmark) or similarity(text, r["raw_text"]) > 0.6:
            return r["issue_id"]
    return None


def recount(con, iid):
    n = con.execute("SELECT COUNT(*) FROM complaints WHERE issue_id=?", (iid,)).fetchone()[0]
    if n == 0:
        con.execute("DELETE FROM issues WHERE id=?", (iid,))
        return
    st = con.execute("SELECT status FROM issues WHERE id=?", (iid,)).fetchone()["status"]
    if st in ("received", "grouped"):
        st = "grouped" if n > 1 else "received"
    con.execute("UPDATE issues SET count=?, status=? WHERE id=?", (n, st, iid))
    con.execute("""UPDATE complaints SET status=? WHERE issue_id=?
                   AND NOT (status='needs_review' AND ? IN ('received','grouped'))""", (st, iid, st))


def save_complaint(con, raw_text, category, ward, landmark, duration, confidence,
                   needs_review=False, created_at=None, simulated=0):
    t = created_at or now()
    flags = []
    if category not in CATEGORIES:
        category = "unclear"
        flags.append("category unclear")
    if ward is None and not landmark:
        flags.append("location unclear")
    if needs_review:
        flags.append("needs human review")
    masked = mask(raw_text)
    iid = find_issue(con, category, ward, landmark, masked, t)
    if iid is None:
        cur = con.execute("INSERT INTO issues(category, ward, count, status) VALUES(?,?,0,'received')",
                          (category, ward))
        iid = cur.lastrowid
    ref = new_reference(con)
    con.execute("""INSERT INTO complaints(reference, raw_text, category, ward, landmark, duration, confidence,
                   status, issue_id, created_at, flags, simulated) VALUES(?,?,?,?,?,?,?,?,?,?,?,?)""",
                (ref, masked, category, ward, landmark, duration, confidence,
                 "needs_review" if needs_review else "received", iid, iso(t), ";".join(flags), simulated))
    recount(con, iid)
    st = con.execute("SELECT status FROM complaints WHERE reference=?", (ref,)).fetchone()["status"]
    return {"reference": ref, "status": st, "flags": flags, "issue_id": iid}


# ---------- spikes ----------
def spikes(con, t=None):
    """(ward, category) -> info. Spike: >=5 in last 24h, or >=3x the previous 7-day daily average
    (with at least 2 complaints, so one stray report never lights up a ward)."""
    t = t or now()
    d1, d8 = iso(t - timedelta(hours=24)), iso(t - timedelta(days=8))
    out = {}
    for r in con.execute("""SELECT ward, category, SUM(created_at>=?) l24, SUM(created_at<? AND created_at>=?) prev
                            FROM complaints GROUP BY ward, category""", (d1, d1, d8)):
        l24, avg = r["l24"] or 0, (r["prev"] or 0) / 7
        out[(r["ward"], r["category"])] = {"last24": l24, "avg7": round(avg, 2),
                                           "spike": l24 >= 5 or (l24 >= 2 and l24 >= 3 * avg)}
    return out


# ---------- seed (SIMULATED DATA) ----------
SEED = [  # (hours ago, text, confidence)
    (1, "வார்டு 12 கோயில் அருகில் குடிநீர் குழாய் கசிவு மூன்று நாளா", 0.88),
    (3, "ward 12 kovil pakkathula thanni kuzhai leak aagudhu", 0.81),
    (5, "வார்டு 12 கோயில் பக்கம் தண்ணீர் குழாய் உடைஞ்சு தண்ணி வீணா போகுது", 0.79),
    (9, "water leak ward 12 temple near 4 days", 0.9),
    (14, "கோயில் அருகில் குடிநீர் குழாய் கசிவு வார்டு 12", 0.84),
    (20, "ward 12 thanni pipe leak kovil near", 0.77),
    (50, "வார்டு 12 சாக்கடை அடைப்பு பள்ளி அருகில்", 0.83),
    (72, "ward 12 drainage adaichiduchu school pakkam", 0.8),
    (20, "வார்டு 5 தெருவிளக்கு எரியல ரெண்டு வாரமா", 0.82),
    (52, "ward 5 street light illa bus stand near", 0.76),
    (90, "வார்டு 5 லைட் எரியவில்லை பேருந்து நிலையம் அருகில்", 0.85),
    (30, "ward 5 garbage edukala ஒரு வாரம்", 0.74),
    (2, "வார்டு 8 குப்பை எடுக்கல கடை அருகில்", 0.8),
    (20, "ward 8 garbage edukala shop near", 0.78),
    (120, "வார்டு 8 குப்பை நாற்றம் கடை பக்கம்", 0.72),
    (100, "வார்டு 8 சாலை பள்ளம் மருத்துவமனை அருகில்", 0.81),
    (150, "ward 8 road pothole hospital near", 0.86),
    (40, "வார்டு 15 கழிவுநீர் சாக்கடை நிரம்பி வழியுது என் பெயர் முருகன் 9876543210", 0.7),
    (110, "ward 15 drainage overflow aaguthu temple near", 0.79),
    (6, "குழாய்ல தண்ணி வரல மூணு நாளா", 0.66),
]


def seed(con):
    t0 = now()
    for hrs, text, conf in SEED:
        u = understand(text)
        save_complaint(con, text, u["category"], u["ward"], u["landmark"], u["duration"], conf,
                       created_at=t0 - timedelta(hours=hrs), simulated=1)

"""EduNest - Smart Institute Management Portal (Flask + SQLite).

Run:  pip install flask   ->   python app.py   ->   http://127.0.0.1:5000
Reset demo data:  python app.py --reset
"""
import sqlite3, json, os, re, sys, math, random, secrets, datetime as dt
from functools import wraps
from flask import Flask, g, request, session, jsonify, abort
from werkzeug.security import generate_password_hash, check_password_hash
from werkzeug.exceptions import HTTPException

HERE = os.path.dirname(os.path.abspath(__file__))


def _secret():
    if os.environ.get("PORTAL_SECRET"):
        return os.environ["PORTAL_SECRET"]
    p = os.path.join(HERE, ".secret_key")
    if not os.path.exists(p):
        with open(p, "w") as f:
            f.write(secrets.token_hex(32))
    with open(p) as f:
        return f.read().strip()


app = Flask(__name__)
app.secret_key = _secret()
app.config.update(SESSION_COOKIE_HTTPONLY=True, SESSION_COOKIE_SAMESITE="Lax", DB=os.path.join(HERE, "portal.db"))

SUBJECTS = ["Ability Enhancement Course", "Engineering Chemistry", "Engineering Mechanics", "Python Programming",
            "Linear Algebra and Differential Calculus", "Ideas and Innovations in Manufacturing", "Yoga - I"]
DAYS = ["Mon", "Tue", "Wed", "Thu", "Fri", "Sat"]
PRI = {"High": 0, "Medium": 1, "Low": 2}
STATUSES = ("Pending", "In Progress", "Completed")

# Weekly timetable transcribed from the institute timetable sheet. Subjects that are not part of
# SUBJECTS (University Core, Self-Learning) are intentionally excluded.
TIMETABLE = [
    ("Mon", "08:30", "10:30", "Yoga - I", "AB 508"),
    ("Mon", "10:45", "11:45", "Engineering Chemistry", "AB 107"),
    ("Mon", "11:45", "12:45", "Linear Algebra and Differential Calculus", "AB 107 (Tutorial)"),
    ("Tue", "08:30", "10:30", "Ideas and Innovations in Manufacturing", "Workshop (Lab)"),
    ("Tue", "10:45", "11:45", "Ability Enhancement Course", "AB 304"),
    ("Tue", "11:45", "12:45", "Engineering Mechanics", "AB 304"),
    ("Tue", "13:30", "15:30", "Python Programming", "AB 306 / AB 307 (Lab)"),
    ("Wed", "08:30", "09:30", "Engineering Mechanics", "AB 107"),
    ("Wed", "09:30", "10:30", "Linear Algebra and Differential Calculus", "AB 107"),
    ("Wed", "10:45", "12:45", "Engineering Mechanics", "AB 006 (Lab)"),
    ("Thu", "08:30", "09:30", "Linear Algebra and Differential Calculus", "AB 304"),
    ("Thu", "09:30", "10:30", "Engineering Mechanics", "AB 304"),
    ("Thu", "10:45", "12:45", "Engineering Chemistry", "AB 403 / AB 404 (Lab)"),
    ("Fri", "08:30", "10:30", "Python Programming", "AB 306 (Lab)"),
    ("Fri", "10:45", "11:45", "Engineering Chemistry", "AB 508"),
    ("Fri", "11:45", "12:45", "Linear Algebra and Differential Calculus", "AB 508"),
    ("Fri", "13:30", "15:30", "Python Programming", "AB 307 (Lab)"),
]
TT_VERSION = "sheet-2026-a"

SCHEMA = """
CREATE TABLE IF NOT EXISTS users(id INTEGER PRIMARY KEY, username TEXT UNIQUE, pw TEXT, role TEXT, name TEXT);
CREATE TABLE IF NOT EXISTS batches(id INTEGER PRIMARY KEY, name TEXT);
CREATE TABLE IF NOT EXISTS students(user_id INTEGER PRIMARY KEY, batch_id INTEGER);
CREATE TABLE IF NOT EXISTS parent_children(parent_id INTEGER, student_id INTEGER, PRIMARY KEY(parent_id,student_id));
CREATE TABLE IF NOT EXISTS teacher_batches(teacher_id INTEGER, batch_id INTEGER, PRIMARY KEY(teacher_id,batch_id));
CREATE TABLE IF NOT EXISTS attendance(student_id INTEGER, date TEXT, status TEXT, marked_by INTEGER, UNIQUE(student_id,date));
CREATE TABLE IF NOT EXISTS audit_logs(id INTEGER PRIMARY KEY, actor INTEGER, action TEXT, detail TEXT, ts TEXT);
CREATE TABLE IF NOT EXISTS exams(id INTEGER PRIMARY KEY, name TEXT, subject TEXT, batch_id INTEGER, max_marks REAL, date TEXT, published INTEGER DEFAULT 0);
CREATE TABLE IF NOT EXISTS marks(exam_id INTEGER, student_id INTEGER, marks REAL, remark TEXT, PRIMARY KEY(exam_id,student_id));
CREATE TABLE IF NOT EXISTS fees(student_id INTEGER PRIMARY KEY, total REAL, paid REAL, due_date TEXT);
CREATE TABLE IF NOT EXISTS assignments(id INTEGER PRIMARY KEY, batch_id INTEGER, teacher_id INTEGER, title TEXT, subject TEXT, deadline TEXT, est_hours REAL, priority TEXT);
CREATE TABLE IF NOT EXISTS assignment_progress(student_id INTEGER, assignment_id INTEGER, status TEXT DEFAULT 'Pending', priority TEXT, PRIMARY KEY(student_id,assignment_id));
CREATE TABLE IF NOT EXISTS personal_assignments(id INTEGER PRIMARY KEY, student_id INTEGER NOT NULL, title TEXT NOT NULL, subject TEXT, notes TEXT, deadline TEXT NOT NULL, est_hours REAL NOT NULL, priority TEXT NOT NULL DEFAULT 'Medium', status TEXT NOT NULL DEFAULT 'Pending', created TEXT);
CREATE TABLE IF NOT EXISTS study_schedules(student_id INTEGER, date TEXT, hours REAL, plan TEXT, edited INTEGER DEFAULT 0, PRIMARY KEY(student_id,date));
CREATE TABLE IF NOT EXISTS focus_sessions(id INTEGER PRIMARY KEY, student_id INTEGER, assignment_id INTEGER, minutes INTEGER, ts TEXT, personal_id INTEGER);
CREATE TABLE IF NOT EXISTS subject_attendance(student_id INTEGER, date TEXT, subject TEXT, status TEXT, marked_by INTEGER, UNIQUE(student_id,date,subject));
CREATE TABLE IF NOT EXISTS announcements(id INTEGER PRIMARY KEY, batch_id INTEGER, teacher_id INTEGER, title TEXT, body TEXT, ts TEXT);
CREATE TABLE IF NOT EXISTS timetable(id INTEGER PRIMARY KEY, batch_id INTEGER, day TEXT, start TEXT, end TEXT, subject TEXT, teacher_id INTEGER, room TEXT);
CREATE TABLE IF NOT EXISTS notifications(id INTEGER PRIMARY KEY, user_id INTEGER, message TEXT, ts TEXT);
CREATE TABLE IF NOT EXISTS meta(k TEXT PRIMARY KEY, v TEXT);
"""


# ---------------------------------------------------------------- helpers
def db():
    if "db" not in g:
        g.db = sqlite3.connect(app.config["DB"])
        g.db.row_factory = sqlite3.Row
    return g.db


@app.teardown_appcontext
def close(_):
    d = g.pop("db", None)
    if d:
        d.close()


def q(sql, a=()):
    return [dict(r) for r in db().execute(sql, a).fetchall()]


def now():
    return dt.datetime.now().isoformat(timespec="seconds")


def notify(uid, msg):
    db().execute("INSERT INTO notifications(user_id,message,ts) VALUES(?,?,?)", (uid, msg, now()))


def audit(action, detail):
    db().execute("INSERT INTO audit_logs(actor,action,detail,ts) VALUES(?,?,?,?)", (session["uid"], action, json.dumps(detail), now()))


def fail(msg, code=400):
    r = jsonify(error=msg)
    r.status_code = code
    abort(r)


MSG = {400: "Invalid or missing input.", 401: "Please sign in.", 403: "You do not have permission for this action.",
       404: "Not found.", 405: "Method not allowed."}


@app.errorhandler(HTTPException)
def http_err(e):
    if e.response is not None:
        return e.response
    return jsonify(error=MSG.get(e.code, e.name)), e.code


@app.after_request
def headers(r):
    r.headers["X-Content-Type-Options"] = "nosniff"
    r.headers["X-Frame-Options"] = "DENY"
    if request.path.startswith("/api/"):
        r.headers["Cache-Control"] = "no-store"
    return r


def jbody():
    d = request.get_json(silent=True)
    if not isinstance(d, dict):
        fail("Invalid request body.")
    return d


def vdate(s):
    try:
        return dt.date.fromisoformat(str(s)).isoformat()
    except ValueError:
        fail("Please enter a valid date.")


def vnum(x, lo, hi, name):
    try:
        v = float(x)
    except (TypeError, ValueError):
        fail(f"{name} must be a number.")
    if v != v or not lo <= v <= hi:
        fail(f"{name} must be between {lo:g} and {hi:g}.")
    return v


def vtext(s, name, mx, required=True):
    s = str(s or "").strip()
    if required and not s:
        fail(f"{name} is required.")
    if len(s) > mx:
        fail(f"{name} must be at most {mx} characters.")
    return s


def role(r):
    def deco(f):
        @wraps(f)
        def w(*a, **k):
            if "uid" not in session:
                abort(401)
            if session["role"] != r:
                abort(403)
            return f(*a, **k)
        return w
    return deco


def parents_of(sid):
    return [r["parent_id"] for r in q("SELECT parent_id FROM parent_children WHERE student_id=?", (sid,))]


def teacher_owns_batch(bid):
    return bool(q("SELECT 1 FROM teacher_batches WHERE teacher_id=? AND batch_id=?", (session["uid"], bid)))


def student_batch(sid):
    r = q("SELECT batch_id FROM students WHERE user_id=?", (sid,))
    return r[0]["batch_id"] if r else None


def qh_floor(x): return math.floor(x * 4 + 1e-9) / 4
def qh_ceil(x): return math.ceil(x * 4 - 1e-9) / 4


# ---------------------------------------------------------------- auth
@app.get("/api/meta")
def meta():
    return jsonify(subjects=SUBJECTS, days=DAYS)


@app.post("/api/login")
def login():
    d = request.get_json(silent=True) or {}
    u = q("SELECT * FROM users WHERE username=?", (str(d.get("username", "")),))
    if not u or u[0]["role"] != d.get("role") or not check_password_hash(u[0]["pw"], str(d.get("password", ""))):
        return jsonify(error="Invalid credentials"), 401
    session.clear()
    session.update(uid=u[0]["id"], role=u[0]["role"])
    return jsonify(role=u[0]["role"], name=u[0]["name"], dashboard=f"/{u[0]['role']}")


@app.post("/api/logout")
def logout():
    session.clear()
    return jsonify(ok=True)


@app.get("/api/me")
def me():
    if "uid" not in session:
        abort(401)
    return jsonify(q("SELECT id,name,role FROM users WHERE id=?", (session["uid"],))[0])


@app.get("/api/notifications")
def notes():
    if "uid" not in session:
        abort(401)
    return jsonify(q("SELECT * FROM notifications WHERE user_id=? ORDER BY id DESC LIMIT 200", (session["uid"],)))


# ---------------------------------------------------------------- shared read helpers
def attendance_of(sid):
    rows = q("SELECT subject,status FROM subject_attendance WHERE student_id=?", (sid,))
    ok = lambda r: r["status"] in ("Present", "Late")
    subs = []
    for sub in SUBJECTS:
        rr = [r for r in rows if r["subject"] == sub]
        p = sum(map(ok, rr))
        subs.append(dict(subject=sub, present=p, total=len(rr), percent=round(100 * p / len(rr), 1) if rr else None))
    n, p = len(rows), sum(map(ok, rows))
    return dict(percent=round(100 * p / n, 1) if n else None, present=p, absent=n - p, total=n,
                low=bool(n and p / n < .8), subjects=subs)


def results_of(sid):
    return q("""SELECT e.name,e.subject,e.date,e.max_marks,m.marks,m.remark,ROUND(100.0*m.marks/e.max_marks,1) pct
                FROM marks m JOIN exams e ON e.id=m.exam_id WHERE m.student_id=? AND e.published=1 ORDER BY e.date,e.id""", (sid,))


def summary_of(sid):
    def tot(x):
        return q("SELECT COALESCE(SUM(m.marks),0) o, COALESCE(SUM(e.max_marks),0) t, COUNT(*) n FROM marks m JOIN exams e ON e.id=m.exam_id WHERE m.student_id=? AND e.published=1", (x,))[0]
    me_ = tot(sid)
    if not me_["n"]:
        return dict(exams=0, obtained=0, total=0, percent=None, percentile=None)
    pct = 100 * me_["o"] / me_["t"]
    allp = []
    for st in q("SELECT user_id FROM students WHERE batch_id=?", (student_batch(sid),)):
        r = tot(st["user_id"])
        if r["n"]:
            allp.append(100 * r["o"] / r["t"])
    below = sum(x < pct - 1e-9 for x in allp)
    eq = sum(abs(x - pct) <= 1e-9 for x in allp)
    return dict(exams=me_["n"], obtained=round(me_["o"], 2), total=me_["t"], percent=round(pct, 1),
                percentile=round(100 * (below + .5 * eq) / len(allp), 1) if len(allp) > 1 else None)


def fees_of(sid):
    f = q("SELECT * FROM fees WHERE student_id=?", (sid,))
    if not f:
        return None
    f = f[0]
    f["balance"] = f["total"] - f["paid"]
    f["status"] = "Paid" if f["balance"] <= 0 else ("Partially Paid" if f["paid"] > 0 else "Pending")
    return f


def upcoming_exams(sid, today=None):
    today = (today or dt.date.today()).isoformat()
    return q("SELECT id,name,subject,date,max_marks FROM exams WHERE batch_id=? AND date>=? AND published=0 ORDER BY date,id",
             (student_batch(sid), today))


# ---------------------------------------------------------------- STUDENT: records
@app.get("/api/student/attendance")
@role("student")
def s_att(): return jsonify(attendance_of(session["uid"]))
@app.get("/api/student/results")
@role("student")
def s_res(): return jsonify(results_of(session["uid"]))
@app.get("/api/student/fees")
@role("student")
def s_fees(): return jsonify(fees_of(session["uid"]))
@app.get("/api/student/summary")
@role("student")
def s_sum(): return jsonify(summary_of(session["uid"]))
@app.get("/api/student/exams")
@role("student")
def s_exams(): return jsonify(upcoming_exams(session["uid"]))


@app.get("/api/student/timetable")
@role("student")
def s_tt():
    return jsonify(q("""SELECT t.day,t.start,t.end,t.subject,t.room,u.name teacher FROM timetable t
                        LEFT JOIN users u ON u.id=t.teacher_id WHERE t.batch_id=? ORDER BY t.start""", (student_batch(session["uid"]),)))


# ---------------------------------------------------------------- STUDENT: Smart Study (private)
def college_assignments(sid):
    return q("""SELECT a.id,a.title,a.subject,a.deadline,a.est_hours,u.name teacher,
                COALESCE(p.priority,a.priority) priority,COALESCE(p.status,'Pending') status
                FROM assignments a LEFT JOIN assignment_progress p ON p.assignment_id=a.id AND p.student_id=?
                LEFT JOIN users u ON u.id=a.teacher_id WHERE a.batch_id=? ORDER BY a.deadline,a.id""", (sid, student_batch(sid)))


def personal_list(sid):
    return q("SELECT id,title,subject,notes,deadline,est_hours,priority,status FROM personal_assignments WHERE student_id=? ORDER BY deadline,id", (sid,))


def factors(sid):
    """Adaptive estimate: actual focus hours / teacher estimate, per subject, from the student's own completed college work."""
    rows = q("""SELECT a.subject, SUM(a.est_hours) est, SUM(f.m)/60.0 act FROM assignments a
                JOIN assignment_progress p ON p.assignment_id=a.id AND p.student_id=? AND p.status='Completed'
                JOIN (SELECT assignment_id, SUM(minutes) m FROM focus_sessions WHERE student_id=? GROUP BY assignment_id) f ON f.assignment_id=a.id
                WHERE a.batch_id=? GROUP BY a.subject""", (sid, sid, student_batch(sid)))
    return {r["subject"]: round(min(2.0, max(0.5, r["act"] / r["est"])), 2) for r in rows if r["est"] > 0}


def work_items(sid):
    f, out = factors(sid), []
    for a in college_assignments(sid):
        out.append(dict(a, kind="college", key=f"c{a['id']}", factor=f.get(a["subject"], 1.0)))
    for a in personal_list(sid):
        out.append(dict(a, kind="personal", key=f"p{a['id']}", factor=1.0))
    return out


def remaining(a):
    return a["est_hours"] * a.get("factor", 1.0) * {"Pending": 1, "In Progress": .5, "Completed": 0}[a["status"]]


def risk(a, daily_hours, today):
    if a["status"] == "Completed":
        return "None"
    days = (dt.date.fromisoformat(a["deadline"]) - today).days
    if days < 0:
        return "Overdue"
    need = remaining(a) / max(days, 1)
    return "High" if need > daily_hours else ("Medium" if need > daily_hours / 2 else "Low")


def default_hours(sid):
    r = q("SELECT hours FROM study_schedules WHERE student_id=? ORDER BY date DESC LIMIT 1", (sid,))
    return r[0]["hours"] if r else 2


def with_risk(items, sid):
    h, today = default_hours(sid), dt.date.today()
    return [dict(a, risk=risk(a, h, today)) for a in items]


def open_items(sid, today):
    """Everything that needs study time, most urgent first. `need` = minimum hours today to stay on track."""
    items = []
    for a in work_items(sid):
        if a["status"] == "Completed":
            continue
        d = (dt.date.fromisoformat(a["deadline"]) - today).days
        rem = remaining(a)
        items.append(dict(kind=a["kind"], id=a["id"], title=a["title"], d=d, pri=PRI[a["priority"]], rem=rem,
                          need=rem if d < 0 else rem / max(d, 1), extra=True, factor=a["factor"], priority=a["priority"]))
    for e in upcoming_exams(sid, today):
        d = (dt.date.fromisoformat(e["date"]) - today).days
        if d <= 7:
            need = 1.0 if d <= 3 else 0.5
            items.append(dict(kind="exam", id=e["id"], title=f"Exam preparation: {e['name']} ({e['subject']})", d=d, pri=-1,
                              rem=need, need=need, extra=False, factor=1.0, priority=None))
    items.sort(key=lambda x: (x["d"] >= 0, max(x["d"], 0), x["pri"]))
    return items


def build_plan(sid, hours, today):
    """Transparent rule-based planner (no AI/ML):
    1. Each open item needs  remaining_hours / days_left  today to finish on time (overdue items need everything).
    2. Items are served most-urgent first (overdue, nearest deadline, higher priority); exam preparation gets
       0.5 h/day within 7 days of an exam and 1 h/day within 3 days.
    3. If hours are left after step 2, the extra time goes to the same items in the same order to get ahead.
    Allocations are in 15-minute steps and never exceed the hours the student selected."""
    items, left, got = open_items(sid, today), hours, {}
    for it in items:
        t = qh_floor(min(left, qh_ceil(it["need"]), it["rem"]))
        if t > 0:
            got[(it["kind"], it["id"])] = t
            left -= t
    for it in items:
        if not it["extra"]:
            continue
        k = (it["kind"], it["id"])
        t = qh_floor(min(left, it["rem"] - got.get(k, 0)))
        if t > 0:
            got[k] = got.get(k, 0) + t
            left -= t
    plan = []
    for it in items:
        k = (it["kind"], it["id"])
        if k not in got:
            continue
        if it["kind"] == "exam":
            why = f"Examination in {it['d']} day(s): {it['need']:g} h/day preparation"
        else:
            label = "College" if it["kind"] == "college" else "Personal"
            when = f"overdue by {-it['d']}d" if it["d"] < 0 else ("due today" if it["d"] == 0 else f"due in {it['d']}d")
            why = f"{label}: {when}, {it['priority']} priority, {it['rem']:.1f}h remaining"
            if it["factor"] != 1.0:
                why += f"; estimate x{it['factor']} from your own history"
        plan.append(dict(kind=it["kind"], assignment_id=it["id"], title=it["title"], hours=round(got[k], 2), why=why))
    return plan


def clean_plan(sid, plan, hours, today):
    valid = {(a["kind"], a["id"]): a["title"] for a in work_items(sid)}
    for e in upcoming_exams(sid, today):
        valid[("exam", e["id"])] = f"Exam preparation: {e['name']} ({e['subject']})"
    if not isinstance(plan, list) or len(plan) > 100:
        fail("Invalid plan.")
    out = []
    for p in plan:
        if not isinstance(p, dict):
            fail("Invalid plan item.")
        kind = p.get("kind", "college")
        try:
            aid, h = int(p.get("assignment_id")), float(p.get("hours"))
        except (TypeError, ValueError):
            fail("Invalid plan item.")
        if (kind, aid) not in valid:
            fail("The plan contains an item that is not in your list.")
        if h != h or not 0 <= h <= 16:
            fail("Hours for each item must be between 0 and 16.")
        if h > 0:
            out.append(dict(kind=kind, assignment_id=aid, title=valid[(kind, aid)], hours=round(h, 2), why=str(p.get("why", ""))[:200]))
    if sum(p["hours"] for p in out) > hours + 1e-9:
        fail("Plan exceeds available hours")
    return out


@app.get("/api/student/study/assignments")
@role("student")
def st_assign():
    sid = session["uid"]
    return jsonify(with_risk([a for a in work_items(sid) if a["kind"] == "college"], sid))


@app.patch("/api/student/study/assignments/<int:aid>")
@role("student")
def st_update(aid):
    d, sid = jbody(), session["uid"]
    if aid not in [a["id"] for a in college_assignments(sid)]:
        abort(404)
    if set(d) - {"status", "priority"}:
        fail("College assignments are set by your teachers; only status and priority can be changed.", 403)
    if d.get("status") not in (None,) + STATUSES or d.get("priority") not in (None, "Low", "Medium", "High"):
        abort(400)
    if not q("SELECT 1 FROM assignment_progress WHERE student_id=? AND assignment_id=?", (sid, aid)):
        db().execute("INSERT INTO assignment_progress(student_id,assignment_id) VALUES(?,?)", (sid, aid))
    if d.get("status"):
        db().execute("UPDATE assignment_progress SET status=? WHERE student_id=? AND assignment_id=?", (d["status"], sid, aid))
    if d.get("priority"):
        db().execute("UPDATE assignment_progress SET priority=? WHERE student_id=? AND assignment_id=?", (d["priority"], sid, aid))
    db().commit()
    return jsonify(ok=True)


@app.route("/api/student/study/assignments/<int:aid>", methods=["PUT", "DELETE"])
@role("student")
def st_college_locked(aid):
    fail("College assignments are set by your teachers and cannot be edited or deleted.", 403)


def pa_fields(d, partial):
    out = {}
    def want(k): return (not partial) or k in d
    if want("title"): out["title"] = vtext(d.get("title"), "Title", 120)
    if want("subject"): out["subject"] = vtext(d.get("subject") or "Personal", "Subject", 60)
    if want("notes"): out["notes"] = vtext(d.get("notes"), "Notes", 1000, False)
    if want("deadline"): out["deadline"] = vdate(d.get("deadline"))
    if want("est_hours"): out["est_hours"] = vnum(d.get("est_hours"), 0.25, 100, "Estimated hours")
    if want("priority"):
        if d.get("priority", "Medium") not in PRI: fail("Priority must be Low, Medium or High.")
        out["priority"] = d.get("priority", "Medium")
    if "status" in d:
        if d["status"] not in STATUSES: fail("Invalid status.")
        out["status"] = d["status"]
    return out


@app.get("/api/student/personal-assignments")
@role("student")
def pa_list():
    sid = session["uid"]
    return jsonify(with_risk([a for a in work_items(sid) if a["kind"] == "personal"], sid))


@app.post("/api/student/personal-assignments")
@role("student")
def pa_add():
    sid, f = session["uid"], pa_fields(jbody(), False)
    if q("SELECT COUNT(*) n FROM personal_assignments WHERE student_id=?", (sid,))[0]["n"] >= 500:
        fail("Personal assignment limit reached.")
    f.setdefault("status", "Pending")
    c = db().execute("INSERT INTO personal_assignments(student_id,title,subject,notes,deadline,est_hours,priority,status,created) VALUES(?,?,?,?,?,?,?,?,?)",
                     (sid, f["title"], f["subject"], f["notes"], f["deadline"], f["est_hours"], f["priority"], f["status"], now()))
    db().commit()
    return jsonify(id=c.lastrowid), 201


@app.patch("/api/student/personal-assignments/<int:pid>")
@role("student")
def pa_edit(pid):
    f = pa_fields(jbody(), True)
    if not f:
        fail("Nothing to update.")
    cur = db().execute("UPDATE personal_assignments SET " + ",".join(f"{k}=?" for k in f) + " WHERE id=? AND student_id=?",
                       list(f.values()) + [pid, session["uid"]])
    db().commit()
    if cur.rowcount == 0:
        abort(404)
    return jsonify(ok=True)


@app.delete("/api/student/personal-assignments/<int:pid>")
@role("student")
def pa_del(pid):
    cur = db().execute("DELETE FROM personal_assignments WHERE id=? AND student_id=?", (pid, session["uid"]))
    db().commit()
    if cur.rowcount == 0:
        abort(404)
    return jsonify(ok=True)


@app.post("/api/student/study/plan")
@role("student")
def st_plan():
    d, sid = jbody(), session["uid"]
    day = dt.date.fromisoformat(vdate(d.get("date")))
    hours = vnum(d.get("hours"), 0.5, 16, "Hours")
    if d.get("plan") is None:
        plan, edited = build_plan(sid, hours, day), 0
    else:
        plan, edited = clean_plan(sid, d["plan"], hours, day), 1
    db().execute("INSERT OR REPLACE INTO study_schedules(student_id,date,hours,plan,edited) VALUES(?,?,?,?,?)",
                 (sid, day.isoformat(), hours, json.dumps(plan), edited))
    db().commit()
    return jsonify(plan=plan, edited=bool(edited))


@app.get("/api/student/study/plan/<day>")
@role("student")
def st_getplan(day):
    sid = session["uid"]
    try:
        dd = dt.date.fromisoformat(day)
    except ValueError:
        abort(400)
    r = q("SELECT hours,plan,edited FROM study_schedules WHERE student_id=? AND date=?", (sid, day))
    if not r:
        return jsonify(error="none"), 404
    hours, plan, edited = r[0]["hours"], json.loads(r[0]["plan"]), bool(r[0]["edited"])
    missing = []
    if dd >= dt.date.today():
        if not edited:   # recalculate automatically so the plan always reflects current assignment progress
            plan = build_plan(sid, hours, dd)
            db().execute("UPDATE study_schedules SET plan=? WHERE student_id=? AND date=?", (json.dumps(plan), sid, day))
            db().commit()
        else:            # keep the student's edits, but drop work that is finished/removed and flag new work
            items = open_items(sid, dd)
            live = {(i["kind"], i["id"]) for i in items} | {("exam", e["id"]) for e in upcoming_exams(sid, dd)}
            plan = [p for p in plan if (p.get("kind", "college"), p["assignment_id"]) in live]
            have = {(p.get("kind", "college"), p["assignment_id"]) for p in plan}
            missing = [i["title"] for i in items if (i["kind"], i["id"]) not in have]
    return jsonify(hours=hours, plan=plan, edited=edited, missing=missing)


@app.get("/api/student/study/insights")
@role("student")
def st_insights():
    """What-if: simulate 14 days, h hours/day, earliest deadline first then priority."""
    try:
        h = float(request.args.get("hours", 2))
    except ValueError:
        abort(400)
    if not 0.5 <= h <= 16:
        abort(400)
    sid, today = session["uid"], dt.date.today()
    pend = sorted([a for a in work_items(sid) if a["status"] != "Completed"], key=lambda a: (a["deadline"], PRI[a["priority"]]))
    dl = {a["key"]: (dt.date.fromisoformat(a["deadline"]) - today).days for a in pend}
    rem = {a["key"]: remaining(a) for a in pend}
    last, load = {}, [0.0] * 14
    for i in range(14):
        avail = h
        for a in pend:
            if avail <= 1e-9:
                break
            if rem[a["key"]] > 1e-9 and i < max(dl[a["key"]], 1):
                t = min(avail, rem[a["key"]])
                rem[a["key"]] -= t; avail -= t; load[i] += t; last[a["key"]] = i
    risks = []
    for a in pend:
        d, left = dl[a["key"]], rem[a["key"]]
        r = "Overdue" if d < 0 else "High" if left > 1e-9 and d <= 14 else "Medium" if last.get(a["key"], -1) == max(d, 1) - 1 else "Low"
        risks.append(dict(id=a["id"], kind=a["kind"], title=a["title"], risk=r, unfinished=round(left if d <= 14 else 0, 1)))
    return jsonify(factors=[dict(subject=k, factor=v) for k, v in factors(sid).items()],
                   workload=[dict(date=(today + dt.timedelta(i)).isoformat(), hours=round(x, 1)) for i, x in enumerate(load)], risks=risks)


@app.post("/api/student/study/focus")
@role("student")
def st_focus():
    d, sid = jbody(), session["uid"]
    kind, aid = d.get("kind", "college"), d.get("assignment_id")
    cid = pid = None
    if aid is not None:
        if kind == "college":
            if aid not in [a["id"] for a in college_assignments(sid)]:
                abort(404)
            cid = aid
        elif kind == "personal":
            if not q("SELECT 1 FROM personal_assignments WHERE id=? AND student_id=?", (aid, sid)):
                abort(404)
            pid = aid
        else:
            abort(400)
    try:
        m = int(d.get("minutes", 0))
    except (TypeError, ValueError):
        abort(400)
    if not 1 <= m <= 240:
        abort(400)
    db().execute("INSERT INTO focus_sessions(student_id,assignment_id,personal_id,minutes,ts) VALUES(?,?,?,?,?)", (sid, cid, pid, m, now()))
    db().commit()
    return jsonify(ok=True)


@app.get("/api/student/study/focus")
@role("student")
def st_focus_hist():
    return jsonify(q("""SELECT f.id,f.minutes,f.ts,COALESCE(a.title,pa.title) title,
                        CASE WHEN f.assignment_id IS NOT NULL THEN 'College' WHEN f.personal_id IS NOT NULL THEN 'Personal' END kind
                        FROM focus_sessions f LEFT JOIN assignments a ON a.id=f.assignment_id
                        LEFT JOIN personal_assignments pa ON pa.id=f.personal_id AND pa.student_id=f.student_id
                        WHERE f.student_id=? ORDER BY f.id DESC LIMIT 50""", (session["uid"],)))


@app.get("/api/student/study/progress")
@role("student")
def st_prog():
    sid, today = session["uid"], dt.date.today()
    items = work_items(sid)
    done = sum(x["status"] == "Completed" for x in items)
    f = q("SELECT COALESCE(SUM(minutes),0) m, COUNT(*) n FROM focus_sessions WHERE student_id=?", (sid,))[0]
    start = (today - dt.timedelta(days=6)).isoformat()
    by_day = {r["d"]: r["m"] for r in q("SELECT substr(ts,1,10) d, SUM(minutes) m FROM focus_sessions WHERE student_id=? AND ts>=? GROUP BY d", (sid, start))}
    week = [dict(date=(today - dt.timedelta(days=6 - i)).isoformat(), minutes=0) for i in range(7)]
    for w in week:
        w["minutes"] = by_day.get(w["date"], 0)
    subs = {}
    for x in items:
        s = subs.setdefault(x["subject"], dict(subject=x["subject"], total=0, completed=0))
        s["total"] += 1
        s["completed"] += x["status"] == "Completed"
    for s in subs.values():
        s["percent"] = round(100 * s["completed"] / s["total"], 1)
    kind = lambda k: dict(total=sum(x["kind"] == k for x in items), completed=sum(x["kind"] == k and x["status"] == "Completed" for x in items))
    return jsonify(completed=done, pending=len(items) - done, percent=round(100 * done / len(items), 1) if items else 0,
                   focus_minutes=f["m"], focus_sessions=f["n"], today_minutes=week[-1]["minutes"], week_minutes=sum(w["minutes"] for w in week),
                   week=week, subjects=list(subs.values()), college=kind("college"), personal=kind("personal"))


# ---------------------------------------------------------------- STUDENT: portal assistant (rule-based help, NOT AI)
# Answers from the logged-in student's OWN records and from fixed how-to text. It uses keyword rules only,
# never calls an external service, and cannot see anyone else's data. Parents and teachers get 403.
ALIAS = {"python": "Python Programming", "programming": "Python Programming", "chemistry": "Engineering Chemistry",
         "ec": "Engineering Chemistry", "mechanics": "Engineering Mechanics", "em": "Engineering Mechanics",
         "ladc": "Linear Algebra and Differential Calculus", "maths": "Linear Algebra and Differential Calculus",
         "math": "Linear Algebra and Differential Calculus", "calculus": "Linear Algebra and Differential Calculus",
         "algebra": "Linear Algebra and Differential Calculus", "iim": "Ideas and Innovations in Manufacturing",
         "manufacturing": "Ideas and Innovations in Manufacturing", "innovations": "Ideas and Innovations in Manufacturing",
         "aec": "Ability Enhancement Course", "ability": "Ability Enhancement Course", "yoga": "Yoga - I"}
SUGGEST = ["What is my attendance?", "How much fee is pending?", "What is due this week?", "What are my classes today?",
           "What are my results?", "What should I study today?", "How does the study planner work?"]
DAYNAMES = {"monday": "Mon", "tuesday": "Tue", "wednesday": "Wed", "thursday": "Thu", "friday": "Fri", "saturday": "Sat",
            "mon": "Mon", "tue": "Tue", "tues": "Tue", "wed": "Wed", "thu": "Thu", "thur": "Thu", "thurs": "Thu", "fri": "Fri", "sat": "Sat"}


def _has(t, *words):
    return any(re.search(r"\b" + re.escape(w), t) for w in words)


def _subject(t):
    for tok in re.findall(r"[a-z]+", t):
        if tok in ALIAS:
            return ALIAS[tok]


def _due(d, today):
    n = (dt.date.fromisoformat(d) - today).days
    return f"overdue by {-n} day(s)" if n < 0 else "due today" if n == 0 else "due tomorrow" if n == 1 else f"due in {n} days"


def _att_advice(s):
    p, n = s["present"], s["total"]
    if p / n >= .8:
        return f"You can miss {math.floor(p / 0.8 - n + 1e-9)} more class(es) and stay at 80%."
    return f"Attend the next {math.ceil((0.8 * n - p) / 0.2 - 1e-9)} classes in a row to reach 80%."


def assistant_reply(sid, raw):
    t = re.sub(r"\s+", " ", re.sub(r"[^a-z0-9' ]+", " ", raw.lower())).strip()
    today, sub = dt.date.today(), _subject(t)
    out = lambda *lines: "\n".join(lines)
    if re.search(r"\bstudent\d+\b|\b(other|another|others|everyone|classmates?|friends?|topper|batchmates?)\b", t) and \
            _has(t, "mark", "result", "score", "attend", "fee", "percent", "grade", "plan", "study", "assignment"):
        return "Your records are private, and so are everyone else's. I can only share information from your own account.", SUGGEST[:4]
    if re.fullmatch(r"(hi+|hello|hey|namaste|good (morning|afternoon|evening))( there)?", t):
        return "Hello. I can answer questions about your attendance, fees, results, timetable, assignments, exams and how to use this portal.", SUGGEST
    if _has(t, "thank"):
        return "You are welcome. Ask me anything else about your portal.", SUGGEST[:3]
    if _has(t, "password", "forgot", "username", "locked out"):
        return "For security I cannot see or change passwords. Please contact the institute office to reset your password.", []
    # ---- how to use the portal
    if _has(t, "personal", "my own", "private", "college") and _has(t, "assignment", "task", "homework") or \
            _has(t, "add", "create", "edit", "delete", "remove") and _has(t, "assignment", "task"):
        return out("Assignments in Smart Study:",
                   "- Open Smart Study, then Assignments, then My assignments.",
                   "- Fill in the title, subject, deadline, estimated hours and priority, then choose Add assignment.",
                   "- Use Edit or Delete beside any of your own assignments. Only you can see them.",
                   "- College assignments (given by teachers) cannot be edited or deleted. You can only change your priority and progress."), SUGGEST[2:5]
    if _has(t, "what should i study", "study today", "today's plan", "todays plan", "my plan for today", "plan for today"):
        hrs = default_hours(sid)
        plan = build_plan(sid, hrs, today)
        if not plan:
            return "Nothing needs study time today. All your work is complete or not yet urgent.", SUGGEST[:3]
        return out(f"Suggested plan for today, based on your usual {hrs:g} study hours:",
                   *[f"- {p['title']}: {p['hours']:g} h" for p in plan],
                   "Open Smart Study, then Daily Planner, to change the hours and save your own version."), SUGGEST[:3]
    if _has(t, "planner", "study plan", "plan"):
        return out("The Daily Planner (Smart Study, then Daily Planner):",
                   "- Choose a date and the hours you can study, then select Generate plan.",
                   "- Each task needs (remaining hours / days left) today. Urgent work comes first: overdue, nearest deadline, higher priority.",
                   "- Exam preparation is added within 7 days of an examination.",
                   "- The plan never exceeds your hours and updates when you complete work. You can edit the hours and save.",
                   "This is a rule-based calculation, not AI."), SUGGEST[5:7]
    if _has(t, "focus", "pomodoro", "timer"):
        return out("Focus Timer (Smart Study, then Focus Timer):",
                   "- Set study and break minutes and, if you like, pick the assignment you are working on.",
                   "- Select Start. When a study session finishes it is saved to your session history automatically."), SUGGEST[5:7]
    if _has(t, "simulator", "what if", "workload", "forecast"):
        return "The workload forecast is in Smart Study, then Daily Planner. Move the slider to see how many hours per day your pending work needs over the next 14 days and which tasks may be late.", SUGGEST[5:7]
    if _has(t, "notification", "bell", "alert"):
        return "Use the Notifications button at the top right. It shows a count of new items: assignments, results, announcements and timetable changes.", SUGGEST[:3]
    if _has(t, "logout", "log out", "sign out"):
        return "Select Sign out at the bottom of the left menu (or the end of the menu bar on a phone).", []
    # ---- your own records
    if _has(t, "exam", "test", "mid") and _has(t, "when", "next", "upcoming", "schedule", "date", "coming", "soon", "scheduled"):
        ex = upcoming_exams(sid)
        if not ex:
            return "No upcoming examinations are scheduled right now.", SUGGEST[:3]
        return out("Upcoming examinations:", *[f"- {dt.date.fromisoformat(e['date']).strftime('%d %b %Y')}: {e['name']} ({e['subject']}), {_due(e['date'], today).replace('due ', '')}" for e in ex[:6]]), SUGGEST[5:7]
    if _has(t, "attend", "absent", "present", "shortage", "80", "bunk", "miss"):
        a = attendance_of(sid)
        if not a["total"]:
            return "No attendance has been recorded for you yet.", SUGGEST[:3]
        if sub:
            x = next(z for z in a["subjects"] if z["subject"] == sub)
            if not x["total"]:
                return f"No {sub} classes have been recorded yet.", SUGGEST[:3]
            return f"{sub}: {x['present']} of {x['total']} classes attended ({x['percent']}%). {_att_advice(x)}", SUGGEST[:3]
        low = [z for z in a["subjects"] if z["total"] and z["percent"] < 80]
        lines = [f"Your overall attendance is {a['percent']}% ({a['present']} of {a['total']} classes)."]
        lines += ["Subjects below the 80% requirement:"] + [f"- {z['subject']}: {z['percent']}%. {_att_advice(z)}" for z in low] if low else ["All your subjects are at or above 80%."]
        return out(*lines), SUGGEST[1:4]
    if _has(t, "fee", "payment", "pay", "balance", "tuition", "receipt", "paid", "instal"):
        f = fees_of(sid)
        if not f:
            return "No fee record was found for you. Please contact the Accounts section.", []
        lines = [f"Total fees: \u20b9{f['total']:,.0f}", f"Amount paid: \u20b9{f['paid']:,.0f}", f"Balance: \u20b9{f['balance']:,.0f} ({f['status']})"]
        if f["balance"] > 0 and f["due_date"]:
            lines.append(f"Next payment is due on {dt.date.fromisoformat(f['due_date']).strftime('%d %b %Y')} ({_due(f['due_date'], today).replace('due ', '')}).")
        if _has(t, "receipt"):
            lines.append("Fee receipts are issued by the Accounts section. This portal does not take online payments.")
        return out(*lines), SUGGEST[:1] + SUGGEST[2:4]
    if _has(t, "result", "mark", "score", "percent", "grade", "performance", "rank", "remark", "feedback", "how did i do", "best subject", "weak", "strong"):
        r = results_of(sid)
        if not r:
            return "No results have been published for you yet.", SUGGEST[:3]
        if sub:
            rr = [x for x in r if x["subject"] == sub]
            if not rr:
                return f"No published results for {sub} yet.", SUGGEST[:3]
            last = rr[-1]
            return out(f"{sub}: average {round(sum(x['pct'] for x in rr) / len(rr), 1)}% across {len(rr)} exam(s).",
                       f"Latest: {last['name']}, {last['marks']:g}/{last['max_marks']:g} ({last['pct']}%).",
                       f"Teacher remark: {last['remark'] or 'none'}"), SUGGEST[:3]
        sm, by = summary_of(sid), {}
        for x in r:
            by.setdefault(x["subject"], []).append(x["pct"])
        avg = {k: round(sum(v) / len(v), 1) for k, v in by.items()}
        best, worst, last = max(avg, key=avg.get), min(avg, key=avg.get), r[-1]
        lines = [f"Overall: {sm['percent']}% across {sm['exams']} published exam(s)."]
        if sm["percentile"] is not None:
            lines.append(f"Percentile in your batch: {sm['percentile']}. (I cannot show other students' marks or ranks.)")
        lines += [f"Strongest subject: {best} ({avg[best]}%)", f"Needs the most attention: {worst} ({avg[worst]}%)",
                  f"Latest: {last['name']} ({last['subject']}), {last['marks']:g}/{last['max_marks']:g}. Remark: {last['remark'] or 'none'}"]
        return out(*lines), SUGGEST[3:6]
    if _has(t, "assignment", "homework", "deadline", "due", "pending", "overdue", "submit", "task"):
        items = [a for a in work_items(sid) if a["status"] != "Completed"]
        if sub:
            items = [a for a in items if a["subject"] == sub]
        items = with_risk(sorted(items, key=lambda a: (a["deadline"], PRI[a["priority"]])), sid)
        if _has(t, "overdue"):
            items = [a for a in items if a["risk"] == "Overdue"]
        elif _has(t, "week"):
            items = [a for a in items if (dt.date.fromisoformat(a["deadline"]) - today).days <= 7]
        if not items:
            return "Nothing matches that. You have no pending assignments for this request.", SUGGEST[:3]
        return out(f"{len(items)} assignment(s):", *[f"- {a['title']} ({'College' if a['kind'] == 'college' else 'Personal'}, {a['subject']}): {_due(a['deadline'], today)}, {a['priority']} priority, {a['status']}, risk {a['risk']}" for a in items[:6]]), SUGGEST[5:7]
    if _has(t, "timetable", "class", "lecture", "room", "schedule", "today", "tomorrow", "next") or any(k in DAYNAMES for k in t.split()):
        rows = q("SELECT day,start,end,subject,room FROM timetable WHERE batch_id=? ORDER BY start", (student_batch(sid),))
        line = lambda r: f"- {r['start']} - {r['end']}  {r['subject']}" + (f" ({r['room']})" if r["room"] else "")
        def day_lines(dn):
            x = [r for r in rows if r["day"] == dn]
            return out(f"Classes on {dn}:", *map(line, x)) if x else f"No classes are scheduled on {dn}."
        if sub:
            x = [r for r in rows if r["subject"] == sub]
            return (out(f"{sub} classes:", *[f"- {r['day']} {r['start']} - {r['end']}" + (f" ({r['room']})" if r["room"] else "") for r in sorted(x, key=lambda r: (DAYS.index(r["day"]), r["start"]))]) if x else f"{sub} is not in your timetable."), SUGGEST[3:5]
        for k in t.split():
            if k in DAYNAMES:
                return day_lines(DAYNAMES[k]), SUGGEST[3:5]
        if _has(t, "tomorrow"):
            d = today + dt.timedelta(days=1)
            return (day_lines(DAYS[d.weekday()]) if d.weekday() < 6 else "There are no classes on Sunday."), SUGGEST[3:5]
        if _has(t, "next"):
            nowt = dt.datetime.now().strftime("%H:%M")
            for o in range(7):
                d = today + dt.timedelta(days=o)
                if d.weekday() > 5:
                    continue
                c = [r for r in rows if r["day"] == DAYS[d.weekday()] and (o > 0 or r["start"] > nowt)]
                if c:
                    r = min(c, key=lambda r: r["start"])
                    return f"Your next class is {r['subject']} on {r['day']} at {r['start']}" + (f" ({r['room']})." if r["room"] else "."), SUGGEST[3:5]
            return "No upcoming classes were found in your timetable.", SUGGEST[3:5]
        return (day_lines(DAYS[today.weekday()]) if today.weekday() < 6 else "There are no classes on Sunday."), SUGGEST[3:5]
    if _has(t, "notice", "announcement", "news", "circular", "holiday"):
        a = q("SELECT title,body,ts FROM announcements WHERE batch_id=? ORDER BY id DESC LIMIT 3", (student_batch(sid),))
        return (out("Latest announcements:", *[f"- {x['title']} ({x['ts'][:10]}): {x['body'][:120]}" for x in a]) if a else "There are no announcements yet."), SUGGEST[:3]
    if _has(t, "contact", "office", "helpdesk", "help desk", "complain", "support"):
        return "For anything this portal cannot do, please contact the institute office or your class in-charge.", []
    return out("I am a simple portal helper, not an AI, so I cannot answer every question. I can help with your attendance, fees, results, timetable, assignments, exams, notices and how to use this portal.", "Try one of these:"), SUGGEST


@app.post("/api/student/assistant")
@role("student")
def st_assistant():
    reply, sug = assistant_reply(session["uid"], vtext(jbody().get("message"), "Message", 300))
    return jsonify(reply=reply, suggestions=sug)


# ---------------------------------------------------------------- PARENT (read-only, linked children only)
def child_ok(sid):
    if not q("SELECT 1 FROM parent_children WHERE parent_id=? AND student_id=?", (session["uid"], sid)):
        abort(403)


@app.get("/api/parent/children")
@role("parent")
def p_children():
    return jsonify(q("SELECT u.id,u.name FROM parent_children pc JOIN users u ON u.id=pc.student_id WHERE pc.parent_id=? ORDER BY u.name", (session["uid"],)))


@app.get("/api/parent/children/<int:sid>/<what>")
@role("parent")
def p_child(sid, what):
    child_ok(sid)
    fn = {"attendance": attendance_of, "results": results_of, "fees": fees_of, "summary": summary_of, "exams": upcoming_exams}.get(what)
    if not fn:
        abort(404)  # no study/focus endpoints exist for parents
    return jsonify(fn(sid))


# ---------------------------------------------------------------- TEACHER
@app.get("/api/teacher/students")
@role("teacher")
def t_students():
    return jsonify(q("""SELECT u.id,u.name,s.batch_id FROM students s JOIN users u ON u.id=s.user_id
                        WHERE s.batch_id IN (SELECT batch_id FROM teacher_batches WHERE teacher_id=?) ORDER BY u.name""", (session["uid"],)))


@app.get("/api/teacher/attendance")
@role("teacher")
def t_att_get():
    day, sub = vdate(request.args.get("date")), request.args.get("subject")
    if sub not in SUBJECTS:
        fail("Please choose a valid subject.")
    return jsonify(q("""SELECT sa.student_id,sa.status FROM subject_attendance sa JOIN students s ON s.user_id=sa.student_id
                        WHERE sa.date=? AND sa.subject=? AND s.batch_id IN (SELECT batch_id FROM teacher_batches WHERE teacher_id=?)""",
                     (day, sub, session["uid"])))


@app.post("/api/teacher/attendance")
@role("teacher")
def t_att():
    d = jbody()
    sid, status, sub = d.get("student_id"), d.get("status"), d.get("subject")
    if status not in ("Present", "Absent", "Late") or sub not in SUBJECTS:
        abort(400)
    day = vdate(d.get("date"))
    b = student_batch(sid)
    if b is None or not teacher_owns_batch(b):
        abort(403)
    old = q("SELECT status FROM subject_attendance WHERE student_id=? AND date=? AND subject=?", (sid, day, sub))
    db().execute("INSERT INTO subject_attendance VALUES(?,?,?,?,?) ON CONFLICT(student_id,date,subject) DO UPDATE SET status=excluded.status,marked_by=excluded.marked_by",
                 (sid, day, sub, status, session["uid"]))
    audit("attendance", dict(student=sid, date=day, subject=sub, old=old[0]["status"] if old else None, new=status))
    if status == "Absent" and (not old or old[0]["status"] != "Absent"):
        for p in parents_of(sid):
            notify(p, f"Your child was marked absent in {sub} on {day}.")
    db().commit()
    return jsonify(ok=True)


@app.get("/api/teacher/exams")
@role("teacher")
def t_exams():
    return jsonify(q("""SELECT e.id,e.name,e.subject,e.date,e.max_marks,e.published,e.batch_id,
                        (SELECT COUNT(*) FROM marks m WHERE m.exam_id=e.id) marked,
                        (SELECT COUNT(*) FROM students s WHERE s.batch_id=e.batch_id) students
                        FROM exams e WHERE e.batch_id IN (SELECT batch_id FROM teacher_batches WHERE teacher_id=?)
                        ORDER BY e.date DESC,e.id DESC""", (session["uid"],)))


@app.post("/api/teacher/exams")
@role("teacher")
def t_exam():
    d = jbody()
    if not teacher_owns_batch(d.get("batch_id")):
        abort(403)
    name, sub = vtext(d.get("name"), "Exam name", 80), vtext(d.get("subject"), "Subject", 60)
    mx, day = vnum(d.get("max_marks"), 1, 1000, "Maximum marks"), vdate(d.get("date"))
    c = db().execute("INSERT INTO exams(name,subject,batch_id,max_marks,date) VALUES(?,?,?,?,?)", (name, sub, d["batch_id"], mx, day))
    if day >= dt.date.today().isoformat():
        for s in q("SELECT user_id FROM students WHERE batch_id=?", (d["batch_id"],)):
            for u in [s["user_id"]] + parents_of(s["user_id"]):
                notify(u, f"Examination scheduled: {name} ({sub}) on {day}.")
    audit("exam_create", dict(exam=c.lastrowid, name=name))
    db().commit()
    return jsonify(id=c.lastrowid)


def own_exam(eid):
    e = q("SELECT * FROM exams WHERE id=?", (eid,))
    if not e or not teacher_owns_batch(e[0]["batch_id"]):
        abort(403)
    return e[0]


@app.get("/api/teacher/exams/<int:eid>/marks")
@role("teacher")
def t_marks_get(eid):
    e = own_exam(eid)
    return jsonify(exam=e, rows=q("""SELECT u.id student_id,u.name,m.marks,m.remark FROM students s JOIN users u ON u.id=s.user_id
                                      LEFT JOIN marks m ON m.exam_id=? AND m.student_id=s.user_id WHERE s.batch_id=? ORDER BY u.name""", (eid, e["batch_id"])))


@app.post("/api/teacher/exams/<int:eid>/marks")
@role("teacher")
def t_marks(eid):
    e, d = own_exam(eid), jbody()
    if student_batch(d.get("student_id")) != e["batch_id"]:
        abort(403)
    m = vnum(d.get("marks"), 0, e["max_marks"], "Marks")
    remark = vtext(d.get("remark"), "Remark", 300, False)
    db().execute("INSERT OR REPLACE INTO marks VALUES(?,?,?,?)", (eid, d["student_id"], m, remark))
    audit("marks", dict(exam=eid, student=d["student_id"], marks=m))
    if remark:
        for p in parents_of(d["student_id"]):
            notify(p, "New teacher remark added.")
    db().commit()
    return jsonify(ok=True)


@app.post("/api/teacher/exams/<int:eid>/publish")
@role("teacher")
def t_pub(eid):
    e = own_exam(eid)
    if e["published"]:
        return jsonify(ok=True)
    db().execute("UPDATE exams SET published=1 WHERE id=?", (eid,))
    for s in q("SELECT student_id FROM marks WHERE exam_id=?", (eid,)):
        for u in [s["student_id"]] + parents_of(s["student_id"]):
            notify(u, f"Results published: {e['name']} ({e['subject']}).")
    audit("publish", dict(exam=eid))
    db().commit()
    return jsonify(ok=True)


@app.get("/api/teacher/assignments")
@role("teacher")
def t_assign_list():
    return jsonify(q("""SELECT id,batch_id,title,subject,deadline,est_hours,priority FROM assignments
                        WHERE batch_id IN (SELECT batch_id FROM teacher_batches WHERE teacher_id=?) ORDER BY deadline DESC,id DESC""", (session["uid"],)))


@app.post("/api/teacher/assignments")
@role("teacher")
def t_assign():
    d = jbody()
    if not teacher_owns_batch(d.get("batch_id")):
        abort(403)
    if d.get("priority") not in PRI:
        fail("Priority must be Low, Medium or High.")
    title, sub = vtext(d.get("title"), "Title", 120), vtext(d.get("subject"), "Subject", 60)
    dl, est = vdate(d.get("deadline")), vnum(d.get("est_hours"), 0.25, 100, "Estimated hours")
    c = db().execute("INSERT INTO assignments(batch_id,teacher_id,title,subject,deadline,est_hours,priority) VALUES(?,?,?,?,?,?,?)",
                     (d["batch_id"], session["uid"], title, sub, dl, est, d["priority"]))
    for s in q("SELECT user_id FROM students WHERE batch_id=?", (d["batch_id"],)):
        notify(s["user_id"], f"New assignment: {title}")
    db().commit()
    return jsonify(id=c.lastrowid)


@app.post("/api/teacher/announcements")
@role("teacher")
def t_ann():
    d = jbody()
    b = d.get("batch_id")
    if not teacher_owns_batch(b):
        abort(403)
    title, body = vtext(d.get("title"), "Title", 120), vtext(d.get("body"), "Message", 2000, False)
    db().execute("INSERT INTO announcements(batch_id,teacher_id,title,body,ts) VALUES(?,?,?,?,?)", (b, session["uid"], title, body, now()))
    for s in q("SELECT user_id FROM students WHERE batch_id=?", (b,)):
        for u in [s["user_id"]] + parents_of(s["user_id"]):
            notify(u, "Announcement: " + title)
    db().commit()
    return jsonify(ok=True)


@app.get("/api/announcements")
def ann_list():
    if "uid" not in session:
        abort(401)
    r, u = session["role"], session["uid"]
    if r == "student":
        bs = [student_batch(u)]
    elif r == "parent":
        bs = [student_batch(c["student_id"]) for c in q("SELECT student_id FROM parent_children WHERE parent_id=?", (u,))]
    else:
        bs = [x["batch_id"] for x in q("SELECT batch_id FROM teacher_batches WHERE teacher_id=?", (u,))]
    bs = sorted({b for b in bs if b is not None})
    if not bs:
        return jsonify([])
    return jsonify(q("SELECT title,body,ts,batch_id FROM announcements WHERE batch_id IN (%s) ORDER BY id DESC" % ",".join("?" * len(bs)), bs))


@app.get("/api/teacher/timetable")
@role("teacher")
def t_tt_list():
    return jsonify(q("""SELECT t.id,t.batch_id,t.day,t.start,t.end,t.subject,t.room,u.name teacher FROM timetable t LEFT JOIN users u ON u.id=t.teacher_id
                        WHERE t.batch_id IN (SELECT batch_id FROM teacher_batches WHERE teacher_id=?) ORDER BY t.start""", (session["uid"],)))


@app.post("/api/teacher/timetable")
@role("teacher")
def t_tt():
    d = jbody()
    if not teacher_owns_batch(d.get("batch_id")):
        abort(403)
    tm = lambda k: str(d.get(k, ""))
    if d.get("day") not in DAYS or not re.fullmatch(r"\d\d:\d\d", tm("start")) or not re.fullmatch(r"\d\d:\d\d", tm("end")) or tm("start") >= tm("end"):
        fail("Please enter a valid day and time range.")
    if d.get("subject") not in SUBJECTS:
        fail("Subject must be one of the institute's subjects.")
    for x in q("SELECT start,end FROM timetable WHERE batch_id=? AND day=?", (d["batch_id"], d["day"])):
        if tm("start") < x["end"] and tm("end") > x["start"]:
            fail("This time overlaps with an existing class.")
    db().execute("INSERT INTO timetable(batch_id,day,start,end,subject,teacher_id,room) VALUES(?,?,?,?,?,?,?)",
                 (d["batch_id"], d["day"], tm("start"), tm("end"), d["subject"], session["uid"], vtext(d.get("room"), "Room", 60, False)))
    for s in q("SELECT user_id FROM students WHERE batch_id=?", (d["batch_id"],)):
        notify(s["user_id"], f"Timetable updated: {d['subject']} on {d['day']} at {tm('start')}")
    db().commit()
    return jsonify(ok=True)


@app.delete("/api/teacher/timetable/<int:tid>")
@role("teacher")
def t_tt_del(tid):
    r = q("SELECT batch_id FROM timetable WHERE id=?", (tid,))
    if not r or not teacher_owns_batch(r[0]["batch_id"]):
        abort(403)
    db().execute("DELETE FROM timetable WHERE id=?", (tid,))
    db().commit()
    return jsonify(ok=True)


# ---------------------------------------------------------------- frontend
@app.get("/")
def index():
    with open(os.path.join(HERE, "index.html"), encoding="utf-8") as f:
        return f.read()


# ---------------------------------------------------------------- setup + demo data
def addcol(c, table, col, decl):
    if col not in [r[1] for r in c.execute(f"PRAGMA table_info({table})")]:
        c.execute(f"ALTER TABLE {table} ADD COLUMN {col} {decl}")


def uid_of(c, username):
    r = c.execute("SELECT id FROM users WHERE username=?", (username,)).fetchone()
    return r[0] if r else None


def init_db(seed=True, demo=True):
    c = sqlite3.connect(app.config["DB"])
    c.executescript(SCHEMA)
    addcol(c, "study_schedules", "edited", "INTEGER DEFAULT 0")
    addcol(c, "focus_sessions", "personal_id", "INTEGER")
    addcol(c, "timetable", "room", "TEXT")
    if seed:
        H = generate_password_hash
        if not c.execute("SELECT 1 FROM users").fetchone():
            c.executemany("INSERT INTO users VALUES(?,?,?,?,?)", [
                (1, "student1", H("demo123"), "student", "Asha Patil"), (2, "student2", H("demo123"), "student", "Ravi Kumar"),
                (3, "parent1", H("demo123"), "parent", "Mr. Patil"), (4, "teacher1", H("demo123"), "teacher", "Ms. Joshi")])
            c.execute("INSERT INTO batches VALUES(1,'All Students')")
            c.executemany("INSERT INTO students VALUES(?,1)", [(1,), (2,)])
            c.execute("INSERT INTO parent_children VALUES(3,1)")
            c.execute("INSERT INTO teacher_batches VALUES(4,1)")
            c.executemany("INSERT INTO fees VALUES(?,?,?,?)", [(1, 60000, 30000, (dt.date.today() + dt.timedelta(days=21)).isoformat()), (2, 55000, 55000, None)])
        # one-time clean-up of the older two-batch demo layout
        if c.execute("SELECT 1 FROM users WHERE username='teacher2'").fetchone():
            c.executescript("""UPDATE students SET batch_id=1; UPDATE assignments SET batch_id=1; UPDATE exams SET batch_id=1; UPDATE announcements SET batch_id=1;
                DELETE FROM teacher_batches WHERE teacher_id=(SELECT id FROM users WHERE username='teacher2') OR batch_id!=1;
                DELETE FROM users WHERE username='teacher2'; DELETE FROM batches WHERE id!=1; UPDATE batches SET name='All Students' WHERE id=1;""")
        c.execute("UPDATE users SET name=REPLACE(name,' (DEMO)','')")
        c.execute("DELETE FROM timetable WHERE subject NOT IN (%s)" % ",".join("?" * len(SUBJECTS)), SUBJECTS)
        t1 = uid_of(c, "teacher1")
        v = c.execute("SELECT v FROM meta WHERE k='timetable'").fetchone()
        if t1 and (not v or v[0] != TT_VERSION):
            c.execute("DELETE FROM timetable")
            c.executemany("INSERT INTO timetable(batch_id,day,start,end,subject,teacher_id,room) VALUES(1,?,?,?,?,?,?)", [(d, s, e, sub, t1, room) for d, s, e, sub, room in TIMETABLE])
            c.execute("INSERT OR REPLACE INTO meta VALUES('timetable',?)", (TT_VERSION,))
        if demo and t1:
            seed_demo(c, t1)
    c.commit()
    c.close()


NAMES = [("Aarav", "Kulkarni"), ("Diya", "Kulkarni"), ("Rohan", "Deshmukh"), ("Ishita", "Sharma"), ("Kabir", "Singh"), ("Meera", "Nair"),
         ("Aditya", "Joshi"), ("Saanvi", "Reddy"), ("Arjun", "Mehta"), ("Neha", "Gupta"), ("Karan", "Bhosale"), ("Pooja", "Iyer"),
         ("Rahul", "Verma"), ("Tanvi", "Jadhav")]
ABILITY = [82, 70, 88, 74, 66, 58, 79, 52, 91, 63, 72, 48, 85, 68, 56, 77]       # per student, in id order
BIAS = {"Ability Enhancement Course": 4, "Engineering Chemistry": -4, "Engineering Mechanics": -6, "Python Programming": 3,
        "Linear Algebra and Differential Calculus": -5, "Ideas and Innovations in Manufacturing": 2, "Yoga - I": 10}


def remark_for(p):
    return ("Excellent performance. Keep it up." if p >= 85 else "Good work. Aim for even more accuracy." if p >= 70 else
            "Satisfactory. Regular practice will help." if p >= 55 else "Needs improvement. Please revise the fundamentals." if p >= 40 else
            "Below expectations. Extra support recommended.")


def seed_demo(c, t1):
    """Sample data (clearly demo): 16 students, marks for every subject, attendance, fees, notices, assignments."""
    rng, today = random.Random(7), dt.date.today()
    day = lambda n: (today + dt.timedelta(days=n)).isoformat()
    at = lambda n, h=9: (dt.datetime.combine(today + dt.timedelta(days=n), dt.time(h, 0))).isoformat(timespec="seconds")
    pw = generate_password_hash("demo123")
    if not uid_of(c, "student3"):
        for i, (fn, ln) in enumerate(NAMES):
            c.execute("INSERT INTO users(username,pw,role,name) VALUES(?,?,?,?)", (f"student{i + 3}", pw, "student", f"{fn} {ln}"))
            sid = uid_of(c, f"student{i + 3}")
            c.execute("INSERT INTO students VALUES(?,1)", (sid,))
            paid = [60000, 45000, 30000, 15000, 60000, 30000, 0, 45000, 60000, 15000, 30000, 60000, 45000, 30000][i]
            c.execute("INSERT OR IGNORE INTO fees VALUES(?,?,?,?)", (sid, 60000, paid, day(21 + i) if paid < 60000 else None))
        c.execute("INSERT INTO users(username,pw,role,name) VALUES('parent2',?,'parent','Mr. Kulkarni')", (pw,))
        pid = uid_of(c, "parent2")
        for u in ("student3", "student4"):
            c.execute("INSERT INTO parent_children VALUES(?,?)", (pid, uid_of(c, u)))
    sids = [r[0] for r in c.execute("SELECT user_id FROM students ORDER BY user_id")]
    par = {s: [r[0] for r in c.execute("SELECT parent_id FROM parent_children WHERE student_id=?", (s,))] for s in sids}
    note = lambda u, m, ts: c.execute("INSERT INTO notifications(user_id,message,ts) VALUES(?,?,?)", (u, m, ts))

    if not c.execute("SELECT 1 FROM exams").fetchone():
        for si, sub in enumerate(SUBJECTS):
            for name, mx, ago in (("Unit Test 1", 25, 52 - si), ("Mid-Semester Examination", 50, 24 - si)):
                eid = c.execute("INSERT INTO exams(name,subject,batch_id,max_marks,date,published) VALUES(?,?,1,?,?,1)", (name, sub, mx, day(-ago))).lastrowid
                for k, sid in enumerate(sids):
                    pct = max(18, min(99, ABILITY[k % len(ABILITY)] + BIAS[sub] + rng.gauss(0, 7)))
                    c.execute("INSERT INTO marks VALUES(?,?,?,?)", (eid, sid, round(pct / 100 * mx * 2) / 2, remark_for(pct)))
                    if name.startswith("Mid"):
                        for u in [sid] + par[sid]:
                            note(u, f"Results published: {name} ({sub}).", at(-ago + 2, 17))
        for sub, name, n, mx in (("Engineering Mechanics", "Unit Test 2", 4, 25), ("Engineering Chemistry", "Unit Test 2", 8, 25), ("Python Programming", "Unit Test 2", 11, 25)):
            c.execute("INSERT INTO exams(name,subject,batch_id,max_marks,date,published) VALUES(?,?,1,?,?,0)", (name, sub, mx, day(n)))
            for sid in sids:
                for u in [sid] + par[sid]:
                    note(u, f"Examination scheduled: {name} ({sub}) on {day(n)}.", at(-3))

    if not c.execute("SELECT 1 FROM subject_attendance").fetchone():
        slots = sorted({(d, s) for d, _, _, s, _ in TIMETABLE})
        props = [0.93, 0.88, 0.97, 0.82, 0.74, 0.91, 0.86, 0.68, 0.95, 0.79, 0.89, 0.72, 0.92, 0.84, 0.77, 0.9]
        for k, sid in enumerate(sids):
            for back in range(56, 0, -1):
                d0 = today - dt.timedelta(days=back)
                if d0.weekday() > 5:
                    continue
                for dn, sub in slots:
                    if dn != DAYS[d0.weekday()]:
                        continue
                    r = rng.random()
                    st = "Absent" if r > props[k % len(props)] else ("Late" if r < .04 else "Present")
                    c.execute("INSERT OR IGNORE INTO subject_attendance VALUES(?,?,?,?,?)", (sid, d0.isoformat(), sub, st, t1))
                    if st == "Absent" and back <= 10:
                        for p in par[sid]:
                            note(p, f"Your child was marked absent in {sub} on {d0.isoformat()}.", f"{d0.isoformat()}T12:00:00")

    if not c.execute("SELECT 1 FROM announcements").fetchone():
        for title, body, ago in (
                ("Mid-Semester Examination results published", "Results for all subjects are now available under Results. Please review your remarks.", 17),
                ("Attendance reminder", "A minimum of 80% attendance is compulsory in every subject. Students below the limit should meet their class in-charge.", 6),
                ("Unit Test 2 schedule", "Unit Test 2 for Engineering Mechanics, Engineering Chemistry and Python Programming will be held as per the examination schedule shown in the portal.", 3)):
            c.execute("INSERT INTO announcements(batch_id,teacher_id,title,body,ts) VALUES(1,?,?,?,?)", (t1, title, body, at(-ago)))
            for sid in sids:
                for u in [sid] + par[sid]:
                    note(u, "Announcement: " + title, at(-ago))

    if not c.execute("SELECT 1 FROM assignments").fetchone():
        for title, sub, n, est, pri in (("Lists and dictionaries worksheet", "Python Programming", 3, 2, "High"),
                                        ("Free body diagram problems", "Engineering Mechanics", 6, 3, "Medium"),
                                        ("Water treatment numericals", "Engineering Chemistry", 9, 2.5, "Medium"),
                                        ("Matrices problem set", "Linear Algebra and Differential Calculus", 2, 4, "High")):
            c.execute("INSERT INTO assignments(batch_id,teacher_id,title,subject,deadline,est_hours,priority) VALUES(1,?,?,?,?,?,?)", (t1, title, sub, day(n), est, pri))
            for sid in sids:
                note(sid, f"New assignment: {title}", at(-1))


if __name__ == "__main__":
    if "--reset" in sys.argv and os.path.exists(app.config["DB"]):
        os.remove(app.config["DB"])
    init_db()
    app.run(debug=False)

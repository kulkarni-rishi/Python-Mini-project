import os, tempfile, datetime as dt, pytest
import app as A

@pytest.fixture
def env():
    f = tempfile.NamedTemporaryFile(suffix=".db", delete=False); f.close()
    A.app.config.update(DB=f.name, TESTING=True); A.init_db(demo=False)
    yield
    os.unlink(f.name)
def client(u, r):
    c = A.app.test_client(); assert c.post("/api/login", json=dict(username=u, password="demo123", role=r)).status_code == 200; return c
tomorrow = (dt.date.today() + dt.timedelta(days=3)).isoformat()

def test_login_wrong_role(env):
    assert A.app.test_client().post("/api/login", json=dict(username="student1", password="demo123", role="teacher")).status_code == 401

def test_full_flow(env):
    t, s, p, s2 = client("teacher1", "teacher"), client("student1", "student"), client("parent1", "parent"), client("student2", "student")
    today = dt.date.today().isoformat()
    # attendance + parent notification + audit + no duplicates
    py = lambda a: [x for x in a["subjects"] if x["subject"] == "Python Programming"][0]
    b0 = py(s.get("/api/student/attendance").json)
    S = "Python Programming"
    assert t.post("/api/teacher/attendance", json=dict(student_id=1, date=today, subject=S, status="Absent")).status_code == 200
    t.post("/api/teacher/attendance", json=dict(student_id=1, date=today, subject=S, status="Late"))   # same day+subject: updates, no duplicate
    b1 = py(s.get("/api/student/attendance").json); assert b1["total"] == b0["total"] + 1 and b1["present"] == b0["present"] + 1
    assert t.post("/api/teacher/attendance", json=dict(student_id=1, date=today, subject="Maths", status="Absent")).status_code == 400
    assert any("absent" in n["message"] for n in p.get("/api/notifications").json)
    # teacher cannot touch other batch's student
    assert t.post("/api/teacher/attendance", json=dict(student_id=999, date=today, subject="Yoga - I", status="Absent")).status_code == 403
    # exam: unpublished hidden, published visible to student and parent
    eid = t.post("/api/teacher/exams", json=dict(name="Unit 1", subject="Physics", batch_id=1, max_marks=50, date=today)).json["id"]
    t.post(f"/api/teacher/exams/{eid}/marks", json=dict(student_id=1, marks=42, remark="Good"))
    assert s.get("/api/student/results").json == [] and p.get("/api/parent/children/1/results").json == []
    t.post(f"/api/teacher/exams/{eid}/publish")
    assert s.get("/api/student/results").json[0]["pct"] == 84.0 and len(p.get("/api/parent/children/1/results").json) == 1
    # fees consistent
    assert s.get("/api/student/fees").json["balance"] == 30000 == p.get("/api/parent/children/1/fees").json["balance"]
    # assignment -> student manager -> planner
    t.post("/api/teacher/assignments", json=dict(batch_id=1, title="Kinematics", subject="Physics", deadline=tomorrow, est_hours=3, priority="High"))
    assert t.post("/api/teacher/assignments", json=dict(batch_id=2, title="x", subject="y", deadline=tomorrow, est_hours=1, priority="Low")).status_code == 403
    aid = s.get("/api/student/study/assignments").json[0]["id"]
    assert s2.get("/api/student/study/assignments").json[0]["status"] == "Pending"
    assert s.patch(f"/api/student/study/assignments/{aid}", json=dict(status="In Progress")).status_code == 200
    assert s2.get("/api/student/study/assignments").json[0]["status"] == "Pending"   # student progress stays private
    plan = s.post("/api/student/study/plan", json=dict(date=today, hours=1, plan=None)).json["plan"]
    assert sum(x["hours"] for x in plan) <= 1
    assert s.post("/api/student/study/plan", json=dict(date=today, hours=1, plan=[dict(assignment_id=aid, title="x", hours=5)])).status_code == 400
    s.post("/api/student/study/focus", json=dict(assignment_id=aid, minutes=25))
    assert s.get("/api/student/study/progress").json["focus_sessions"] == 1
    # persistence across logout/login
    s.post("/api/logout"); s = client("student1", "student")
    assert s.get(f"/api/student/study/plan/{today}").status_code == 200

def test_privacy(env):
    t, p, s = client("teacher1", "teacher"), client("parent1", "parent"), client("student1", "student")
    for path in ["/api/student/study/assignments", "/api/student/study/progress", "/api/student/study/plan/2026-01-01"]:
        assert p.get(path).status_code == 403 and t.get(path).status_code == 403
    assert p.post("/api/student/study/focus", json=dict(minutes=25)).status_code == 403
    assert p.get("/api/parent/children/1/study").status_code == 404 and p.get("/api/parent/children/1/focus").status_code == 404
    assert p.get("/api/parent/children/2/attendance").status_code == 403       # unlinked child
    assert s.get("/api/parent/children").status_code == 403 and s.get("/api/teacher/students").status_code == 403
    assert A.app.test_client().get("/api/student/fees").status_code == 401

def test_insights_private_and_adaptive(env):
    s, p, t = client("student1","student"), client("parent1","parent"), client("teacher1","teacher")
    assert p.get("/api/student/study/insights").status_code == 403 and t.get("/api/student/study/insights").status_code == 403
    aid = t.post("/api/teacher/assignments", json=dict(batch_id=1,title="K",subject="Physics",deadline=tomorrow,est_hours=2,priority="High")).json["id"]
    s.post("/api/student/study/focus", json=dict(assignment_id=aid, minutes=180))      # took 3h vs 2h estimate
    s.patch(f"/api/student/study/assignments/{aid}", json=dict(status="Completed"))
    assert s.get("/api/student/study/insights?hours=2").json["factors"] == [dict(subject="Physics", factor=1.5)]
    t.post("/api/teacher/assignments", json=dict(batch_id=1,title="K2",subject="Physics",deadline=tomorrow,est_hours=2,priority="High"))
    plan = s.post("/api/student/study/plan", json=dict(date=__import__("datetime").date.today().isoformat(), hours=8)).json["plan"]
    assert plan[0]["hours"] == 3.0 and "x1.5" in plan[0]["why"]

def test_notices_and_timetable(env):
    t1, s1, s2, p = client("teacher1","teacher"), client("student1","student"), client("student2","student"), client("parent1","parent")
    assert t1.post("/api/teacher/announcements", json=dict(batch_id=2,title="x",body="y")).status_code == 403
    assert t1.post("/api/teacher/announcements", json=dict(batch_id=1,title="Holiday",body="Closed Monday")).status_code == 200
    assert [a["title"] for a in s1.get("/api/announcements").json] == ["Holiday"] == [a["title"] for a in p.get("/api/announcements").json]
    assert len(s2.get("/api/announcements").json) == 1
    assert any("Holiday" in n["message"] for n in p.get("/api/notifications").json)
    assert t1.post("/api/teacher/timetable", json=dict(batch_id=1,day="Sat",start="10:00",end="11:00",subject="Engineering Mechanics")).status_code == 200
    assert t1.post("/api/teacher/timetable", json=dict(batch_id=1,day="Sat",start="10:00",end="11:00",subject="Maths")).status_code == 400   # not an institute subject
    assert t1.post("/api/teacher/timetable", json=dict(batch_id=1,day="Sat",start="10:30",end="11:30",subject="Yoga - I")).status_code == 400   # overlaps
    assert t1.post("/api/teacher/timetable", json=dict(batch_id=1,day="Sun",start="10:00",end="11:00",subject="x")).status_code == 400
    assert any(r["day"] == "Sat" for r in s1.get("/api/student/timetable").json) and any(r["day"] == "Sat" for r in s2.get("/api/student/timetable").json)
    assert p.get("/api/student/timetable").status_code == 403

def test_whatif_responds_to_hours(env):
    s, t = client("student1","student"), client("teacher1","teacher")
    t.post("/api/teacher/assignments", json=dict(batch_id=1,title="Big",subject="Python",deadline=tomorrow,est_hours=6,priority="High"))
    lo = s.get("/api/student/study/insights?hours=2").json; hi = s.get("/api/student/study/insights?hours=8").json
    assert [w["hours"] for w in lo["workload"][:3]] == [2, 2, 2] and hi["workload"][0]["hours"] == 6
    assert hi["risks"][0]["risk"] != "High" and s.get("/api/student/study/insights?hours=1").json["risks"][0]["risk"] == "High"
    assert client("teacher1","teacher").post("/api/login", json=dict(username="teacher2",password="demo123",role="teacher")).status_code == 401

def test_summary_percentile_and_subjects(env):
    t, s1, s2, p = client("teacher1","teacher"), client("student1","student"), client("student2","student"), client("parent1","parent")
    eid = t.post("/api/teacher/exams", json=dict(name="T", subject="Python Programming", batch_id=1, max_marks=100, date=tomorrow)).json["id"]
    t.post(f"/api/teacher/exams/{eid}/marks", json=dict(student_id=1, marks=80)); t.post(f"/api/teacher/exams/{eid}/marks", json=dict(student_id=2, marks=40))
    assert s1.get("/api/student/summary").json["percentile"] is None          # unpublished
    t.post(f"/api/teacher/exams/{eid}/publish")
    a, b = s1.get("/api/student/summary").json, s2.get("/api/student/summary").json
    assert (a["percent"], a["percentile"], a["exams"]) == (80.0, 75.0, 1) and b["percentile"] == 25.0
    assert p.get("/api/parent/children/1/summary").json["percent"] == 80.0 and p.get("/api/parent/children/2/summary").status_code == 403
    assert len(s1.get("/api/student/attendance").json["subjects"]) == 7


# ------------------------------------------------------------------ new in v3
def d(n): return (dt.date.today() + dt.timedelta(days=n)).isoformat()

def test_timetable_matches_sheet(env):
    s = client("student1", "student"); t = s.get("/api/student/timetable").json
    subs = {r["subject"] for r in t}
    assert subs == set(A.SUBJECTS) and len(t) == len(A.TIMETABLE)
    assert not any("University" in r["subject"] or "Self" in r["subject"] for r in t)
    assert [r["day"] for r in t if r["day"] == "Sat"] == []          # Saturday is empty on the sheet

def test_personal_assignments_crud_and_privacy(env):
    s, s2, p, t = client("student1","student"), client("student2","student"), client("parent1","parent"), client("teacher1","teacher")
    r = s.post("/api/student/personal-assignments", json=dict(title="Revise optics", subject="Personal", deadline=d(4), est_hours=2, priority="High"))
    assert r.status_code == 201; pid = r.json["id"]
    assert [x["title"] for x in s.get("/api/student/personal-assignments").json] == ["Revise optics"]
    assert s2.get("/api/student/personal-assignments").json == []                       # private to the owner
    assert s2.patch(f"/api/student/personal-assignments/{pid}", json=dict(title="hacked")).status_code == 404
    assert s2.delete(f"/api/student/personal-assignments/{pid}").status_code == 404
    assert s.patch(f"/api/student/personal-assignments/{pid}", json=dict(title="Revise optics ch.2", status="In Progress")).status_code == 200
    x = s.get("/api/student/personal-assignments").json[0]
    assert x["title"] == "Revise optics ch.2" and x["status"] == "In Progress" and x["kind"] == "personal"
    assert s.post("/api/student/personal-assignments", json=dict(title="", deadline=d(1), est_hours=1)).status_code == 400
    assert s.post("/api/student/personal-assignments", json=dict(title="x", deadline="nope", est_hours=1)).status_code == 400
    assert s.post("/api/student/personal-assignments", json=dict(title="x", deadline=d(1), est_hours=-3)).status_code == 400
    for path in ("/api/student/personal-assignments",):                                  # parents/teachers locked out
        assert p.get(path).status_code == 403 and t.get(path).status_code == 403
        assert p.post(path, json={}).status_code == 403 and t.post(path, json={}).status_code == 403
    # personal work appears in the planner and focus timer, and is deletable
    plan = s.post("/api/student/study/plan", json=dict(date=d(0), hours=4)).json["plan"]
    assert any(i["kind"] == "personal" for i in plan)
    assert s.post("/api/student/study/focus", json=dict(kind="personal", assignment_id=pid, minutes=25)).status_code == 200
    assert s2.post("/api/student/study/focus", json=dict(kind="personal", assignment_id=pid, minutes=25)).status_code == 404
    assert s.get("/api/student/study/focus").json[0]["kind"] == "Personal"
    assert s.delete(f"/api/student/personal-assignments/{pid}").status_code == 200
    assert s.get("/api/student/personal-assignments").json == []

def test_college_assignments_locked_for_students(env):
    t, s = client("teacher1","teacher"), client("student1","student")
    aid = t.post("/api/teacher/assignments", json=dict(batch_id=1,title="Kinematics",subject="Physics",deadline=d(3),est_hours=2,priority="High")).json["id"]
    assert s.delete(f"/api/student/study/assignments/{aid}").status_code == 403
    assert s.put(f"/api/student/study/assignments/{aid}", json=dict(title="x")).status_code == 403
    assert s.patch(f"/api/student/study/assignments/{aid}", json=dict(title="renamed")).status_code == 403
    assert s.patch(f"/api/student/study/assignments/{aid}", json=dict(status="In Progress", priority="Low")).status_code == 200
    assert [a["title"] for a in s.get("/api/student/study/assignments").json] == ["Kinematics"]

def test_planner_spreads_work_and_includes_exams(env):
    t, s = client("teacher1","teacher"), client("student1","student")
    t.post("/api/teacher/assignments", json=dict(batch_id=1,title="Big report",subject="Python Programming",deadline=d(10),est_hours=10,priority="Low"))
    qid = t.post("/api/teacher/assignments", json=dict(batch_id=1,title="Quiz prep",subject="Engineering Chemistry",deadline=d(2),est_hours=2,priority="High")).json["id"]
    t.post("/api/teacher/exams", json=dict(name="Unit Test 2", subject="Engineering Mechanics", batch_id=1, max_marks=25, date=d(2)))
    assert [e["name"] for e in s.get("/api/student/exams").json] == ["Unit Test 2"]       # exam schedule visible before results
    plan = s.post("/api/student/study/plan", json=dict(date=d(0), hours=3)).json["plan"]
    assert sum(i["hours"] for i in plan) <= 3 and plan[0]["kind"] in ("exam", "college")
    assert any(i["kind"] == "exam" for i in plan)                                         # exam preparation is scheduled
    big = [i for i in plan if i["title"] == "Big report"]
    assert not big or big[0]["hours"] <= 1.5                                              # far deadline no longer swallows the day
    assert all(i["hours"] % 0.25 == 0 for i in plan)

def test_plan_recalculates_when_progress_changes(env):
    t, s = client("teacher1","teacher"), client("student1","student")
    a1 = t.post("/api/teacher/assignments", json=dict(batch_id=1,title="A",subject="Python Programming",deadline=d(2),est_hours=2,priority="High")).json["id"]
    t.post("/api/teacher/assignments", json=dict(batch_id=1,title="B",subject="Engineering Mechanics",deadline=d(4),est_hours=2,priority="Medium"))
    s.post("/api/student/study/plan", json=dict(date=d(0), hours=6))
    assert {i["title"] for i in s.get("/api/student/study/plan/" + d(0)).json["plan"]} == {"A", "B"}
    s.patch(f"/api/student/study/assignments/{a1}", json=dict(status="Completed"))
    assert {i["title"] for i in s.get("/api/student/study/plan/" + d(0)).json["plan"]} == {"B"}   # finished work drops out
    # edited plans keep the student's hours but still drop finished work and flag new work
    p = s.get("/api/student/study/plan/" + d(0)).json["plan"]
    s.post("/api/student/study/plan", json=dict(date=d(0), hours=6, plan=p))
    t.post("/api/teacher/assignments", json=dict(batch_id=1,title="C",subject="Python Programming",deadline=d(3),est_hours=1,priority="Low"))
    r = s.get("/api/student/study/plan/" + d(0)).json
    assert r["edited"] and r["missing"] == ["C"]
    # plan items are validated: unknown ids, negative or non-numeric hours
    bad = lambda items: s.post("/api/student/study/plan", json=dict(date=d(0), hours=6, plan=items)).status_code
    assert bad([dict(assignment_id=99999, hours=1)]) == 400 and bad([dict(assignment_id=a1, hours=-1)]) == 400 and bad([dict(assignment_id=a1, hours="x")]) == 400

def test_progress_and_focus_history(env):
    s = client("student1","student"); t = client("teacher1","teacher")
    aid = t.post("/api/teacher/assignments", json=dict(batch_id=1,title="A",subject="Python Programming",deadline=d(2),est_hours=2,priority="High")).json["id"]
    s.post("/api/student/study/focus", json=dict(assignment_id=aid, minutes=30))
    pr = s.get("/api/student/study/progress").json
    assert pr["today_minutes"] == 30 and pr["week_minutes"] == 30 and len(pr["week"]) == 7
    assert pr["subjects"][0]["subject"] == "Python Programming" and pr["college"]["total"] == 1
    assert s.get("/api/student/study/focus").json[0]["title"] == "A"
    assert client("parent1","parent").get("/api/student/study/focus").status_code == 403

def test_demo_seed_has_15_plus_students_with_marks():
    f = tempfile.NamedTemporaryFile(suffix=".db", delete=False); f.close()
    A.app.config.update(DB=f.name, TESTING=True); A.init_db(); A.init_db()      # twice: seeding must be idempotent
    try:
        t = client("teacher1", "teacher")
        assert len(t.get("/api/teacher/students").json) >= 15
        for u in ("student1", "student5", "student16"):
            s = client(u, "student"); r = s.get("/api/student/results").json
            assert {x["subject"] for x in r} == set(A.SUBJECTS) and len(r) == 14
            assert s.get("/api/student/summary").json["percentile"] is not None and s.get("/api/student/attendance").json["total"] > 30
            assert len(s.get("/api/student/exams").json) == 3 and s.get("/api/student/fees").json["total"] > 0
        p2 = client("parent2", "parent"); kids = p2.get("/api/parent/children").json
        assert len(kids) == 2 and len(p2.get("/api/parent/children/%d/results" % kids[0]["id"]).json) == 14
        assert p2.get("/api/parent/children/1/results").status_code == 403
    finally:
        os.unlink(f.name)


# ------------------------------------------------------------------ portal assistant (student only, rule-based)
def test_assistant_is_student_only_and_validated(env):
    s, p, t = client("student1", "student"), client("parent1", "parent"), client("teacher1", "teacher")
    ask = lambda c, m: c.post("/api/student/assistant", json=dict(message=m))
    assert ask(p, "fees").status_code == 403 and ask(t, "fees").status_code == 403
    assert A.app.test_client().post("/api/student/assistant", json=dict(message="hi")).status_code == 401
    assert ask(s, "").status_code == 400 and ask(s, "x" * 301).status_code == 400
    assert s.post("/api/student/assistant", json={}).status_code == 400

def test_assistant_answers_from_own_data_only(env):
    s, s2, t = client("student1", "student"), client("student2", "student"), client("teacher1", "teacher")
    ask = lambda c, m: c.post("/api/student/assistant", json=dict(message=m)).json["reply"]
    assert "30,000" in ask(s, "How much fee is pending?") and "60,000" in ask(s, "total fees")
    assert "30,000" not in ask(s2, "How much fee is pending?") and "55,000" in ask(s2, "fees")      # each student sees only their own
    assert "private" in ask(s, "what are student2's marks?").lower() and "private" in ask(s, "show my classmates attendance").lower()
    assert "Tue" in ask(s, "when is python class?") and "Fri" in ask(s, "when is python class?")
    assert "No attendance" in ask(s, "attendance in python")
    for k, st in enumerate(["Present", "Present", "Absent"]):
        t.post("/api/teacher/attendance", json=dict(student_id=1, date=d(-k - 1), subject="Python Programming", status=st))
    assert "Python Programming: 2 of 3" in ask(s, "attendance in python") and "Attend the next" in ask(s, "attendance in python")
    assert "below the 80%" in ask(s, "what is my attendance?")
    assert "No results" in ask(s, "what are my results?")                                            # unpublished stays hidden
    eid = t.post("/api/teacher/exams", json=dict(name="Unit 1", subject="Physics", batch_id=1, max_marks=50, date=d(0))).json["id"]
    t.post(f"/api/teacher/exams/{eid}/marks", json=dict(student_id=1, marks=42, remark="Good"))
    assert "No results" in ask(s, "show my marks")
    t.post(f"/api/teacher/exams/{eid}/publish")
    assert "84.0%" in ask(s, "what are my results?")
    t.post("/api/teacher/assignments", json=dict(batch_id=1, title="Kinematics", subject="Physics", deadline=d(3), est_hours=2, priority="High"))
    assert "Kinematics" in ask(s, "what is due this week?") and "Kinematics" in ask(s, "what should I study today?")
    assert "My assignments" in ask(s, "how do I add a personal assignment")
    assert "not an AI" in ask(s, "what is the capital of France?")                                  # honest fallback
    assert "reset your password" in ask(s, "I forgot my password")
    r = s.post("/api/student/assistant", json=dict(message="hello")).json
    assert r["suggestions"]

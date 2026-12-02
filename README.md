# Python-Mini-project
# EduNest - Smart Institute Management Portal (v3)

## Run
    pip install flask
    python app.py            # http://127.0.0.1:5000
    python app.py --reset    # delete portal.db and rebuild all demo data

Put these files in your existing project folder to keep your data: `portal.db` is upgraded in place
(new tables/columns are added, nothing is deleted except the old timetable, which is replaced by the
timetable from your sheet, and the demo students/marks are added once).

## Demo accounts (password for all: demo123)
| Role    | Usernames |
|---------|-----------|
| Student | student1 ... student16 (16 students, each with marks in all 7 subjects) |
| Parent  | parent1 (child: student1), parent2 (two children: student3 and student4) |
| Teacher | teacher1 |

## Tests
    pip install pytest
    pytest -q

## Notes
* Timetable follows the institute sheet. "UC (Online)" and "Self-Learning" are not in the 7 institute subjects, so they are excluded; Saturday is empty on the sheet.
* Set `PORTAL_SECRET` in production; otherwise a random key is generated once in `.secret_key`.
* All records are sample data (demonstration environment).
* **Portal Assistant (students only):** an "Ask Assistant" button at the bottom right. It is rule-based help, not AI, needs no API key and
  calls no outside service. It answers from the signed-in student's own records (attendance, fees, results, timetable, assignments,
  exams, notices) plus how-to guidance for the portal. Parents and teachers do not get it, and the server returns 403 to them.
  It refuses questions about other students. Anything outside the portal gets an honest "I cannot answer that" with suggestions.

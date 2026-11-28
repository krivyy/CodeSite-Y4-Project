from flask import Flask, render_template, request, redirect, session
from DBcm import UseDatabase
from werkzeug.security import generate_password_hash, check_password_hash
import re
import json
from run import run_tests
import os
from flask_wtf.csrf import CSRFProtect
import secrets

app = Flask(__name__)
app.secret_key = os.environ["SECRET_KEY"]
app.config["MAX_CONTENT_LENGTH"] = 64 * 1024
csrf = CSRFProtect(app)


db_config = {
    "host": os.environ["MYSQLHOST"],
    "user": os.environ["MYSQLUSER"],
    "password": os.environ["MYSQLPASSWORD"],
    "database": os.environ["MYSQLDATABASE"],
    "port": int(os.environ.get("MYSQLPORT", 3306)),
    "connection_timeout": 10,
}


def rows_as_dicts(cursor):
    columns = [column[0] for column in cursor.description]
    return [dict(zip(columns, row)) for row in cursor.fetchall()]


# Home Page
@app.get("/")
def home():
    return render_template("home.html")


# Signup
@app.get("/signup")
def signup():
    return render_template("signup.html")


@app.post("/signup")
def signup_post():
    name = request.form["name"].strip()
    email = request.form["email"].strip().lower()
    password = request.form["password"]
    role = request.form.get("role", "student")
 
    if role not in ["student", "teacher"]:
        return render_template("signup.html", error="Invalid account type.")
    
    if not name or not email or not password:
        return render_template("signup.html", error="Please fill in all fields.")
 
    if not re.match(r"[^@]+@[^@]+\.[^@]+", email):
        return render_template("signup.html", error="Please enter a valid email.")
 
    if len(password) < 12:
        return render_template("signup.html", error="Password must be at least 12 characters.")
 
    with UseDatabase(db_config) as cursor:
        cursor.execute(
            "SELECT id FROM users WHERE email=%s", (email,)
        )
 
        if cursor.fetchone():
            return render_template("signup.html", error="Email already exists.")
 
        password_hash = generate_password_hash(password)
 
        cursor.execute("""
            INSERT INTO users (name, email, password_hash, role)
            VALUES (%s, %s, %s, %s)
        """, (name, email, password_hash, role))
 
    return redirect("/login")

 
 # Login
@app.get("/login")
def login():
    return render_template("login.html")


@app.post("/login")
def login_post():
    email = request.form["email"].strip().lower()
    password = request.form["password"]
 
    with UseDatabase(db_config) as cursor:
        cursor.execute(
            "SELECT * FROM users WHERE email=%s", (email,)
        )
        users = rows_as_dicts(cursor)
 
    user = users[0] if users else None
 
    if user and check_password_hash(user["password_hash"], password):
        session.clear()
        session["user_id"] = user["id"]
        session["name"] = user["name"]
        session["role"] = user["role"]
 
        return redirect("/dashboard")
 
    return render_template(
        "login.html", error="Email or password is incorrect."
    )

# Dashboard
@app.get("/dashboard")
def dashboard():
    if "user_id" not in session:
        return redirect("/login")
 
    if session["role"] == "teacher":
        return teacher_dashboard()

    return student_dashboard()


def student_dashboard(error=None):
    with UseDatabase(db_config) as cursor:
        cursor.execute(
            """
            SELECT classes.id, classes.name, users.name AS teacher_name
            FROM class_members
            JOIN classes ON classes.id = class_members.class_id
            JOIN users ON users.id = classes.teacher_id
            WHERE class_members.student_id = %s
            ORDER BY classes.name
            """,
            (session["user_id"],)
        )
        my_classes = rows_as_dicts(cursor)
 
        cursor.execute("SELECT COUNT(*) FROM problems")
        total_problems = cursor.fetchall()[0][0]
 
        cursor.execute(
            """
            SELECT COUNT(DISTINCT problem_id)
            FROM submissions
            WHERE user_id = %s AND status = 'Accepted'
            """,
            (session["user_id"],)
        )
        solved_problems = cursor.fetchall()[0][0]
 
    return render_template(
        "student_dashboard.html",
        error=error,
        my_classes=my_classes,
        total_problems=total_problems,
        solved_problems=solved_problems
    )
 
 
def teacher_dashboard():
    with UseDatabase(db_config) as cursor:
        cursor.execute(
            """
            SELECT classes.id, classes.name, classes.join_code,
                   COUNT(class_members.student_id) AS students
            FROM classes
            LEFT JOIN class_members ON class_members.class_id = classes.id
            WHERE classes.teacher_id = %s
            GROUP BY classes.id
            ORDER BY classes.name
            """,
            (session["user_id"],)
        )
        my_classes = rows_as_dicts(cursor)
 
    return render_template("teacher_dashboard.html", my_classes=my_classes)
 
 
# Classes
JOIN_CODE_CHARACTERS = "ABCDEFGHJKLMNPQRSTUVWXYZ23456789"
 
 
@app.post("/classes")
def create_class():
    if session.get("role") != "teacher":
        return redirect("/login")
 
    name = request.form.get("name", "").strip()
 
    if not name or len(name) > 100:
        return redirect("/dashboard")
 
    with UseDatabase(db_config) as cursor:
        # Pick a random code that no other class is using
        while True:
            join_code = "".join(secrets.choice(JOIN_CODE_CHARACTERS) for _ in range(6))
            cursor.execute("SELECT id FROM classes WHERE join_code = %s", (join_code,))
            if not cursor.fetchall():
                break
 
        cursor.execute(
            "INSERT INTO classes (name, join_code, teacher_id) VALUES (%s, %s, %s)",
            (name, join_code, session["user_id"])
        )
 
    return redirect("/dashboard")
 
 
@app.post("/classes/join")
def join_class():
    if session.get("role") != "student":
        return redirect("/login")
 
    join_code = request.form.get("join_code", "").strip().upper()
 
    with UseDatabase(db_config) as cursor:
        cursor.execute("SELECT id FROM classes WHERE join_code = %s", (join_code,))
        rows = cursor.fetchall()
 
        if rows:
            # IGNORE: joining a class you're already in does nothing
            cursor.execute(
                "INSERT IGNORE INTO class_members (class_id, student_id) VALUES (%s, %s)",
                (rows[0][0], session["user_id"])
            )
 
    if not rows:
        return student_dashboard(error="No class found with that code.")
 
    return redirect("/dashboard")
 
 
def get_class(class_id):
    # Returns (class_info, is_teacher), or (None, False) if this user isn't
    # the class's teacher or one of its students.
    with UseDatabase(db_config) as cursor:
        cursor.execute(
            """
            SELECT classes.id, classes.name, classes.join_code, classes.teacher_id,
                   users.name AS teacher_name
            FROM classes
            JOIN users ON users.id = classes.teacher_id
            WHERE classes.id = %s
            """,
            (class_id,)
        )
        rows = rows_as_dicts(cursor)
 
        cursor.execute(
            "SELECT student_id FROM class_members WHERE class_id = %s AND student_id = %s",
            (class_id, session["user_id"])
        )
        is_student = bool(cursor.fetchall())
 
    is_teacher = bool(rows) and rows[0]["teacher_id"] == session["user_id"]
 
    if not (is_teacher or is_student):
        return None, False
 
    return rows[0], is_teacher
 
 
def get_students(class_id):
    with UseDatabase(db_config) as cursor:
        cursor.execute(
            """
            SELECT users.id, users.name, users.email, class_members.joined_at
            FROM class_members
            JOIN users ON users.id = class_members.student_id
            WHERE class_members.class_id = %s
            ORDER BY users.name
            """,
            (class_id,)
        )
        return rows_as_dicts(cursor)
 
 
# Stream tab
@app.get("/class/<int:class_id>")
def class_stream(class_id):
    if "user_id" not in session:
        return redirect("/login")
 
    class_info, is_teacher = get_class(class_id)
    if not class_info:
        return "Class not found", 404
 
    recent_submissions = []
    if is_teacher:
        with UseDatabase(db_config) as cursor:
            cursor.execute(
                """
                SELECT users.name, problems.title, submissions.status,
                       submissions.passed_tests, submissions.failed_tests,
                       submissions.submitted_at
                FROM submissions
                JOIN users ON users.id = submissions.user_id
                JOIN problems ON problems.id = submissions.problem_id
                JOIN class_members ON class_members.student_id = submissions.user_id
                WHERE class_members.class_id = %s
                ORDER BY submissions.submitted_at DESC
                LIMIT 10
                """,
                (class_id,)
            )
            recent_submissions = rows_as_dicts(cursor)
 
    return render_template(
        "class_stream.html",
        class_info=class_info,
        is_teacher=is_teacher,
        tab="stream",
        recent_submissions=recent_submissions
    )
 
 
# Classwork tab
@app.get("/class/<int:class_id>/classwork")
def class_classwork(class_id):
    if "user_id" not in session:
        return redirect("/login")
 
    class_info, is_teacher = get_class(class_id)
    if not class_info:
        return "Class not found", 404
 
    return render_template(
        "class_classwork.html",
        class_info=class_info,
        is_teacher=is_teacher,
        tab="classwork"
    )
 
 
# People tab
@app.get("/class/<int:class_id>/people")
def class_people(class_id):
    if "user_id" not in session:
        return redirect("/login")
 
    class_info, is_teacher = get_class(class_id)
    if not class_info:
        return "Class not found", 404
 
    return render_template(
        "class_people.html",
        class_info=class_info,
        is_teacher=is_teacher,
        tab="people",
        students=get_students(class_id)
    )
 
 
# Grades tab (teacher only)
@app.get("/class/<int:class_id>/grades")
def class_grades(class_id):
    if "user_id" not in session:
        return redirect("/login")
 
    class_info, is_teacher = get_class(class_id)
    if not class_info or not is_teacher:
        return "Class not found", 404
 
    students = get_students(class_id)
 
    with UseDatabase(db_config) as cursor:
        cursor.execute("SELECT id, name FROM problem_packs ORDER BY position, id")
        packs = rows_as_dicts(cursor)

        cursor.execute(
            """
            SELECT problems.id, problems.pack_id,
                   (SELECT COUNT(*) FROM test_cases
                    WHERE test_cases.problem_id = problems.id) AS total_tests
            FROM problems
            """
        )
        problems = rows_as_dicts(cursor)

        # Each student's best score on each problem
        cursor.execute(
            """
            SELECT submissions.user_id, submissions.problem_id,
                   MAX(submissions.passed_tests) AS best
            FROM submissions
            JOIN class_members ON class_members.student_id = submissions.user_id
            WHERE class_members.class_id = %s
            GROUP BY submissions.user_id, submissions.problem_id
            """,
            (class_id,)
        )
        best = {(row["user_id"], row["problem_id"]): row["best"] for row in rows_as_dicts(cursor)}

    # Each pack's mark for each student: their best scores added up, out of all the pack's tests
    for pack in packs:
        pack["total_tests"] = sum(p["total_tests"] for p in problems if p["pack_id"] == pack["id"])

    grades = {}
    for student in students:
        for pack in packs:
            grades[(student["id"], pack["id"])] = sum(
                best.get((student["id"], p["id"]), 0) for p in problems if p["pack_id"] == pack["id"]
            )

    return render_template(
        "class_grades.html",
        class_info=class_info,
        is_teacher=is_teacher,
        tab="grades",
        students=students,
        packs=packs,
        grades=grades
    )

# Problems
def percent(passed, total):
    # 12 out of 20 -> 60
    return round(passed / total * 100) if total else 0


app.jinja_env.globals["percent"] = percent

# Show values the way Python writes them: True, 'hello', [1, 2]
app.jinja_env.filters["py"] = repr


def get_test_cases(problem_id):
    with UseDatabase(db_config) as cursor:
        cursor.execute(
            "SELECT args, expected, is_hidden FROM test_cases WHERE problem_id = %s ORDER BY id",
            (problem_id,)
        )
        return [
            {"args": json.loads(args), "expected": json.loads(expected), "is_hidden": bool(is_hidden)}
            for args, expected, is_hidden in cursor.fetchall()
        ]


def get_params(problem, count):
    # "def is_palindrome(text):" -> ["text"]. Falls back to arg1, arg2... if it can't tell.
    match = re.match(r"\s*def\s+\w+\s*\((.*?)\)", problem["starter_code"] or "")
    names = [name.strip() for name in match.group(1).split(",") if name.strip()] if match else []
    return names if len(names) == count else [f"arg{i}" for i in range(1, count + 1)]


@app.get("/problems")
def problems():
    if "user_id" not in session:
        return redirect("/login")

    with UseDatabase(db_config) as cursor:
        cursor.execute("SELECT id, name, description FROM problem_packs ORDER BY position, id")
        packs = rows_as_dicts(cursor)

        cursor.execute(
            """
            SELECT
                problems.*,
                COALESCE(MAX(submissions.passed_tests), 0) AS best_score,
                (SELECT COUNT(*) FROM test_cases
                 WHERE test_cases.problem_id = problems.id) AS total_tests
            FROM problems
            LEFT JOIN submissions
                ON problems.id = submissions.problem_id
                AND submissions.user_id = %s
            GROUP BY problems.id
            ORDER BY problems.id
            """,
            (session["user_id"],)
        )
        problems = rows_as_dicts(cursor)

    # Put each problem in its pack, and add up the pack's score
    for pack in packs:
        pack["problems"] = [p for p in problems if p["pack_id"] == pack["id"]]
        pack["best_score"] = sum(p["best_score"] for p in pack["problems"])
        pack["total_tests"] = sum(p["total_tests"] for p in pack["problems"])

    return render_template("problems.html", packs=packs)


@app.get("/problem/<int:problem_id>")
def problem(problem_id):
    if "user_id" not in session:
        return redirect("/login")

    with UseDatabase(db_config) as cursor:
        cursor.execute(
            "SELECT * FROM problems WHERE id = %s",
            (problem_id,)
        )
        rows = rows_as_dicts(cursor)

    if not rows:
        return "Problem not found", 404

    problem = rows[0]
    examples = [test for test in get_test_cases(problem_id) if not test["is_hidden"]]

    return render_template(
        "problem.html",
        problem=problem,
        examples=examples,
        params=get_params(problem, len(examples[0]["args"]) if examples else 0),
        starter_code=problem["starter_code"] or ""
    )


# Submit Solution
@app.post("/submit/<int:problem_id>")
def submit(problem_id):
    if "user_id" not in session:
        return redirect("/login")

    source_code = request.form.get("source_code", "").strip()

    if len(source_code) > 2000:
        return "Code is too long.", 400

    if not source_code:
        return "Please enter some code.", 400

    with UseDatabase(db_config) as cursor:
        cursor.execute(
            "SELECT * FROM problems WHERE id = %s",
            (problem_id,)
        )
        rows = rows_as_dicts(cursor)

    if not rows:
        return "Problem not found", 404

    problem = rows[0]

    with UseDatabase(db_config) as cursor:
        cursor.execute(
            """
            SELECT id
            FROM submissions
            WHERE user_id = %s
              AND submitted_at > NOW() - INTERVAL 5 SECOND
            LIMIT 1
            """,
            (session["user_id"],)
        )

        recent_submission = cursor.fetchone()

    if recent_submission:
        return "Please wait 5 seconds before submitting again.", 429

    test_cases = get_test_cases(problem_id)
    passed, failed, status, results, error = run_tests(source_code, problem["function_name"], test_cases)
    total = passed + failed
    score = f"{passed}/{total} tests passed ({percent(passed, total)}%)."

    if status == "Time Limit Exceeded":
        result_status = "Time Limit Exceeded"
        message = "Time Limit Exceeded. Your code took too long to run."

    elif status == "Runtime Error":
        result_status = "Runtime Error"
        message = f"Runtime Error. {error}" if error else "Runtime Error. Your code crashed before the tests could run."

    elif status != "Completed":
        result_status = "Error"
        message = "Could not run the tests. Please try again."

    elif failed == 0:
        result_status = "Accepted"
        message = "Accepted! " + score

    elif any(result["error"] for result in results):
        result_status = "Runtime Error"
        message = "Runtime Error. " + score

    else:
        result_status = "Wrong Answer"
        message = "Wrong Answer. " + score

    with UseDatabase(db_config) as cursor:
        cursor.execute(
            """
            INSERT INTO submissions
            (user_id, problem_id, source_code, status, passed_tests, failed_tests)
            VALUES (%s, %s, %s, %s, %s, %s)
            """,
            (
                session["user_id"],
                problem_id,
                source_code,
                result_status,
                passed,
                failed
            )
        )

    # One line per test for the page. Hidden tests only say passed or failed.
    test_results = [
        {
            "number": number,
            "hidden": test["is_hidden"],
            "args": test["args"],
            "expected": test["expected"],
            "passed": result["passed"],
            "got": result["got"],
            "error": result["error"],
            "printed": "" if test["is_hidden"] else result["printed"],
        }
        for number, (test, result) in enumerate(zip(test_cases, results), start=1)
    ]

    # Open the first failed case, like LeetCode
    failed_cases = [test["number"] for test in test_results if not test["passed"]]

    return render_template(
        "problem.html",
        problem=problem,
        message=message,
        result_status=result_status,
        passed=passed,
        total=total,
        error=error,
        test_results=test_results,
        selected_case=failed_cases[0] if failed_cases else 1,
        params=get_params(problem, len(test_cases[0]["args"]) if test_cases else 0),
        submitted=True,
        examples=[test for test in test_cases if not test["is_hidden"]],
        starter_code=source_code
    )


# Logout
@app.post("/logout")
def logout():
    session.clear()
    return redirect("/")
 
if __name__ == "__main__":
    app.run(debug=False)
from flask import Flask, render_template, request, redirect, session, abort
from DBcm import UseDatabase
from werkzeug.security import generate_password_hash, check_password_hash
import re
import ast
import json
from run import run_tests
import os
from flask_wtf.csrf import CSRFProtect
import secrets
from datetime import date, datetime, timedelta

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


# Error pages
@app.errorhandler(400)
@app.errorhandler(404)
@app.errorhandler(429)
def error_page(error):
    return render_template("error.html", error=error), error.code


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


CLASS_COLOURS = ["#315fba", "#23775b", "#a03c4e", "#6b4fa0", "#7a5a1e", "#2b6f86"]


def class_colour(class_id):
    # Same colour for the teacher and the students
    return CLASS_COLOURS[class_id % len(CLASS_COLOURS)]


def get_week():
    # Today and the next 6 days
    today = date.today()
    days = [today + timedelta(days=number) for number in range(7)]
    last = days[6]

    if today.month == last.month:
        title = f"{today.day} to {last.day} {last:%B}"
    else:
        title = f"{today.day} {today:%B} to {last.day} {last:%B}"

    return {"today": today, "days": days, "title": title}


def week_columns(week, first_day, last_day):
    # Grid columns for a bar, None if not in the next 7 days
    today = week["today"]
    last = week["days"][6]

    if last_day < today or first_day > last:
        return None

    start = (max(first_day, today) - today).days + 1
    end = (min(last_day, last) - today).days + 2
    return f"{start} / {end}"


def due_text(due_at, week):
    days_left = (due_at.date() - week["today"]).days

    if days_left == 0:
        return f"due today {due_at:%H:%M}"

    if days_left == 1:
        return f"due tomorrow {due_at:%H:%M}"

    if 1 < days_left < 7:
        return f"due {due_at:%A}"

    return f"due {due_at.day} {due_at:%b}"


def get_dashboard_assignments(my_classes, week):
    # All assignments, soonest first
    all_assignments = []
    for class_row in my_classes:
        assignments, best = get_assignments(class_row["id"])
        for assignment in assignments:
            due_day = assignment["due_at"].date()
            start_day = min(assignment["created_at"].date(), due_day)
            assignment["class"] = class_row
            assignment["best"] = best
            assignment["due"] = due_text(assignment["due_at"], week)
            assignment["due_soon"] = (due_day - week["today"]).days <= 1
            assignment["columns"] = week_columns(week, start_day, due_day)
            all_assignments.append(assignment)

    all_assignments.sort(key=lambda assignment: assignment["due_at"])
    return all_assignments


def student_dashboard(error=None):
    with UseDatabase(db_config) as cursor:
        cursor.execute(
            """
            SELECT classes.id, classes.name, classes.show_leaderboard, users.name AS teacher_name
            FROM class_members
            JOIN classes ON classes.id = class_members.class_id
            JOIN users ON users.id = classes.teacher_id
            WHERE class_members.student_id = %s
            ORDER BY classes.name
            """,
            (session["user_id"],)
        )
        my_classes = rows_as_dicts(cursor)

    week = get_week()
    stats = get_stats([session["user_id"]])[session["user_id"]]

    for class_row in my_classes:
        class_row["colour"] = class_colour(class_row["id"])
        if class_row["show_leaderboard"] and stats["points"]:
            students = get_leaderboard(class_row["id"])
            class_row["students"] = len(students)
            for student in students:
                if student["id"] == session["user_id"]:
                    class_row["rank"] = student["rank"]

    assignments = get_dashboard_assignments(my_classes, week)
    todo = []
    for assignment in assignments:
        add_student_mark(assignment, assignment["best"], session["user_id"])
        assignment["percent"] = percent(assignment["score"], assignment["total_tests"])

        progress = f"{assignment['score']}/{assignment['total_tests']} tests"
        if assignment["status"] == "Complete":
            assignment["summary"] = progress + ", done"
        elif assignment["is_closed"]:
            assignment["summary"] = progress + ", closed"
        elif assignment["status"] == "Not started":
            assignment["summary"] = "Not started, " + assignment["due"]
        else:
            assignment["summary"] = progress + ", " + assignment["due"]

        if not assignment["is_closed"]:
            for problem in assignment["problems"]:
                problem["score"] = assignment["best"].get((assignment["id"], session["user_id"], problem["id"]), 0)

            assignment["left"] = [p for p in assignment["problems"] if p["score"] < p["total_tests"]]
            if assignment["left"]:
                todo.append(assignment)

    return render_template(
        "student_dashboard.html",
        error=error,
        my_classes=my_classes,
        week=week,
        schedule=[assignment for assignment in assignments if assignment["columns"]],
        todo=todo,
        total_problems=get_total_problems(),
        stats=stats
    )


def teacher_dashboard():
    with UseDatabase(db_config) as cursor:
        cursor.execute(
            "SELECT id, name FROM classes WHERE teacher_id = %s ORDER BY name",
            (session["user_id"],)
        )
        my_classes = rows_as_dicts(cursor)

        cursor.execute(
            """
            SELECT COUNT(DISTINCT class_members.student_id)
            FROM class_members
            JOIN classes ON classes.id = class_members.class_id
            WHERE classes.teacher_id = %s
            """,
            (session["user_id"],)
        )
        total_students = cursor.fetchall()[0][0]

    week = get_week()

    for class_row in my_classes:
        class_row["colour"] = class_colour(class_row["id"])
        class_row["students"] = get_students(class_row["id"])
        class_row["open"] = 0
        class_row["finished"] = 0

    assignments = get_dashboard_assignments(my_classes, week)
    not_started = []
    for assignment in assignments:
        class_row = assignment["class"]
        students = class_row["students"]
        add_completed(assignment, assignment["best"], students)
        assignment["percent"] = percent(assignment["completed"], len(students))

        progress = f"{assignment['completed']}/{len(students)} finished"
        if assignment["is_closed"]:
            assignment["summary"] = progress + ", closed"
        else:
            assignment["summary"] = progress + ", " + assignment["due"]
            class_row["open"] += 1
            class_row["finished"] += assignment["completed"]

            names = []
            for student in students:
                if not has_started(assignment, assignment["best"], student["id"]):
                    names.append(student["name"])

            if names:
                not_started.append({"assignment": assignment, "names": names})

    return render_template(
        "teacher_dashboard.html",
        my_classes=my_classes,
        week=week,
        schedule=[assignment for assignment in assignments if assignment["columns"]],
        not_started=not_started,
        total_students=total_students
    )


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
                   classes.show_leaderboard, users.name AS teacher_name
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
 
    rows[0]["colour"] = class_colour(class_id)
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
        abort(404, "Class not found.")
 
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
 
 
# Assignments
def get_assignments(class_id):
    # Every assignment in the class (soonest due first) with its problems, plus
    # best[(assignment_id, user_id, problem_id)] = best score from BEFORE the due date.
    with UseDatabase(db_config) as cursor:
        cursor.execute(
            """
            SELECT id, title, due_at, created_at, NOW() > due_at AS is_closed
            FROM assignments
            WHERE class_id = %s
            ORDER BY due_at
            """,
            (class_id,)
        )
        assignments = rows_as_dicts(cursor)

        cursor.execute(
            """
            SELECT assignment_problems.assignment_id, problems.id, problems.title,
                   problems.difficulty,
                   (SELECT COUNT(*) FROM test_cases
                    WHERE test_cases.problem_id = problems.id) AS total_tests
            FROM assignment_problems
            JOIN assignments ON assignments.id = assignment_problems.assignment_id
            JOIN problems ON problems.id = assignment_problems.problem_id
            WHERE assignments.class_id = %s
            ORDER BY problems.id
            """,
            (class_id,)
        )
        problems = rows_as_dicts(cursor)

        # Late submissions are still saved, they just don't count here
        cursor.execute(
            """
            SELECT assignments.id AS assignment_id, submissions.user_id,
                   submissions.problem_id, MAX(submissions.passed_tests) AS best
            FROM assignments
            JOIN assignment_problems ON assignment_problems.assignment_id = assignments.id
            JOIN submissions ON submissions.problem_id = assignment_problems.problem_id
                            AND submissions.submitted_at <= assignments.due_at
            WHERE assignments.class_id = %s
            GROUP BY assignments.id, submissions.user_id, submissions.problem_id
            """,
            (class_id,)
        )
        best = {
            (row["assignment_id"], row["user_id"], row["problem_id"]): row["best"]
            for row in rows_as_dicts(cursor)
        }

    for assignment in assignments:
        assignment["problems"] = [p for p in problems if p["assignment_id"] == assignment["id"]]
        assignment["total_tests"] = sum(p["total_tests"] for p in assignment["problems"])

    return assignments, best


def get_score(assignment, best, student_id):
    # A student's best scores on each problem added up, e.g. 23 out of 30 tests
    return sum(best.get((assignment["id"], student_id, p["id"]), 0) for p in assignment["problems"])


def has_started(assignment, best, student_id):
    return any((assignment["id"], student_id, p["id"]) in best for p in assignment["problems"])


def add_completed(assignment, best, students):
    # Students with full marks
    assignment["completed"] = sum(
        1 for student in students
        if assignment["total_tests"] and get_score(assignment, best, student["id"]) == assignment["total_tests"]
    )


def add_student_mark(assignment, best, student_id):
    score = get_score(assignment, best, student_id)
    assignment["score"] = score

    if assignment["total_tests"] and score == assignment["total_tests"]:
        assignment["status"] = "Complete"
    elif assignment["is_closed"]:
        assignment["status"] = "Closed"
    elif has_started(assignment, best, student_id):
        assignment["status"] = "In progress"
    else:
        assignment["status"] = "Not started"


def get_packs():
    # Every pack with its problems, for picking problems when making an assignment
    with UseDatabase(db_config) as cursor:
        cursor.execute("SELECT id, name FROM problem_packs ORDER BY position, id")
        packs = rows_as_dicts(cursor)

        cursor.execute("SELECT id, title, difficulty, pack_id, teacher_id FROM problems ORDER BY id")
        problems = rows_as_dicts(cursor)

    for pack in packs:
        pack["problems"] = [p for p in problems if p["pack_id"] == pack["id"]]

    # The teacher's own problems go first
    my_problems = [p for p in problems if p["teacher_id"] == session["user_id"]]
    packs.insert(0, {"name": "My problems", "problems": my_problems, "is_mine": True})

    return packs


# Classwork tab
@app.get("/class/<int:class_id>/classwork")
def class_classwork(class_id):
    if "user_id" not in session:
        return redirect("/login")

    class_info, is_teacher = get_class(class_id)
    if not class_info:
        abort(404, "Class not found.")

    assignments, best = get_assignments(class_id)

    if is_teacher:
        students = get_students(class_id)
        for assignment in assignments:
            add_completed(assignment, best, students)
            assignment["students"] = len(students)
    else:
        for assignment in assignments:
            add_student_mark(assignment, best, session["user_id"])

    return render_template(
        "class_classwork.html",
        class_info=class_info,
        is_teacher=is_teacher,
        tab="classwork",
        assignments=assignments
    )


def get_assignment(class_id, assignment_id):
    assignments, best = get_assignments(class_id)
    matches = [a for a in assignments if a["id"] == assignment_id]
    if not matches:
        abort(404, "Assignment not found.")
    return matches[0], best


# New and edit assignment page
@app.get("/class/<int:class_id>/assignments/new")
def new_assignment(class_id):
    if "user_id" not in session:
        return redirect("/login")

    return show_assignment_form(class_id)


@app.get("/class/<int:class_id>/assignment/<int:assignment_id>/edit")
def edit_assignment(class_id, assignment_id):
    if "user_id" not in session:
        return redirect("/login")

    return show_assignment_form(class_id, assignment_id)


def show_assignment_form(class_id, assignment_id=None, error=None):
    class_info, is_teacher = get_class(class_id)
    if not class_info or not is_teacher:
        abort(404, "Class not found.")

    assignment = get_assignment(class_id, assignment_id)[0] if assignment_id else None

    if request.method == "POST":
        # Keep what the teacher typed
        title = request.form.get("title", "")
        due_at = request.form.get("due_at", "")
        picked = request.form.getlist("problem_ids")
    elif assignment:
        title = assignment["title"]
        due_at = assignment["due_at"].strftime("%Y-%m-%dT%H:%M")
        picked = [str(p["id"]) for p in assignment["problems"]]
    else:
        title = ""
        due_at = (datetime.now() + timedelta(days=7)).strftime("%Y-%m-%dT23:59")
        picked = request.args.getlist("problem_ids")

    return render_template(
        "assignment_create.html",
        class_info=class_info,
        is_teacher=is_teacher,
        tab="classwork",
        packs=get_packs(),
        assignment=assignment,
        error=error,
        title=title,
        due_at=due_at,
        picked=picked
    )


def read_assignment_form(new):
    # Checks the create/edit form
    title = request.form.get("title", "").strip()
    problem_ids = set(request.form.getlist("problem_ids", type=int))

    try:
        due_at = datetime.fromisoformat(request.form.get("due_at", ""))
    except ValueError:
        due_at = None

    with UseDatabase(db_config) as cursor:
        # Built-in problems or the teacher's own
        cursor.execute(
            "SELECT id FROM problems WHERE teacher_id IS NULL OR teacher_id = %s",
            (session["user_id"],)
        )
        problem_ids &= {row[0] for row in cursor.fetchall()}

    if not title or len(title) > 100:
        error = "Please give the assignment a title (up to 100 characters)."
    elif not due_at:
        error = "Please pick a due date."
    elif new and due_at <= datetime.now():
        # Edits may use a past date to close early
        error = "The due date must be in the future."
    elif not problem_ids:
        error = "Please pick at least one problem."
    else:
        error = None

    return title, due_at, sorted(problem_ids), error


@app.post("/class/<int:class_id>/assignments")
def create_assignment(class_id):
    if "user_id" not in session:
        return redirect("/login")

    class_info, is_teacher = get_class(class_id)
    if not class_info or not is_teacher:
        abort(404, "Class not found.")

    title, due_at, problem_ids, error = read_assignment_form(new=True)
    if error:
        return show_assignment_form(class_id, error=error)

    with UseDatabase(db_config) as cursor:
        cursor.execute(
            "INSERT INTO assignments (class_id, title, due_at) VALUES (%s, %s, %s)",
            (class_id, title, due_at)
        )
        assignment_id = cursor.lastrowid
        cursor.executemany(
            "INSERT INTO assignment_problems (assignment_id, problem_id) VALUES (%s, %s)",
            [(assignment_id, problem_id) for problem_id in problem_ids]
        )

    return redirect(f"/class/{class_id}/classwork")


@app.post("/class/<int:class_id>/assignment/<int:assignment_id>/edit")
def edit_assignment_post(class_id, assignment_id):
    if "user_id" not in session:
        return redirect("/login")

    class_info, is_teacher = get_class(class_id)
    if not class_info or not is_teacher:
        abort(404, "Class not found.")

    get_assignment(class_id, assignment_id)

    title, due_at, problem_ids, error = read_assignment_form(new=False)
    if error:
        return show_assignment_form(class_id, assignment_id, error)

    with UseDatabase(db_config) as cursor:
        cursor.execute(
            "UPDATE assignments SET title = %s, due_at = %s WHERE id = %s",
            (title, due_at, assignment_id)
        )
        # Replace the problem list
        cursor.execute("DELETE FROM assignment_problems WHERE assignment_id = %s", (assignment_id,))
        cursor.executemany(
            "INSERT INTO assignment_problems (assignment_id, problem_id) VALUES (%s, %s)",
            [(assignment_id, problem_id) for problem_id in problem_ids]
        )

    return redirect(f"/class/{class_id}/assignment/{assignment_id}")


@app.post("/class/<int:class_id>/assignment/<int:assignment_id>/delete")
def delete_assignment(class_id, assignment_id):
    if "user_id" not in session:
        return redirect("/login")

    class_info, is_teacher = get_class(class_id)
    if not class_info or not is_teacher:
        abort(404, "Class not found.")

    with UseDatabase(db_config) as cursor:
        # Its problems are removed too (ON DELETE CASCADE). Submissions are kept.
        cursor.execute(
            "DELETE FROM assignments WHERE id = %s AND class_id = %s",
            (assignment_id, class_id)
        )

    return redirect(f"/class/{class_id}/classwork")


@app.get("/class/<int:class_id>/assignment/<int:assignment_id>")
def class_assignment(class_id, assignment_id):
    if "user_id" not in session:
        return redirect("/login")

    class_info, is_teacher = get_class(class_id)
    if not class_info:
        abort(404, "Class not found.")

    assignment, best = get_assignment(class_id, assignment_id)
    students = get_students(class_id) if is_teacher else []

    for student in students:
        student["score"] = get_score(assignment, best, student["id"])

    if not is_teacher:
        add_student_mark(assignment, best, session["user_id"])

    return render_template(
        "assignment_view.html",
        class_info=class_info,
        is_teacher=is_teacher,
        tab="classwork",
        assignment=assignment,
        students=students,
        best=best,
        user_id=session["user_id"]
    )


# Gamification: points and streaks
POINTS = {"Easy": 10, "Medium": 20, "Hard": 30}


def get_stats(user_ids):
    # Points count each problem once. Streak = days in a row with an Accepted.
    stats = {
        user_id: {"points": 0, "solved": 0, "hard": 0, "streak": 0, "best_streak": 0}
        for user_id in user_ids
    }
    if not user_ids:
        return stats

    placeholders = ", ".join(["%s"] * len(user_ids))

    with UseDatabase(db_config) as cursor:
        cursor.execute(
            f"""
            SELECT solved.user_id, problems.difficulty
            FROM (SELECT DISTINCT user_id, problem_id FROM submissions
                  WHERE status = 'Accepted' AND user_id IN ({placeholders})) AS solved
            JOIN problems ON problems.id = solved.problem_id
            """,
            tuple(user_ids)
        )
        for user_id, difficulty in cursor.fetchall():
            stats[user_id]["points"] += POINTS.get(difficulty, 0)
            stats[user_id]["solved"] += 1
            if difficulty == "Hard":
                stats[user_id]["hard"] += 1

        cursor.execute(
            f"""
            SELECT DISTINCT user_id, DATE(submitted_at)
            FROM submissions
            WHERE status = 'Accepted' AND user_id IN ({placeholders})
            ORDER BY user_id, DATE(submitted_at)
            """,
            tuple(user_ids)
        )
        days = cursor.fetchall()

        cursor.execute("SELECT CURDATE()")
        today = cursor.fetchall()[0][0]

    run, last = 0, {}
    for user_id, day in days:
        previous = last.get(user_id)
        run = run + 1 if previous and (day - previous).days == 1 else 1
        last[user_id] = day
        stats[user_id]["best_streak"] = max(stats[user_id]["best_streak"], run)
        # Still going if solved today or yesterday
        if (today - day).days <= 1:
            stats[user_id]["streak"] = run

    return stats


def get_total_problems():
    # Built-in problems, plus any teacher ones this student tried
    with UseDatabase(db_config) as cursor:
        cursor.execute(
            """
            SELECT COUNT(*) FROM problems
            WHERE teacher_id IS NULL
               OR id IN (SELECT problem_id FROM submissions WHERE user_id = %s)
            """,
            (session["user_id"],)
        )
        return cursor.fetchall()[0][0]


# Badges: name, how to earn it, what it counts, how many you need
BADGES = [
    ("First solve", "Solve your first problem", "solved", 1),
    ("Getting going", "Solve 5 problems", "solved", 5),
    ("On a roll", "Reach a 3 day streak", "best_streak", 3),
    ("Homework done", "Finish an assignment on time", "homework", 1),
    ("First try", "Pass every test on your first go", "first_tries", 1),
    ("Problem solver", "Solve 10 problems", "solved", 10),
    ("Full week", "Reach a 7 day streak", "best_streak", 7),
    ("Tough one", "Solve a Hard problem", "hard", 1)
]


def get_badges(stats):
    # Worked out from submissions, so nothing extra is saved
    counts = dict(stats)

    with UseDatabase(db_config) as cursor:
        # Problems where the first submission was Accepted
        cursor.execute(
            """
            SELECT COUNT(*) FROM submissions
            WHERE status = 'Accepted'
              AND id IN (SELECT MIN(id) FROM submissions WHERE user_id = %s GROUP BY problem_id)
            """,
            (session["user_id"],)
        )
        counts["first_tries"] = cursor.fetchall()[0][0]

        cursor.execute("SELECT class_id FROM class_members WHERE student_id = %s", (session["user_id"],))
        class_ids = [row[0] for row in cursor.fetchall()]

    counts["homework"] = 0
    for class_id in class_ids:
        assignments, best = get_assignments(class_id)
        for assignment in assignments:
            add_student_mark(assignment, best, session["user_id"])
            if assignment["status"] == "Complete":
                counts["homework"] += 1

    badges = []
    for name, text, counted, goal in BADGES:
        progress = min(counts[counted], goal)
        badges.append({
            "name": name,
            "text": text,
            "type": counted,
            "goal": goal,
            "progress": progress,
            "earned": progress == goal
        })

    # Earned badges first
    badges.sort(key=lambda badge: not badge["earned"])
    return badges


@app.get("/profile")
def profile():
    if session.get("role") != "student":
        return redirect("/dashboard")

    stats = get_stats([session["user_id"]])[session["user_id"]]

    return render_template(
        "profile.html",
        stats=stats,
        total_problems=get_total_problems(),
        badges=get_badges(stats)
    )


# Leaderboard tab
def get_leaderboard(class_id):
    students = get_students(class_id)
    stats = get_stats([student["id"] for student in students])

    for student in students:
        student.update(stats[student["id"]])

    students.sort(key=lambda student: (-student["points"], -student["solved"], student["name"]))

    # Ties share a rank
    for position, student in enumerate(students, start=1):
        if position > 1 and student["points"] == students[position - 2]["points"]:
            student["rank"] = students[position - 2]["rank"]
        else:
            student["rank"] = position

    return students


@app.get("/class/<int:class_id>/leaderboard")
def class_leaderboard(class_id):
    if "user_id" not in session:
        return redirect("/login")

    class_info, is_teacher = get_class(class_id)
    if not class_info or not (is_teacher or class_info["show_leaderboard"]):
        abort(404, "Class not found.")

    students = get_leaderboard(class_id)

    return render_template(
        "class_leaderboard.html",
        class_info=class_info,
        is_teacher=is_teacher,
        tab="leaderboard",
        students=students
    )


@app.post("/class/<int:class_id>/leaderboard/toggle")
def toggle_leaderboard(class_id):
    if "user_id" not in session:
        return redirect("/login")

    class_info, is_teacher = get_class(class_id)
    if not class_info or not is_teacher:
        abort(404, "Class not found.")

    with UseDatabase(db_config) as cursor:
        cursor.execute(
            "UPDATE classes SET show_leaderboard = NOT show_leaderboard WHERE id = %s",
            (class_id,)
        )

    return redirect(f"/class/{class_id}/leaderboard")


# People tab
@app.get("/class/<int:class_id>/people")
def class_people(class_id):
    if "user_id" not in session:
        return redirect("/login")
 
    class_info, is_teacher = get_class(class_id)
    if not class_info:
        abort(404, "Class not found.")
 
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
        abort(404, "Class not found.")
 
    students = get_students(class_id)
    assignments, best = get_assignments(class_id)

    grades = {}
    for student in students:
        percents = []
        for assignment in assignments:
            score = get_score(assignment, best, student["id"])
            grades[(student["id"], assignment["id"])] = score
            percents.append(percent(score, assignment["total_tests"]))

        # Every assignment counts the same, however many tests it has
        student["average"] = round(sum(percents) / len(percents)) if percents else 0

    return render_template(
        "class_grades.html",
        class_info=class_info,
        is_teacher=is_teacher,
        tab="grades",
        students=students,
        assignments=assignments,
        grades=grades
    )

# Problems
def percent(passed, total):
    # 12 out of 20 -> 60
    return round(passed / total * 100) if total else 0


app.jinja_env.globals["percent"] = percent


def ordinal(number):
    # 1 -> 1st, 2 -> 2nd
    endings = {1: "st", 2: "nd", 3: "rd"}

    if number % 100 in (11, 12, 13):
        return f"{number}th"

    return f"{number}{endings.get(number % 10, 'th')}"


app.jinja_env.filters["ordinal"] = ordinal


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

    my_problems = [p for p in problems if p["teacher_id"] == session["user_id"]]

    return render_template("problems.html", packs=packs, my_problems=my_problems)


def get_problem(problem_id):
    with UseDatabase(db_config) as cursor:
        cursor.execute("SELECT * FROM problems WHERE id = %s", (problem_id,))
        rows = rows_as_dicts(cursor)

    if not rows or not can_open(rows[0]):
        abort(404, "Problem not found.")

    return rows[0]


def can_open(problem):
    if problem["teacher_id"] in (None, session["user_id"]):
        return True

    # Another teacher's problem: only students who were assigned it
    with UseDatabase(db_config) as cursor:
        cursor.execute(
            """
            SELECT assignments.id
            FROM assignments
            JOIN assignment_problems ON assignment_problems.assignment_id = assignments.id
            JOIN class_members ON class_members.class_id = assignments.class_id
            WHERE assignment_problems.problem_id = %s AND class_members.student_id = %s
            """,
            (problem["id"], session["user_id"])
        )
        return len(cursor.fetchall()) > 0


def get_assignment_context(problem_id):
    # The assignment the problem was opened from, if valid
    assignment_id = request.args.get("assignment", type=int)
    if not assignment_id:
        return None

    with UseDatabase(db_config) as cursor:
        cursor.execute(
            """
            SELECT assignments.id, assignments.title, assignments.due_at, assignments.class_id
            FROM assignments
            JOIN assignment_problems ON assignment_problems.assignment_id = assignments.id
            JOIN classes ON classes.id = assignments.class_id
            LEFT JOIN class_members ON class_members.class_id = classes.id
                                   AND class_members.student_id = %s
            WHERE assignments.id = %s AND assignment_problems.problem_id = %s
              AND (classes.teacher_id = %s OR class_members.student_id IS NOT NULL)
            """,
            (session["user_id"], assignment_id, problem_id, session["user_id"])
        )
        rows = rows_as_dicts(cursor)

    return rows[0] if rows else None


def show_problem(problem, source_code=None, **result):
    test_cases = get_test_cases(problem["id"])

    return render_template(
        "problem.html",
        problem=problem,
        examples=[test for test in test_cases if not test["is_hidden"]],
        params=get_params(problem, len(test_cases[0]["args"]) if test_cases else 0),
        starter_code=(problem["starter_code"] or "") if source_code is None else source_code,
        assignment=get_assignment_context(problem["id"]),
        **result
    )


@app.get("/problem/<int:problem_id>")
def problem(problem_id):
    if "user_id" not in session:
        return redirect("/login")

    return show_problem(get_problem(problem_id))


# Teacher problems
def get_my_problem(problem_id):
    problem = get_problem(problem_id)
    if problem["teacher_id"] != session["user_id"]:
        abort(404, "Problem not found.")

    with UseDatabase(db_config) as cursor:
        cursor.execute(
            "SELECT COUNT(*) FROM submissions WHERE problem_id = %s AND user_id != %s",
            (problem_id, session["user_id"])
        )
        # New tests would break the marks students already have
        problem["locked"] = cursor.fetchall()[0][0] > 0

        cursor.execute("SELECT COUNT(*) FROM assignment_problems WHERE problem_id = %s", (problem_id,))
        problem["assigned"] = cursor.fetchall()[0][0] > 0

    return problem


def test_lines(tests, is_hidden):
    # Saved tests back to one line each
    lines = []
    for test in tests:
        if test["is_hidden"] == is_hidden:
            lines.append(", ".join(repr(arg) for arg in test["args"]))

    return "\n".join(lines)


def show_problem_form(problem=None, details=None, tests=None, error=None):
    form = {"difficulty": "Easy"}

    if problem:
        saved_tests = get_test_cases(problem["id"])
        form.update(problem)
        form["examples"] = test_lines(saved_tests, False)
        form["hidden"] = test_lines(saved_tests, True)

    # Keep what the teacher typed
    form.update(request.form.to_dict())

    return render_template(
        "problem_create.html",
        problem=problem,
        form=form,
        details=details,
        tests=tests,
        error=error
    )


def read_solution(solution):
    # Function name and inputs, e.g. "add" and "a, b"
    try:
        lines = ast.parse(solution).body
    except SyntaxError as e:
        return None, None, f"Your solution has a SyntaxError on line {e.lineno}: {e.msg}"

    functions = [line for line in lines if isinstance(line, ast.FunctionDef)]
    if not functions:
        return None, None, "Your solution needs a function, like def add(a, b):"

    # Helper functions come first, so use the last one
    function = functions[-1]
    for arg in function.args.args:
        arg.annotation = None

    return function.name, ast.unparse(function.args), None


def read_tests():
    # One test per line, e.g. "hello", 3
    tests = []
    for box in ["examples", "hidden"]:
        for line in request.form.get(box, "").splitlines():
            if not line.strip():
                continue

            try:
                args = ast.literal_eval(f"[{line}]")
                # Tests are saved as JSON, so tuples turn into lists
                args = json.loads(json.dumps(args, allow_nan=False))
            except (ValueError, SyntaxError, TypeError, MemoryError, RecursionError):
                return [], f"Can't read this test: {line.strip()[:100]} (text needs quotes, like \"hello\")."

            tests.append({"args": args, "expected": None, "is_hidden": box == "hidden"})

    if all(test["is_hidden"] for test in tests):
        return [], "Please add at least one example test."

    return tests, None


def read_problem_form(locked=False):
    # Checks the form, then runs the solution to get the answers
    details = {
        "title": request.form.get("title", "").strip(),
        "difficulty": request.form.get("difficulty"),
        "description": request.form.get("description", "").strip(),
        "solution": request.form.get("solution", "").strip()
    }

    if not details["title"] or len(details["title"]) > 100:
        return details, [], "Please give the problem a title (up to 100 characters)."

    if details["difficulty"] not in POINTS:
        return details, [], "Please pick a difficulty."

    if not details["description"]:
        return details, [], "Please describe the problem."

    if locked:
        return details, [], None

    if len(details["solution"]) > 2000:
        return details, [], "Your solution is too long (2000 characters at most)."

    name, params, error = read_solution(details["solution"])
    if error:
        return details, [], error

    details["function_name"] = name
    details["starter_code"] = f"def {name}({params}):\n    pass"

    if params:
        tests, error = read_tests()
        if error:
            return details, [], error
    else:
        # No inputs, so one test is enough
        tests = [{"args": [], "expected": None, "is_hidden": False}]

    passed, failed, status, results, error = run_tests(details["solution"], name, tests)

    if status == "Judge Unavailable":
        return details, [], "The judge is unavailable right now. Please try again in a minute."

    if status == "Time Limit Exceeded":
        return details, [], "Your solution took too long to run."

    if status != "Completed":
        return details, [], f"Your solution crashed. {error or ''}"

    for test, result in zip(tests, results):
        test["expected"] = result["got"]
        test["error"] = result["error"]
        try:
            json.dumps(result["got"], allow_nan=False)
        except ValueError:
            test["error"] = "The answer can't be infinity or NaN."

    if any(test["error"] for test in tests):
        error = "Your solution failed on a test. Fix it or change the test."
    elif all(test["expected"] is None for test in tests):
        error = "Your solution returned nothing. Use return instead of print."

    return details, tests, error


def save_tests(cursor, problem_id, tests):
    cursor.executemany(
        "INSERT INTO test_cases (problem_id, args, expected, is_hidden) VALUES (%s, %s, %s, %s)",
        [
            (problem_id, json.dumps(test["args"]), json.dumps(test["expected"]), test["is_hidden"])
            for test in tests
        ]
    )


@app.get("/problems/new")
def new_problem():
    if session.get("role") != "teacher":
        return redirect("/login")

    return show_problem_form()


@app.post("/problems/new")
def create_problem():
    if session.get("role") != "teacher":
        return redirect("/login")

    details, tests, error = read_problem_form()
    if error or request.form.get("action") != "save":
        return show_problem_form(None, details, tests, error)

    with UseDatabase(db_config) as cursor:
        cursor.execute(
            """
            INSERT INTO problems
            (title, difficulty, description, solution, function_name, starter_code, teacher_id)
            VALUES (%s, %s, %s, %s, %s, %s, %s)
            """,
            (
                details["title"],
                details["difficulty"],
                details["description"],
                details["solution"],
                details["function_name"],
                details["starter_code"],
                session["user_id"]
            )
        )
        problem_id = cursor.lastrowid
        save_tests(cursor, problem_id, tests)

    # Came from a new assignment: go back with this problem ticked
    class_id = request.args.get("class_id", type=int)
    if class_id:
        return redirect(f"/class/{class_id}/assignments/new?problem_ids={problem_id}")

    return redirect("/problems")


@app.get("/problem/<int:problem_id>/edit")
def edit_problem(problem_id):
    if "user_id" not in session:
        return redirect("/login")

    return show_problem_form(get_my_problem(problem_id))


@app.post("/problem/<int:problem_id>/edit")
def edit_problem_post(problem_id):
    if "user_id" not in session:
        return redirect("/login")

    problem = get_my_problem(problem_id)
    details, tests, error = read_problem_form(problem["locked"])
    if error or request.form.get("action") != "save":
        return show_problem_form(problem, details, tests, error)

    with UseDatabase(db_config) as cursor:
        cursor.execute(
            "UPDATE problems SET title = %s, difficulty = %s, description = %s WHERE id = %s",
            (details["title"], details["difficulty"], details["description"], problem_id)
        )

        if not problem["locked"]:
            cursor.execute(
                "UPDATE problems SET solution = %s, function_name = %s, starter_code = %s WHERE id = %s",
                (details["solution"], details["function_name"], details["starter_code"], problem_id)
            )
            # Replace the tests, and the teacher's own tries at the old ones
            cursor.execute("DELETE FROM test_cases WHERE problem_id = %s", (problem_id,))
            cursor.execute(
                "DELETE FROM submissions WHERE problem_id = %s AND user_id = %s",
                (problem_id, session["user_id"])
            )
            save_tests(cursor, problem_id, tests)

    return redirect("/problems")


@app.post("/problem/<int:problem_id>/delete")
def delete_problem(problem_id):
    if "user_id" not in session:
        return redirect("/login")

    problem = get_my_problem(problem_id)
    if problem["locked"] or problem["assigned"]:
        abort(400, "This problem is being used, so it can't be deleted.")

    with UseDatabase(db_config) as cursor:
        cursor.execute("DELETE FROM test_cases WHERE problem_id = %s", (problem_id,))
        cursor.execute(
            "DELETE FROM submissions WHERE problem_id = %s AND user_id = %s",
            (problem_id, session["user_id"])
        )
        cursor.execute("DELETE FROM problems WHERE id = %s", (problem_id,))

    return redirect("/problems")


# Submit Solution
@app.post("/submit/<int:problem_id>")
def submit(problem_id):
    if "user_id" not in session:
        return redirect("/login")

    problem = get_problem(problem_id)
    source_code = request.form.get("source_code", "").strip()

    # Shown on the problem page so the code isn't lost
    def not_run(message):
        return show_problem(problem, source_code, submitted=True, result_status="Not run",
                            message=message, total=0, test_results=[])

    if len(source_code) > 2000:
        return not_run("Your code is too long (2000 characters at most).")

    if not source_code:
        return not_run("Please enter some code.")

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
        return not_run("Please wait 5 seconds before submitting again.")

    test_cases = get_test_cases(problem_id)
    passed, failed, status, results, error = run_tests(source_code, problem["function_name"], test_cases)

    if status == "Judge Unavailable":
        # Not saved, the code never ran
        return not_run("The judge is unavailable right now. Please try again in a minute.")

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

    return show_problem(
        problem,
        source_code,
        submitted=True,
        message=message,
        result_status=result_status,
        passed=passed,
        total=total,
        error=error,
        test_results=test_results,
        selected_case=failed_cases[0] if failed_cases else 1
    )


# Logout
@app.post("/logout")
def logout():
    session.clear()
    return redirect("/")
 
if __name__ == "__main__":
    app.run(debug=False)

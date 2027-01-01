# CodeSite

CodeSite is a website for learning to code by solving problems. Teachers create classes, set
assignments and write their own problems. Students write their code in the browser, and CodeSite
runs it against tests and marks it straight away.

This is my final year project for the BSc in Software Development at SETU Carlow.

![Student dashboard](screenshots/student-dashboard.png)

## What it does

**For students**
- Solve problems in a code editor in the browser, with instant results for every test
- Join a class with a code and see what's due in the next 7 days
- Earn points and badges, keep a daily streak and climb the class leaderboard

**For teachers**
- Create a class and share its join code
- Set assignments by ticking problems and picking a due date, and they mark themselves
- Create problems by writing a solution and typing the test inputs. CodeSite works out the answers
- See every student's marks, and who hasn't started yet

| Solving a problem | Creating a problem |
|---|---|
| ![Problem page](screenshots/problem.png) | ![New problem page](screenshots/new-problem.png) |

## How it works

```
Browser -> app.py (website) -> run.py -> runcode/runner.py -> a new Docker container
```

1. The student submits their code and "app.py" loads the problem's tests from the database.
2. "run.py" joins the code and the test inputs into one Python program and sends it to the runner.
3. The runner starts a new Docker container, runs the program and sends back what it printed.
   The container is then deleted.
4. "run.py" compares each answer with the expected one, and "app.py" saves and shows the result.

Students' code never runs on the website itself. Each container has no internet access, a 6 second
limit, 128 MB of memory and a read-only filesystem. There is more about this in
[runcode/README.md](runcode/README.md).

**Built with:** Python, Flask 3, MySQL with DBcm, Docker, and CodeMirror for the editor.

| File | What it does |
|---|---|
| "app.py" | The website: pages, accounts, classes, assignments and marks |
| "run.py" | Sends code to the runner and marks the answers |
| "runcode/" | The runner, with its own README |
| "templates/" and "static/" | The pages and styles |

## Running it on your computer

You need [Python 3.12](https://www.python.org/downloads/) or newer,
[Docker Desktop](https://www.docker.com/products/docker-desktop/), and MySQL 8 or
[MariaDB](https://mariadb.org/download/). These steps are for Windows PowerShell.

**1. Download CodeSite and what it needs**

```powershell
git clone https://github.com/krivyy/CodeSite-Y4-Project.git
cd CodeSite-Y4-Project
py -m pip install -r requirements.txt -r runcode/requirements.txt
docker pull python:3.12-slim
```

**2. Create the database**

Log in with "mysql -u root -p" (or "mariadb -u root -p"), then paste in the SQL below.

<details>
<summary>Show the SQL</summary>

```sql
CREATE DATABASE codesite;
USE codesite;

CREATE TABLE users (
    id INT AUTO_INCREMENT PRIMARY KEY,
    name VARCHAR(100) NOT NULL,
    email VARCHAR(255) NOT NULL UNIQUE,
    password_hash VARCHAR(255) NOT NULL,
    role ENUM('student', 'teacher') NOT NULL DEFAULT 'student',
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP
);

CREATE TABLE problem_packs (
    id INT AUTO_INCREMENT PRIMARY KEY,
    name VARCHAR(100) NOT NULL,
    description TEXT,
    position INT NOT NULL DEFAULT 0
);

CREATE TABLE problems (
    id INT AUTO_INCREMENT PRIMARY KEY,
    title VARCHAR(100) NOT NULL,
    description TEXT NOT NULL,
    difficulty VARCHAR(20) NOT NULL,
    function_name VARCHAR(100) NOT NULL,
    starter_code TEXT,
    pack_id INT NULL,
    teacher_id INT NULL,
    solution TEXT NULL,
    FOREIGN KEY (pack_id) REFERENCES problem_packs(id),
    FOREIGN KEY (teacher_id) REFERENCES users(id)
);

CREATE TABLE test_cases (
    id INT AUTO_INCREMENT PRIMARY KEY,
    problem_id INT NOT NULL,
    args JSON NOT NULL,
    expected JSON NOT NULL,
    is_hidden BOOLEAN NOT NULL DEFAULT FALSE,
    FOREIGN KEY (problem_id) REFERENCES problems(id)
);

CREATE TABLE submissions (
    id INT AUTO_INCREMENT PRIMARY KEY,
    user_id INT NOT NULL,
    problem_id INT NOT NULL,
    source_code TEXT NOT NULL,
    status VARCHAR(50) NOT NULL,
    passed_tests INT DEFAULT 0,
    failed_tests INT DEFAULT 0,
    submitted_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (user_id) REFERENCES users(id),
    FOREIGN KEY (problem_id) REFERENCES problems(id)
);

CREATE TABLE classes (
    id INT AUTO_INCREMENT PRIMARY KEY,
    name VARCHAR(100) NOT NULL,
    join_code VARCHAR(6) NOT NULL UNIQUE,
    teacher_id INT NOT NULL,
    show_leaderboard BOOLEAN NOT NULL DEFAULT TRUE,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (teacher_id) REFERENCES users(id)
);

CREATE TABLE class_members (
    class_id INT NOT NULL,
    student_id INT NOT NULL,
    joined_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    PRIMARY KEY (class_id, student_id),
    FOREIGN KEY (class_id) REFERENCES classes(id),
    FOREIGN KEY (student_id) REFERENCES users(id)
);

CREATE TABLE assignments (
    id INT AUTO_INCREMENT PRIMARY KEY,
    class_id INT NOT NULL,
    title VARCHAR(100) NOT NULL,
    due_at DATETIME NOT NULL,
    created_at TIMESTAMP DEFAULT CURRENT_TIMESTAMP,
    FOREIGN KEY (class_id) REFERENCES classes(id)
);

CREATE TABLE assignment_problems (
    assignment_id INT NOT NULL,
    problem_id INT NOT NULL,
    PRIMARY KEY (assignment_id, problem_id),
    FOREIGN KEY (assignment_id) REFERENCES assignments(id) ON DELETE CASCADE,
    FOREIGN KEY (problem_id) REFERENCES problems(id)
);
```

</details>

**3. Start the runner**

Open Docker Desktop, then run this in one PowerShell window:

```powershell
$env:RUNNER_TOKEN = "dev-token"
py runcode/runner.py
```

**4. Start the website**

Run this in a second window, with your own database password:

```powershell
$env:SECRET_KEY = "any-long-random-text"
$env:MYSQLHOST = "localhost"
$env:MYSQLUSER = "root"
$env:MYSQLPASSWORD = "your-password"
$env:MYSQLDATABASE = "codesite"
$env:RUNNER_URL = "http://127.0.0.1:8000"
$env:RUNNER_TOKEN = "dev-token"
py app.py
```

Then open http://127.0.0.1:5000.

**5. Try it out**

A new database has no problems in it, so sign up as a teacher and click **New problem** in the top
bar. Next, create a class and an assignment, then sign up as a student in a private window and join
with the class code.

"dev-token" and "any-long-random-text" are only for your own computer. Use long random values
anywhere else, and never commit them.

## Licence

[GNU General Public License v3.0](LICENSE)
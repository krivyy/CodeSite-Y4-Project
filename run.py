import json
import math
import os
import requests


def run_tests(source_code, function_name, test_cases):
    # test_cases come from the database: [{"args": [3, 5], "expected": 8}, ...]
    # Returns passed, failed, status, a result for each test, and an error message
    # if the code couldn't run at all.

    total = len(test_cases)

    if not test_cases or not function_name.isidentifier():
        return 0, total, "Error", [], None

    # Only the inputs go into the program. The expected answers stay here,
    # so the student's code can't see them or fake a pass.
    inputs = json.dumps([test["args"] for test in test_cases])

    # The harness runs the student's code itself, so it can report a syntax
    # error or a missing function clearly, and capture what each test printed.
    combined_code = f"""
import contextlib as _contextlib
import io as _io
import json as _json

_source = {source_code!r}
_report = {{"error": None, "printed": "", "results": []}}
_namespace = {{"__name__": "solution"}}

try:
    _compiled = compile(_source, "solution.py", "exec")
except SyntaxError as _e:
    _report["error"] = f"SyntaxError on line {{_e.lineno}}: {{_e.msg}}"
else:
    _printed = _io.StringIO()
    try:
        with _contextlib.redirect_stdout(_printed):
            exec(_compiled, _namespace)
    except BaseException as _e:
        _report["error"] = type(_e).__name__ + ": " + str(_e)[:200]
    _report["printed"] = _printed.getvalue()[:500]

    _function = _namespace.get({function_name!r})
    if _report["error"] is None and not callable(_function):
        _report["error"] = "No function called {function_name} was found. Check the spelling of its name."

    if _report["error"] is None:
        for _args in _json.loads({inputs!r}):
            _out = _io.StringIO()
            try:
                with _contextlib.redirect_stdout(_out):
                    _value = _function(*_args)
                _json.dumps(_value)
                _report["results"].append({{"ok": True, "value": _value, "printed": _out.getvalue()[:500]}})
            except BaseException as _e:
                _report["results"].append({{"ok": False, "error": type(_e).__name__ + ": " + str(_e)[:200], "printed": _out.getvalue()[:500]}})

print("CODESITE_OUTPUTS:" + _json.dumps(_report))
"""

    # Runner connection
    runner_url = os.environ["RUNNER_URL"].rstrip("/")
    runner_token = os.environ["RUNNER_TOKEN"]

    try:
        response = requests.post(
            f"{runner_url}/run",
            headers={"X-Runner-Token": runner_token},
            json={"code": combined_code},
            timeout=30
        )

        response.raise_for_status()
        result = response.json()

    except (requests.RequestException, ValueError):
        return 0, 0, "Judge Unavailable", [], None

    # Check the runner's result
    status = result.get("status")

    if status == "error":
        # Docker is down
        return 0, 0, "Judge Unavailable", [], None

    if status == "time_limit":
        return 0, total, "Time Limit Exceeded", [], None

    if status != "ok" or result.get("exit_code") != 0:
        return 0, total, "Runtime Error", [], None

    # Find the outputs line (the last one, in case the student printed their own)
    output = result.get("stdout") or ""
    lines = [line for line in output.splitlines() if line.startswith("CODESITE_OUTPUTS:")]

    try:
        report = json.loads(lines[-1][len("CODESITE_OUTPUTS:"):])
        outputs = report["results"]
    except (IndexError, ValueError, KeyError, TypeError):
        return 0, total, "Runtime Error", [], None

    if report.get("error"):
        return 0, total, "Runtime Error", [], report["error"]

    if not isinstance(outputs, list) or len(outputs) != total:
        return 0, total, "Runtime Error", [], None

    # Mark each test against the expected answer
    results = []
    for output, test in zip(outputs, test_cases):
        ok = isinstance(output, dict) and output.get("ok")
        passed = bool(ok) and answers_match(output.get("value"), test["expected"])
        results.append({
            "passed": passed,
            "got": output.get("value") if ok else None,
            "error": None if ok else output.get("error", "Error"),
            "printed": output.get("printed", "") if isinstance(output, dict) else "",
        })

    passed = sum(1 for r in results if r["passed"])
    return passed, total - passed, "Completed", results, None


def answers_match(got, expected):
    # Decimals are compared with a tiny tolerance, so 0.1 + 0.2 counts as 0.3
    if isinstance(got, bool) or isinstance(expected, bool):
        return got is expected
    if isinstance(got, (int, float)) and isinstance(expected, (int, float)):
        return math.isclose(got, expected, rel_tol=1e-9, abs_tol=1e-9)
    return got == expected

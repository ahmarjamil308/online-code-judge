import json
import uuid
import pytest
from fastapi.testclient import TestClient
from app.main import app
from app.database import SessionLocal
from app.migrate import run_migrations
from app.seed import run_seed
from app.models import User, Problem, TestCase, Submission
from app.sandbox import compare_outputs, execute_submission
from app.scoring import calculate_final_score
from app.ai_service import evaluate_with_ai_judge
from app.worker import process_submission_id

client = TestClient(app)

@pytest.fixture(scope="session", autouse=True)
def setup_db():
    run_migrations()
    run_seed()

def get_token(email: str, password: str, is_admin: bool = False) -> str:
    url = "/api/auth/admin-login" if is_admin else "/api/auth/login"
    res = client.post(url, json={"email": email, "password": password})
    assert res.status_code == 200, res.text
    return res.json()["access_token"]

# 1. UNIT TESTS: OUTPUT COMPARISON & SCORING
def test_output_comparison_modes():
    assert compare_outputs("42 \n", "42", mode="trimmed") is True
    assert compare_outputs("42 \n", "42", mode="exact") is False
    assert compare_outputs("1   2\n3", "1 2 3", mode="whitespace_insensitive") is True

def test_scoring_modes_and_weights():
    assert calculate_final_score(80.0, 100.0, test_weight=0.8, ai_weight=0.2) == 84.0
    # Fallback when AI is unavailable (ai_score=None)
    assert calculate_final_score(75.0, None, test_weight=0.8, ai_weight=0.2) == 75.0
    # Teacher override takes priority
    assert calculate_final_score(50.0, 50.0, override_score=92.5) == 92.5

# 2. AI JUDGE VALIDATION WITH MOCKED LLM & FALLBACK
def test_ai_judge_mocked_and_fallback():
    def mock_llm_hardcoded(prompt: str) -> str:
        assert "SECRET_HIDDEN_INPUT" not in prompt
        return json.dumps({
            "score": 15,
            "hardcoded": True,
            "suspicious": True,
            "verdict": "hardcoded",
            "summary": "Solution hardcodes sample outputs.",
            "issues": ["Hardcoded branch detected"]
        })

    res = evaluate_with_ai_judge(
        problem_title="Sum Two Numbers",
        problem_description="Add A and B",
        language="python",
        source_code="if input() == '1 2': print(3)",
        passed_cases=2,
        total_cases=10,
        exec_verdict="Wrong Answer",
        llm_callable=mock_llm_hardcoded,
    )
    assert res["available"] is True
    assert res["hardcoded"] is True
    assert res["score"] == 15.0

    # Fallback when LLM raises error
    def broken_llm(prompt: str) -> str:
        raise ConnectionError("LLM service unreachable")

    fallback_res = evaluate_with_ai_judge(
        problem_title="Sum Two Numbers",
        problem_description="Add A and B",
        language="python",
        source_code="print(sum(map(int, input().split())))",
        passed_cases=10,
        total_cases=10,
        exec_verdict="Accepted",
        llm_callable=broken_llm,
    )
    assert fallback_res["available"] is False
    assert fallback_res["score"] is None

# 3. PERMISSION CHECKS & HIDDEN TEST CASE LEAK TEST
def test_permissions_and_hidden_test_leak():
    student_token = get_token("student1@example.com", "StudentPass123!")
    headers = {"Authorization": f"Bearer {student_token}"}

    # Student cannot reach admin or teacher endpoints
    assert client.get("/api/admin/users", headers=headers).status_code == 403
    assert client.get("/api/teacher/submissions", headers=headers).status_code == 403

    # Insert a problem with a unique canary secret in hidden test case
    db = SessionLocal()
    canary_in = "HIDDEN_CANARY_INPUT_987654"
    canary_out = "HIDDEN_CANARY_OUTPUT_123456"
    slug = f"leak-test-{uuid.uuid4().hex[:6]}"
    prob = Problem(
        slug=slug,
        title="Leak Isolation Test",
        description="Echo input",
        starter_code={"python": "print(input())"},
        reference_solution="print(input())",
        reference_verified=True,
        is_published=True,
    )
    db.add(prob)
    db.commit()
    db.refresh(prob)
    db.add(TestCase(problem_id=prob.id, order_index=1, input_data="PUBLIC_IN", expected_output="PUBLIC_OUT", is_public=True))
    db.add(TestCase(problem_id=prob.id, order_index=2, input_data=canary_in, expected_output=canary_out, is_public=False))
    db.commit()
    prob_id = prob.id
    db.close()

    # Check problem endpoint response
    prob_resp = client.get(f"/api/student/problems/{prob_id}", headers=headers)
    assert prob_resp.status_code == 200
    raw_json = prob_resp.text
    assert "PUBLIC_IN" in raw_json
    assert canary_in not in raw_json
    assert canary_out not in raw_json

    # Submit wrong code and check submission response never leaks hidden test data
    sub_resp = client.post(
        "/api/student/submit",
        headers=headers,
        json={"problem_id": prob_id, "language": "python", "source_code": "print('WRONG')"},
    )
    sub_id = sub_resp.json()["submission_id"]
    process_submission_id(sub_id, llm_callable=lambda _: '{"score":50,"hardcoded":false,"suspicious":false,"verdict":"clean","summary":"ok","issues":[]}')

    detail_resp = client.get(f"/api/student/submissions/{sub_id}", headers=headers)
    assert detail_resp.status_code == 200
    assert canary_in not in detail_resp.text
    assert canary_out not in detail_resp.text

    # Student 2 cannot view Student 1's submission
    student2_token = get_token("student2@example.com", "StudentPass123!")
    other_resp = client.get(f"/api/student/submissions/{sub_id}", headers={"Authorization": f"Bearer {student2_token}"})
    assert other_resp.status_code == 404

# 4. EXECUTION ENGINE VERDICTS IN TWO LANGUAGES (PYTHON & C++)
class DummyTC:
    def __init__(self, idx, inp, out):
        self.order_index = idx
        self.input_data = inp
        self.expected_output = out
        self.points = 10.0

def test_verdicts_python_and_cpp():
    cases = [DummyTC(1, "2 3", "5")]

    # Accepted (Python & C++)
    assert execute_submission("python", "a,b=map(int,input().split());print(a+b)", cases).verdict == "Accepted"
    cpp_ok = "#include <iostream>\nusing namespace std;\nint main(){int a,b;cin>>a>>b;cout<<a+b;return 0;}"
    assert execute_submission("cpp", cpp_ok, cases).verdict == "Accepted"

    # Wrong Answer (Python & C++)
    assert execute_submission("python", "print(999)", cases).verdict == "Wrong Answer"
    cpp_wa = "#include <iostream>\nusing namespace std;\nint main(){cout<<999;return 0;}"
    assert execute_submission("cpp", cpp_wa, cases).verdict == "Wrong Answer"

    # Compilation Error (Python & C++)
    assert execute_submission("python", "def broken(:", cases).verdict == "Compilation Error"
    assert execute_submission("cpp", "int main( { syntax error", cases).verdict == "Compilation Error"

    # Runtime Error (Python & C++)
    assert execute_submission("python", "print(1//0)", cases).verdict == "Runtime Error"
    cpp_re = "#include <iostream>\nint main(){abort();return 0;}"
    assert execute_submission("cpp", cpp_re, cases).verdict == "Runtime Error"

    # Time Limit Exceeded (Python & C++)
    assert execute_submission("python", "while True: pass", cases, time_limit_sec=0.5).verdict == "Time Limit Exceeded"
    cpp_tle = "int main(){while(1){}return 0;}"
    assert execute_submission("cpp", cpp_tle, cases, time_limit_sec=0.5).verdict == "Time Limit Exceeded"

    # Memory Limit Exceeded (Python & C++)
    assert execute_submission("python", "a = 'x' * (200 * 1024 * 1024); print(len(a))", cases, memory_limit_mb=32).verdict == "Memory Limit Exceeded"
    cpp_mle = "#include <vector>\nint main(){std::vector<char> v(150*1024*1024, 1);return v[0];}"
    assert execute_submission("cpp", cpp_mle, cases, memory_limit_mb=32).verdict == "Memory Limit Exceeded"

    # Output Limit Exceeded (Python & C++)
    assert execute_submission("python", "print('A' * 100000)", cases, output_limit_kb=4).verdict == "Output Limit Exceeded"
    cpp_ole = "#include <cstdio>\nint main(){for(int i=0;i<100000;i++)putchar('A');return 0;}"
    assert execute_submission("cpp", cpp_ole, cases, output_limit_kb=4).verdict == "Output Limit Exceeded"

# 5. MALICIOUS CODE SANDBOX ISOLATION TESTS
def test_malicious_code_sandboxing():
    cases = [DummyTC(1, "1", "1")]

    # Infinite loop
    res_loop = execute_submission("python", "while True: pass", cases, time_limit_sec=0.5)
    assert res_loop.verdict == "Time Limit Exceeded"

    # Fork bomb (blocked by --pids-limit 64)
    fork_code = "import os\nwhile True:\n    os.fork()"
    res_fork = execute_submission("python", fork_code, cases, time_limit_sec=1.0)
    assert res_fork.verdict in ("Runtime Error", "Time Limit Exceeded")

    # Memory bomb
    mem_code = "x = [bytearray(10**7) for _ in range(50)]"
    res_mem = execute_submission("python", mem_code, cases, memory_limit_mb=32)
    assert res_mem.verdict in ("Memory Limit Exceeded", "Runtime Error")

    # Huge output
    res_out = execute_submission("python", "print('X' * 200000)", cases, output_limit_kb=4)
    assert res_out.verdict == "Output Limit Exceeded"

    # Reading host / sensitive files (.env or /etc/shadow)
    read_host = "print(open('/app/.env').read())"
    res_file = execute_submission("python", read_host, cases)
    assert res_file.verdict == "Runtime Error"

    # Network access blocked (--network none)
    net_code = "import socket; s=socket.create_connection(('8.8.8.8', 53), timeout=1); print('CONNECTED')"
    res_net = execute_submission("python", net_code, cases)
    assert res_net.verdict == "Runtime Error"

# 6. FULL END-TO-END JOURNEY TEST
def test_full_end_to_end_journey():
    uid = uuid.uuid4().hex[:6]
    admin_tok = get_token("admin@example.com", "AdminPass123!", is_admin=True)
    admin_hdr = {"Authorization": f"Bearer {admin_tok}"}

    # Step 1: Admin creates a judge and a student
    judge_email = f"e2e_judge_{uid}@example.com"
    student_email = f"e2e_student_{uid}@example.com"
    assert client.post("/api/admin/users", headers=admin_hdr, json={
        "email": judge_email, "full_name": "E2E Judge", "password": "Pass123!", "role": "teacher"
    }).status_code == 200
    assert client.post("/api/admin/users", headers=admin_hdr, json={
        "email": student_email, "full_name": "E2E Student", "password": "Pass123!", "role": "student"
    }).status_code == 200

    # Step 2: Judge creates a problem, verifies reference, publishes, and creates a test
    judge_tok = get_token(judge_email, "Pass123!")
    judge_hdr = {"Authorization": f"Bearer {judge_tok}"}
    prob_res = client.post("/api/teacher/problems", headers=judge_hdr, json={
        "slug": f"e2e-prob-{uid}",
        "title": "E2E Square Number",
        "description": "Print N*N",
        "reference_solution": "n=int(input());print(n*n)",
        "test_cases": [
            {"input_data": "4", "expected_output": "16", "is_public": True, "points": 50},
            {"input_data": "9", "expected_output": "81", "is_public": False, "points": 50},
        ]
    })
    assert prob_res.status_code == 200
    prob_id = prob_res.json()["id"]

    assert client.post(f"/api/teacher/problems/{prob_id}/verify-reference", headers=judge_hdr).json()["verified"] is True
    assert client.post(f"/api/teacher/problems/{prob_id}/publish", headers=judge_hdr).status_code == 200

    access_code = f"E2E-{uid}"
    test_res = client.post("/api/teacher/tests", headers=judge_hdr, json={
        "slug": f"e2e-test-{uid}",
        "title": "E2E Final Test",
        "access_code": access_code,
        "problem_ids": [prob_id]
    })
    assert test_res.status_code == 200
    test_id = test_res.json()["id"]

    # Step 3: Student joins test and submits solution
    stud_tok = get_token(student_email, "Pass123!")
    stud_hdr = {"Authorization": f"Bearer {stud_tok}"}
    join_res = client.post("/api/student/tests/join", headers=stud_hdr, json={"access_code": access_code})
    assert join_res.status_code == 200

    sub_res = client.post("/api/student/submit", headers=stud_hdr, json={
        "problem_id": prob_id,
        "test_id": test_id,
        "language": "python",
        "source_code": "n = int(input())\nprint(n * n)\n"
    })
    sub_id = sub_res.json()["submission_id"]
    process_submission_id(sub_id, llm_callable=lambda _: '{"score":100,"hardcoded":false,"suspicious":false,"verdict":"clean","summary":"Optimal","issues":[]}')

    # Step 4: Verdict appears
    verdict_res = client.get(f"/api/student/submissions/{sub_id}", headers=stud_hdr).json()
    assert verdict_res["verdict"] == "Accepted"
    assert verdict_res["final_score"] == 100.0

    # Step 5: Judge releases results
    rel_res = client.post(f"/api/teacher/tests/{test_id}/release-results", headers=judge_hdr)
    assert rel_res.status_code == 200

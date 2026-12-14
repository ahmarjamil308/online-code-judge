import json
from fastapi.testclient import TestClient
from app.main import app
from app.database import SessionLocal
from app.models import Problem, TestCase, User
from app.sandbox import compare_outputs
from app.scoring import calculate_final_score
from app.ai_service import evaluate_with_ai_judge, parse_ai_judge_response

client = TestClient(app)

def test_output_comparison_modes():
    assert compare_outputs("hello  \nworld\n", "hello\nworld", mode="trimmed") is True
    assert compare_outputs("hello  \nworld", "hello\nworld", mode="exact") is False
    assert compare_outputs("1   2\n3", "1 2 3", mode="whitespace_insensitive") is True

def test_scoring_modes_and_fallback():
    # Weighted combination
    assert calculate_final_score(test_score=100.0, ai_score=50.0, test_weight=0.8, ai_weight=0.2) == 90.0
    # Graceful fallback when AI is unavailable (ai_score=None)
    assert calculate_final_score(test_score=75.0, ai_score=None, test_weight=0.8, ai_weight=0.2) == 75.0
    # Teacher override
    assert calculate_final_score(test_score=40.0, ai_score=20.0, override_score=85.0) == 85.0

def test_ai_judge_validation_and_fallback():
    # Mocked LLM returning hardcoded flag
    def mock_hardcoded_llm(prompt: str) -> str:
        assert "HIDDEN_SECRET" not in prompt
        return json.dumps({
            "score": 15,
            "hardcoded": True,
            "suspicious": True,
            "verdict": "hardcoded",
            "summary": "Hardcoded sample outputs detected.",
            "issues": ["Uses if/else for sample inputs"]
        })

    res = evaluate_with_ai_judge(
        problem_title="Test Problem",
        problem_description="Add two numbers",
        language="python",
        source_code="print(3)",
        passed_cases=2,
        total_cases=10,
        exec_verdict="Wrong Answer",
        llm_callable=mock_hardcoded_llm,
    )
    assert res["available"] is True
    assert res["hardcoded"] is True
    assert res["score"] == 15.0

    # Mocked LLM failure -> system still produces safe fallback without crashing
    def failing_llm(prompt: str) -> str:
        raise ConnectionError("LLM API timeout")

    fallback = evaluate_with_ai_judge(
        problem_title="Test Problem",
        problem_description="Add two numbers",
        language="python",
        source_code="print(int(input())+int(input()))",
        passed_cases=10,
        total_cases=10,
        exec_verdict="Accepted",
        llm_callable=failing_llm,
    )
    assert fallback["available"] is False
    assert fallback["score"] is None
    assert fallback["verdict"] == "unavailable"

def test_permission_checks_and_hidden_case_leak():
    # Login as student1
    login_res = client.post("/api/auth/login", json={"email": "student1@example.com", "password": "StudentPass123!"})
    assert login_res.status_code == 200
    st1_token = login_res.json()["access_token"]
    st1_headers = {"Authorization": f"Bearer {st1_token}"}

    # 1. Student cannot reach admin or teacher endpoints
    assert client.get("/api/admin/users", headers=st1_headers).status_code == 403
    assert client.get("/api/teacher/submissions", headers=st1_headers).status_code == 403

    # 2. Student cannot view another student's submission
    db = SessionLocal()
    try:
        st2 = db.query(User).filter(User.email == "student2@example.com").first()
        from app.models import Submission
        other_sub = db.query(Submission).filter(Submission.user_id == st2.id).first()
        if other_sub:
            assert client.get(f"/api/student/submissions/{other_sub.id}", headers=st1_headers).status_code == 404

        # 3. Hidden Test Case Leak Test
        prob = db.query(Problem).filter(Problem.slug == "sum-two-numbers").first()
        hidden_cases = db.query(TestCase).filter(TestCase.problem_id == prob.id, TestCase.is_public == False).all()
        assert len(hidden_cases) >= 8

        # Fetch problem as student and verify NO hidden input/output appears anywhere in JSON response
        prob_resp = client.get(f"/api/student/problems/{prob.id}", headers=st1_headers)
        assert prob_resp.status_code == 200
        raw_json = prob_resp.text
        for hc in hidden_cases:
            assert hc.input_data not in raw_json
            assert hc.expected_output not in raw_json
    finally:
        db.close()

import os
import uuid
import datetime
from typing import List, Optional, Dict
import redis
import docker
from fastapi import FastAPI, Depends, HTTPException
from fastapi.middleware.cors import CORSMiddleware
from fastapi.staticfiles import StaticFiles
from fastapi.responses import FileResponse
from pydantic import BaseModel, EmailStr
from sqlalchemy import create_engine, text
from sqlalchemy.orm import Session

from .database import get_db, DATABASE_URL
from .models import User, Problem, TestCase, Test, Submission
from .auth import hash_password, verify_password, create_access_token, get_current_user, require_roles
from .sandbox import execute_submission
from .ai_service import propose_test_inputs_with_ai
from .scoring import calculate_final_score
from .email_service import (
    send_welcome_email,
    send_verification_email,
    send_password_reset_email,
    send_results_released_email,
)

REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/0")
QUEUE_NAME = "submission_queue"

app = FastAPI(title="Online Code Judge Platform")

app.add_middleware(
    CORSMiddleware,
    allow_origins=["*"],
    allow_credentials=True,
    allow_methods=["*"],
    allow_headers=["*"],
)

class RegisterRequest(BaseModel):
    email: EmailStr
    full_name: str
    password: str

class LoginRequest(BaseModel):
    email: EmailStr
    password: str

class PasswordResetRequest(BaseModel):
    email: EmailStr

class PasswordResetConfirm(BaseModel):
    token: str
    new_password: str

class AdminUserCreate(BaseModel):
    email: EmailStr
    full_name: str
    password: str
    role: str

class AdminUserUpdate(BaseModel):
    full_name: Optional[str] = None
    role: Optional[str] = None
    is_active: Optional[bool] = None

class TestCaseIn(BaseModel):
    input_data: str
    expected_output: str
    is_public: bool = False
    points: float = 10.0

class ProblemCreate(BaseModel):
    slug: str
    title: str
    description: str
    time_limit_sec: float = 2.0
    memory_limit_mb: int = 128
    output_limit_kb: int = 64
    scoring_mode: str = "partial"
    comparison_mode: str = "trimmed"
    test_weight: float = 0.8
    ai_weight: float = 0.2
    starter_code: Dict[str, str] = {}
    reference_solution: str
    reference_language: str = "python"
    test_cases: List[TestCaseIn] = []

class TestCreate(BaseModel):
    slug: str
    title: str
    access_code: str
    duration_minutes: int = 90
    problem_ids: List[int]

class JoinTestRequest(BaseModel):
    access_code: str

class CodeRunRequest(BaseModel):
    problem_id: int
    language: str
    source_code: str

class CodeSubmitRequest(BaseModel):
    problem_id: int
    test_id: Optional[int] = None
    language: str
    source_code: str

class OverrideScoreRequest(BaseModel):
    override_score: float

class AiProposeRequest(BaseModel):
    count: int = 3

@app.get("/health")
def health_check():
    status_map = {"database": "down", "queue": "down", "runner": "down"}
    try:
        engine = create_engine(DATABASE_URL)
        with engine.connect() as conn:
            conn.execute(text("SELECT 1"))
        status_map["database"] = "healthy"
    except Exception as e:
        status_map["database"] = f"error: {str(e)}"

    try:
        r = redis.from_url(REDIS_URL)
        if r.ping():
            status_map["queue"] = "healthy"
    except Exception as e:
        status_map["queue"] = f"error: {str(e)}"

    try:
        client = docker.from_env()
        client.ping()
        status_map["runner"] = "healthy"
    except Exception as e:
        status_map["runner"] = f"error: {str(e)}"

    overall = "healthy" if all(v == "healthy" for v in status_map.values()) else "degraded"
    return {"status": overall, "components": status_map}

@app.post("/api/auth/register")
def register(req: RegisterRequest, db: Session = Depends(get_db)):
    if db.query(User).filter(User.email == req.email).first():
        raise HTTPException(status_code=400, detail="Email already registered")
    token = str(uuid.uuid4())
    user = User(
        email=req.email,
        full_name=req.full_name,
        hashed_password=hash_password(req.password),
        role="student",
        is_active=True,
        is_verified=False,
        verification_token=token,
    )
    db.add(user)
    db.commit()
    send_welcome_email(user.email, user.full_name, "student")
    send_verification_email(user.email, token)
    return {"message": "Registered successfully. Check Mailpit to verify your email.", "verification_token": token}

@app.get("/api/auth/verify")
def verify_email(token: str, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.verification_token == token).first()
    if not user:
        raise HTTPException(status_code=400, detail="Invalid verification token")
    user.is_verified = True
    user.verification_token = None
    db.commit()
    return {"message": "Email verified successfully. You may now log in."}

@app.post("/api/auth/login")
def login(req: LoginRequest, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == req.email).first()
    if not user or not verify_password(req.password, user.hashed_password):
        raise HTTPException(status_code=401, detail="Invalid email or password")
    if not user.is_active:
        raise HTTPException(status_code=403, detail="Account is deactivated")
    if user.role == "admin":
        raise HTTPException(status_code=403, detail="Admins must use the separate Admin login portal")
    token = create_access_token({"sub": user.email, "role": user.role})
    return {"access_token": token, "role": user.role, "full_name": user.full_name, "email": user.email, "id": user.id}

@app.post("/api/auth/admin-login")
def admin_login(req: LoginRequest, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == req.email, User.role == "admin").first()
    if not user or not verify_password(req.password, user.hashed_password):
        raise HTTPException(status_code=401, detail="Invalid admin credentials")
    if not user.is_active:
        raise HTTPException(status_code=403, detail="Admin account is deactivated")
    token = create_access_token({"sub": user.email, "role": "admin"})
    return {"access_token": token, "role": "admin", "full_name": user.full_name, "email": user.email, "id": user.id}

@app.post("/api/auth/password-reset/request")
def request_password_reset(req: PasswordResetRequest, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.email == req.email).first()
    if user:
        token = str(uuid.uuid4())
        user.reset_token = token
        db.commit()
        send_password_reset_email(user.email, token)
        return {"message": "Password reset email sent.", "reset_token": token}
    return {"message": "If the email exists, a reset link was sent."}

@app.post("/api/auth/password-reset/confirm")
def confirm_password_reset(req: PasswordResetConfirm, db: Session = Depends(get_db)):
    user = db.query(User).filter(User.reset_token == req.token).first()
    if not user:
        raise HTTPException(status_code=400, detail="Invalid or expired reset token")
    user.hashed_password = hash_password(req.new_password)
    user.reset_token = None
    db.commit()
    return {"message": "Password updated successfully."}

@app.get("/api/auth/me")
def me(user: User = Depends(get_current_user)):
    return {"id": user.id, "email": user.email, "full_name": user.full_name, "role": user.role, "is_verified": user.is_verified}

@app.get("/api/admin/users")
def admin_list_users(admin: User = Depends(require_roles("admin")), db: Session = Depends(get_db)):
    users = db.query(User).order_by(User.id).all()
    return [
        {"id": u.id, "email": u.email, "full_name": u.full_name, "role": u.role, "is_active": u.is_active, "is_verified": u.is_verified}
        for u in users
    ]

@app.post("/api/admin/users")
def admin_create_user(req: AdminUserCreate, admin: User = Depends(require_roles("admin")), db: Session = Depends(get_db)):
    if req.role not in ("teacher", "student", "admin"):
        raise HTTPException(status_code=400, detail="Invalid role")
    if db.query(User).filter(User.email == req.email).first():
        raise HTTPException(status_code=400, detail="Email already exists")
    u = User(
        email=req.email,
        full_name=req.full_name,
        hashed_password=hash_password(req.password),
        role=req.role,
        is_active=True,
        is_verified=True,
    )
    db.add(u)
    db.commit()
    db.refresh(u)
    send_welcome_email(u.email, u.full_name, u.role, req.password)
    return {"id": u.id, "email": u.email, "full_name": u.full_name, "role": u.role, "is_active": u.is_active}

@app.patch("/api/admin/users/{user_id}")
def admin_update_user(user_id: int, req: AdminUserUpdate, admin: User = Depends(require_roles("admin")), db: Session = Depends(get_db)):
    u = db.query(User).filter(User.id == user_id).first()
    if not u:
        raise HTTPException(status_code=404, detail="User not found")
    if req.full_name is not None:
        u.full_name = req.full_name
    if req.role is not None:
        u.role = req.role
    if req.is_active is not None:
        u.is_active = req.is_active
    db.commit()
    return {"id": u.id, "email": u.email, "full_name": u.full_name, "role": u.role, "is_active": u.is_active}

@app.delete("/api/admin/users/{user_id}")
def admin_delete_user(user_id: int, admin: User = Depends(require_roles("admin")), db: Session = Depends(get_db)):
    u = db.query(User).filter(User.id == user_id).first()
    if not u:
        raise HTTPException(status_code=404, detail="User not found")
    if u.id == admin.id:
        raise HTTPException(status_code=400, detail="Cannot delete yourself")
    db.delete(u)
    db.commit()
    return {"message": "User deleted"}

@app.get("/api/admin/queue-status")
def admin_queue_status(admin: User = Depends(require_roles("admin")), db: Session = Depends(get_db)):
    r = redis.from_url(REDIS_URL)
    queued_redis = r.llen(QUEUE_NAME)
    queued_db = db.query(Submission).filter(Submission.status == "Queued").count()
    running_db = db.query(Submission).filter(Submission.status == "Running").count()
    completed_db = db.query(Submission).filter(Submission.status == "Completed").count()
    return {
        "redis_queue_length": queued_redis,
        "queued": queued_db,
        "running": running_db,
        "completed": completed_db,
        "total_submissions": queued_db + running_db + completed_db,
    }

@app.get("/api/teacher/problems")
def teacher_list_problems(teacher: User = Depends(require_roles("teacher", "admin")), db: Session = Depends(get_db)):
    probs = db.query(Problem).order_by(Problem.id).all()
    return [
        {
            "id": p.id,
            "slug": p.slug,
            "title": p.title,
            "description": p.description,
            "scoring_mode": p.scoring_mode,
            "comparison_mode": p.comparison_mode,
            "test_weight": p.test_weight,
            "ai_weight": p.ai_weight,
            "reference_verified": p.reference_verified,
            "is_published": p.is_published,
            "total_cases": len(p.test_cases),
            "public_cases": sum(1 for tc in p.test_cases if tc.is_public),
            "hidden_cases": sum(1 for tc in p.test_cases if not tc.is_public),
        }
        for p in probs
    ]

@app.post("/api/teacher/problems")
def teacher_create_problem(req: ProblemCreate, teacher: User = Depends(require_roles("teacher", "admin")), db: Session = Depends(get_db)):
    if db.query(Problem).filter(Problem.slug == req.slug).first():
        raise HTTPException(status_code=400, detail="Problem slug already exists")
    starter = req.starter_code or {
        "python": "# Write Python solution\n",
        "cpp": "#include <iostream>\nusing namespace std;\nint main() { return 0; }\n",
        "java": "public class Main { public static void main(String[] args) {} }\n",
    }
    prob = Problem(
        slug=req.slug,
        title=req.title,
        description=req.description,
        time_limit_sec=req.time_limit_sec,
        memory_limit_mb=req.memory_limit_mb,
        output_limit_kb=req.output_limit_kb,
        scoring_mode=req.scoring_mode,
        comparison_mode=req.comparison_mode,
        test_weight=req.test_weight,
        ai_weight=req.ai_weight,
        starter_code=starter,
        reference_solution=req.reference_solution,
        reference_language=req.reference_language,
        reference_verified=False,
        is_published=False,
        created_by=teacher.id,
    )
    db.add(prob)
    db.commit()
    db.refresh(prob)

    for idx, tc in enumerate(req.test_cases):
        db.add(TestCase(
            problem_id=prob.id,
            order_index=idx + 1,
            input_data=tc.input_data,
            expected_output=tc.expected_output,
            is_public=tc.is_public,
            points=tc.points,
        ))
    db.commit()
    return {"id": prob.id, "slug": prob.slug, "title": prob.title, "is_published": prob.is_published}

@app.post("/api/teacher/problems/{problem_id}/verify-reference")
def verify_reference_solution(problem_id: int, teacher: User = Depends(require_roles("teacher", "admin")), db: Session = Depends(get_db)):
    prob = db.query(Problem).filter(Problem.id == problem_id).first()
    if not prob:
        raise HTTPException(status_code=404, detail="Problem not found")
    if not prob.test_cases:
        raise HTTPException(status_code=400, detail="Add at least one test case before verifying reference solution")

    res = execute_submission(
        language=prob.reference_language,
        source_code=prob.reference_solution,
        test_cases=prob.test_cases,
        time_limit_sec=prob.time_limit_sec,
        memory_limit_mb=prob.memory_limit_mb,
        output_limit_kb=prob.output_limit_kb,
        comparison_mode=prob.comparison_mode,
        scoring_mode="all_or_nothing",
    )
    passed = res.verdict == "Accepted"
    prob.reference_verified = passed
    db.commit()
    return {
        "verified": passed,
        "verdict": res.verdict,
        "passed_cases": res.passed_cases,
        "total_cases": res.total_cases,
        "error_detail": res.error_detail,
    }

@app.post("/api/teacher/problems/{problem_id}/publish")
def publish_problem(problem_id: int, teacher: User = Depends(require_roles("teacher", "admin")), db: Session = Depends(get_db)):
    prob = db.query(Problem).filter(Problem.id == problem_id).first()
    if not prob:
        raise HTTPException(status_code=404, detail="Problem not found")
    if not prob.reference_verified:
        raise HTTPException(status_code=400, detail="Reference solution must pass all test cases before publishing")
    prob.is_published = True
    db.commit()
    return {"id": prob.id, "is_published": True}

@app.post("/api/teacher/problems/{problem_id}/ai-propose-cases")
def ai_propose_test_cases(problem_id: int, req: AiProposeRequest, teacher: User = Depends(require_roles("teacher", "admin")), db: Session = Depends(get_db)):
    prob = db.query(Problem).filter(Problem.id == problem_id).first()
    if not prob:
        raise HTTPException(status_code=404, detail="Problem not found")

    proposed_inputs = propose_test_inputs_with_ai(prob.title, prob.description, count=req.count)
    proposals = []

    class DummyCase:
        def __init__(self, idx, inp):
            self.order_index = idx
            self.input_data = inp
            self.expected_output = ""
            self.points = 10.0

    dummy_cases = [DummyCase(i + 1, inp) for i, inp in enumerate(proposed_inputs)]
    res = execute_submission(
        language=prob.reference_language,
        source_code=prob.reference_solution,
        test_cases=dummy_cases,
        time_limit_sec=prob.time_limit_sec,
        memory_limit_mb=prob.memory_limit_mb,
        output_limit_kb=prob.output_limit_kb,
    )
    for inp, cr in zip(proposed_inputs, res.case_results):
        proposals.append({
            "input_data": inp,
            "expected_output": cr.actual_output.strip(),
            "is_public": False,
            "points": 10.0,
        })
    return {"proposals": proposals}

@app.post("/api/teacher/problems/{problem_id}/approve-cases")
def approve_test_cases(problem_id: int, cases: List[TestCaseIn], teacher: User = Depends(require_roles("teacher", "admin")), db: Session = Depends(get_db)):
    prob = db.query(Problem).filter(Problem.id == problem_id).first()
    if not prob:
        raise HTTPException(status_code=404, detail="Problem not found")
    start_idx = len(prob.test_cases) + 1
    for i, tc in enumerate(cases):
        db.add(TestCase(
            problem_id=prob.id,
            order_index=start_idx + i,
            input_data=tc.input_data,
            expected_output=tc.expected_output,
            is_public=tc.is_public,
            points=tc.points,
        ))
    db.commit()
    return {"message": f"Added {len(cases)} approved test cases."}

@app.post("/api/teacher/tests")
def teacher_create_test(req: TestCreate, teacher: User = Depends(require_roles("teacher", "admin")), db: Session = Depends(get_db)):
    if db.query(Test).filter(Test.access_code == req.access_code).first():
        raise HTTPException(status_code=400, detail="Access code already in use")
    probs = db.query(Problem).filter(Problem.id.in_(req.problem_ids)).all()
    if not probs:
        raise HTTPException(status_code=400, detail="At least one valid problem is required")
    now = datetime.datetime.utcnow()
    t = Test(
        slug=req.slug,
        title=req.title,
        access_code=req.access_code,
        start_time=now,
        end_time=now + datetime.timedelta(days=7),
        duration_minutes=req.duration_minutes,
        results_released=False,
        created_by=teacher.id,
        problems=probs,
    )
    db.add(t)
    db.commit()
    db.refresh(t)
    return {"id": t.id, "title": t.title, "access_code": t.access_code}

@app.get("/api/teacher/tests")
def teacher_list_tests(teacher: User = Depends(require_roles("teacher", "admin")), db: Session = Depends(get_db)):
    tests = db.query(Test).all()
    return [
        {"id": t.id, "title": t.title, "access_code": t.access_code, "duration_minutes": t.duration_minutes, "results_released": t.results_released}
        for t in tests
    ]

@app.post("/api/teacher/tests/{test_id}/release-results")
def teacher_release_results(test_id: int, teacher: User = Depends(require_roles("teacher", "admin")), db: Session = Depends(get_db)):
    t = db.query(Test).filter(Test.id == test_id).first()
    if not t:
        raise HTTPException(status_code=404, detail="Test not found")
    t.results_released = True
    db.commit()

    subs = db.query(Submission).filter(Submission.test_id == t.id).all()
    notified = set()
    for s in subs:
        if s.user and s.user.email not in notified:
            send_results_released_email(s.user.email, s.user.full_name, t.title)
            notified.add(s.user.email)
    return {"message": f"Results released for '{t.title}'. Notified {len(notified)} students."}

@app.get("/api/teacher/submissions")
def teacher_list_submissions(teacher: User = Depends(require_roles("teacher", "admin")), db: Session = Depends(get_db)):
    subs = db.query(Submission).order_by(Submission.id.desc()).all()
    return [
        {
            "id": s.id,
            "student_email": s.user.email if s.user else "",
            "student_name": s.user.full_name if s.user else "",
            "problem_title": s.problem.title if s.problem else "",
            "language": s.language,
            "source_code": s.source_code,
            "status": s.status,
            "verdict": s.verdict,
            "passed_cases": s.passed_cases,
            "total_cases": s.total_cases,
            "test_score": s.test_score,
            "ai_score": s.ai_score,
            "ai_feedback": s.ai_feedback,
            "final_score": s.final_score,
            "override_score": s.override_score,
            "created_at": s.created_at.isoformat(),
        }
        for s in subs
    ]

@app.post("/api/teacher/submissions/{sub_id}/rejudge")
def teacher_rejudge(sub_id: int, teacher: User = Depends(require_roles("teacher", "admin")), db: Session = Depends(get_db)):
    sub = db.query(Submission).filter(Submission.id == sub_id).first()
    if not sub:
        raise HTTPException(status_code=404, detail="Submission not found")
    sub.status = "Queued"
    sub.verdict = "Pending"
    db.commit()
    r = redis.from_url(REDIS_URL)
    r.rpush(QUEUE_NAME, str(sub.id))
    return {"message": f"Submission #{sub.id} queued for rejudge."}

@app.post("/api/teacher/submissions/{sub_id}/override")
def teacher_override_score(sub_id: int, req: OverrideScoreRequest, teacher: User = Depends(require_roles("teacher", "admin")), db: Session = Depends(get_db)):
    sub = db.query(Submission).filter(Submission.id == sub_id).first()
    if not sub:
        raise HTTPException(status_code=404, detail="Submission not found")
    sub.override_score = req.override_score
    sub.final_score = calculate_final_score(
        test_score=sub.test_score,
        ai_score=sub.ai_score,
        override_score=req.override_score,
    )
    db.commit()
    return {"id": sub.id, "final_score": sub.final_score, "override_score": sub.override_score}

@app.post("/api/student/tests/join")
def student_join_test(req: JoinTestRequest, student: User = Depends(require_roles("student")), db: Session = Depends(get_db)):
    t = db.query(Test).filter(Test.access_code == req.access_code.strip()).first()
    if not t:
        raise HTTPException(status_code=404, detail="Invalid test access code")
    return {
        "id": t.id,
        "title": t.title,
        "duration_minutes": t.duration_minutes,
        "results_released": t.results_released,
        "problems": [
            {"id": p.id, "slug": p.slug, "title": p.title}
            for p in t.problems
            if p.is_published
        ],
    }

@app.get("/api/student/problems")
def student_list_problems(student: User = Depends(require_roles("student")), db: Session = Depends(get_db)):
    probs = db.query(Problem).filter(Problem.is_published == True).order_by(Problem.id).all()
    return [{"id": p.id, "slug": p.slug, "title": p.title} for p in probs]

@app.get("/api/student/problems/{problem_id}")
def student_get_problem(problem_id: int, student: User = Depends(require_roles("student")), db: Session = Depends(get_db)):
    prob = db.query(Problem).filter(Problem.id == problem_id, Problem.is_published == True).first()
    if not prob:
        raise HTTPException(status_code=404, detail="Problem not found")
    public_cases = [
        {"order_index": tc.order_index, "input_data": tc.input_data, "expected_output": tc.expected_output}
        for tc in sorted(prob.test_cases, key=lambda x: x.order_index)
        if tc.is_public
    ]
    return {
        "id": prob.id,
        "slug": prob.slug,
        "title": prob.title,
        "description": prob.description,
        "time_limit_sec": prob.time_limit_sec,
        "memory_limit_mb": prob.memory_limit_mb,
        "starter_code": prob.starter_code,
        "public_test_cases": public_cases,
    }

@app.post("/api/student/run")
def student_run_public(req: CodeRunRequest, student: User = Depends(require_roles("student")), db: Session = Depends(get_db)):
    prob = db.query(Problem).filter(Problem.id == req.problem_id, Problem.is_published == True).first()
    if not prob:
        raise HTTPException(status_code=404, detail="Problem not found")
    public_cases = [tc for tc in sorted(prob.test_cases, key=lambda x: x.order_index) if tc.is_public]
    res = execute_submission(
        language=req.language,
        source_code=req.source_code,
        test_cases=public_cases,
        time_limit_sec=prob.time_limit_sec,
        memory_limit_mb=prob.memory_limit_mb,
        output_limit_kb=prob.output_limit_kb,
        comparison_mode=prob.comparison_mode,
        scoring_mode=prob.scoring_mode,
    )
    return {
        "verdict": res.verdict,
        "passed_cases": res.passed_cases,
        "total_cases": res.total_cases,
        "error_detail": res.error_detail,
        "results": [
            {
                "order_index": cr.order_index,
                "passed": cr.passed,
                "verdict": cr.verdict,
                "actual_output": cr.actual_output,
                "error_message": cr.error_message,
            }
            for cr in res.case_results
        ],
    }

@app.post("/api/student/submit")
def student_submit_code(req: CodeSubmitRequest, student: User = Depends(require_roles("student")), db: Session = Depends(get_db)):
    prob = db.query(Problem).filter(Problem.id == req.problem_id, Problem.is_published == True).first()
    if not prob:
        raise HTTPException(status_code=404, detail="Problem not found")
    sub = Submission(
        user_id=student.id,
        problem_id=prob.id,
        test_id=req.test_id,
        language=req.language,
        source_code=req.source_code,
        status="Queued",
        verdict="Pending",
        total_cases=len(prob.test_cases),
    )
    db.add(sub)
    db.commit()
    db.refresh(sub)

    r = redis.from_url(REDIS_URL)
    r.rpush(QUEUE_NAME, str(sub.id))
    return {"submission_id": sub.id, "status": sub.status}

@app.get("/api/student/submissions")
def student_my_submissions(student: User = Depends(require_roles("student")), db: Session = Depends(get_db)):
    subs = db.query(Submission).filter(Submission.user_id == student.id).order_by(Submission.id.desc()).all()
    return [
        {
            "id": s.id,
            "problem_id": s.problem_id,
            "problem_title": s.problem.title if s.problem else "",
            "language": s.language,
            "status": s.status,
            "verdict": s.verdict,
            "passed_cases": s.passed_cases,
            "total_cases": s.total_cases,
            "final_score": s.final_score,
            "error_detail": s.error_detail if s.verdict == "Compilation Error" else None,
            "created_at": s.created_at.isoformat(),
        }
        for s in subs
    ]

@app.get("/api/student/submissions/{sub_id}")
def student_get_submission(sub_id: int, student: User = Depends(require_roles("student")), db: Session = Depends(get_db)):
    s = db.query(Submission).filter(Submission.id == sub_id, Submission.user_id == student.id).first()
    if not s:
        raise HTTPException(status_code=404, detail="Submission not found")
    return {
        "id": s.id,
        "problem_id": s.problem_id,
        "language": s.language,
        "source_code": s.source_code,
        "status": s.status,
        "verdict": s.verdict,
        "passed_cases": s.passed_cases,
        "total_cases": s.total_cases,
        "final_score": s.final_score,
        "error_detail": s.error_detail if s.verdict == "Compilation Error" else None,
    }

if os.path.exists("/app/frontend"):
    app.mount("/static", StaticFiles(directory="/app/frontend"), name="static")

@app.get("/")
def serve_ui():
    index_path = "/app/frontend/index.html"
    if os.path.exists(index_path):
        return FileResponse(index_path)
    return {"message": "Online Code Judge API is running"}

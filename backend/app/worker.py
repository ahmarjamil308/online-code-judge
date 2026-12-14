import os
import time
import redis
from .database import SessionLocal
from .models import Submission, Problem, TestCase
from .sandbox import execute_submission
from .ai_service import evaluate_with_ai_judge
from .scoring import calculate_final_score

REDIS_URL = os.getenv("REDIS_URL", "redis://redis:6379/0")
QUEUE_NAME = "submission_queue"

def process_submission_id(submission_id: int, llm_callable=None):
    db = SessionLocal()
    try:
        sub = db.query(Submission).filter(Submission.id == submission_id).first()
        if not sub:
            return
        problem = db.query(Problem).filter(Problem.id == sub.problem_id).first()
        test_cases = (
            db.query(TestCase)
            .filter(TestCase.problem_id == problem.id)
            .order_by(TestCase.order_index)
            .all()
        )

        sub.status = "Running"
        db.commit()

        exec_res = execute_submission(
            language=sub.language,
            source_code=sub.source_code,
            test_cases=test_cases,
            time_limit_sec=problem.time_limit_sec,
            memory_limit_mb=problem.memory_limit_mb,
            output_limit_kb=problem.output_limit_kb,
            comparison_mode=problem.comparison_mode,
            scoring_mode=problem.scoring_mode,
        )

        ai_res = evaluate_with_ai_judge(
            problem_title=problem.title,
            problem_description=problem.description,
            language=sub.language,
            source_code=sub.source_code,
            passed_cases=exec_res.passed_cases,
            total_cases=exec_res.total_cases,
            exec_verdict=exec_res.verdict,
            prompt_version="v2",
            llm_callable=llm_callable,
        )

        final_score = calculate_final_score(
            test_score=exec_res.score,
            ai_score=ai_res.get("score"),
            test_weight=problem.test_weight,
            ai_weight=problem.ai_weight,
            override_score=sub.override_score,
        )

        sub.status = "Completed"
        sub.verdict = exec_res.verdict
        sub.passed_cases = exec_res.passed_cases
        sub.total_cases = exec_res.total_cases
        sub.test_score = exec_res.score
        sub.ai_score = ai_res.get("score")
        sub.ai_feedback = ai_res
        sub.final_score = final_score
        sub.error_detail = exec_res.error_detail
        db.commit()
    except Exception as e:
        db.rollback()
        sub = db.query(Submission).filter(Submission.id == submission_id).first()
        if sub:
            sub.status = "Completed"
            sub.verdict = "Internal Error"
            sub.error_detail = str(e)[:1000]
            db.commit()
    finally:
        db.close()

def run_worker():
    r = redis.from_url(REDIS_URL)
    print("Judge Worker listening on submission_queue...")
    while True:
        item = r.blpop(QUEUE_NAME, timeout=2)
        if item:
            _, sub_id_bytes = item
            try:
                sub_id = int(sub_id_bytes.decode("utf-8"))
                print(f"Processing submission #{sub_id}...")
                process_submission_id(sub_id)
                print(f"Completed submission #{sub_id}.")
            except Exception as e:
                print(f"Worker error: {e}")
        else:
            time.sleep(0.2)

if __name__ == "__main__":
    run_worker()

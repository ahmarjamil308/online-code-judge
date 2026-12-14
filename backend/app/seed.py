import os
import datetime
from passlib.context import CryptContext
from .database import SessionLocal
from .migrate import run_migrations
from .models import User, Problem, TestCase, Test, Submission

pwd_context = CryptContext(schemes=["bcrypt"], deprecated="auto")

PROBLEMS_DATA = [
    ("sum-two-numbers", "1. Sum of Two Numbers", "Read two space-separated integers A and B, and print A + B.",
     "a, b = map(int, input().split())\nprint(a + b)\n",
     [(f"{i} {i*2}", f"{i*3}") for i in range(1, 11)]),
    ("even-or-odd", "2. Even or Odd", "Read an integer N. Print EVEN if N is even, otherwise print ODD.",
     "n = int(input())\nprint('EVEN' if n % 2 == 0 else 'ODD')\n",
     [(str(i), "EVEN" if i % 2 == 0 else "ODD") for i in range(1, 11)]),
    ("factorial", "3. Factorial of N", "Read a non-negative integer N (0 <= N <= 12) and print N!.",
     "import math\nprint(math.factorial(int(input())))\n",
     [(str(i), str(__import__('math').factorial(i))) for i in range(0, 10)]),
    ("reverse-string", "4. Reverse a String", "Read a single word S and print it reversed.",
     "print(input().strip()[::-1])\n",
     [(w, w[::-1]) for w in ["hello", "world", "python", "judge", "docker", "redis", "fastapi", "pytest", "admin", "student"]]),
    ("max-in-array", "5. Maximum Element", "First line contains N. Second line contains N integers. Print the maximum integer.",
     "n = int(input())\narr = list(map(int, input().split()))\nprint(max(arr))\n",
     [(f"3\n{i} {i+5} {i-2}", str(i+5)) for i in range(1, 11)]),
    ("count-vowels", "6. Count Vowels", "Read a lowercase string and print the count of vowels (a, e, i, o, u).",
     "s = input().strip()\nprint(sum(1 for c in s if c in 'aeiou'))\n",
     [(w, str(sum(1 for c in w if c in "aeiou"))) for w in ["apple", "banana", "sky", "education", "queue", "rhythm", "code", "judge", "oracle", "ubuntu"]]),
    ("palindrome-check", "7. Palindrome Check", "Read a string S. Print YES if it is a palindrome, else NO.",
     "s = input().strip()\nprint('YES' if s == s[::-1] else 'NO')\n",
     [(w, "YES" if w == w[::-1] else "NO") for w in ["madam", "hello", "racecar", "world", "level", "python", "noon", "civic", "test", "radar"]]),
    ("fibonacci-nth", "8. Nth Fibonacci Number", "Read N (0 <= N <= 20) and print the Nth Fibonacci number (F0=0, F1=1).",
     "n = int(input())\na, b = 0, 1\nfor _ in range(n):\n    a, b = b, a + b\nprint(a)\n",
     [(str(i), str([0,1,1,2,3,5,8,13,21,34][i])) for i in range(10)]),
    ("prime-check", "9. Prime Number Check", "Read an integer N >= 2. Print PRIME if N is prime, else COMPOSITE.",
     "n = int(input())\nis_p = all(n % d != 0 for d in range(2, int(n**0.5) + 1))\nprint('PRIME' if is_p else 'COMPOSITE')\n",
     [(str(n), "PRIME" if all(n % d != 0 for d in range(2, int(n**0.5)+1)) else "COMPOSITE") for n in [2, 3, 4, 5, 6, 7, 8, 9, 10, 11]]),
    ("sum-of-digits", "10. Sum of Digits", "Read a positive integer N and print the sum of its digits.",
     "print(sum(int(d) for d in input().strip()))\n",
     [(str(n), str(sum(int(d) for d in str(n)))) for n in [12, 99, 123, 456, 789, 1001, 5432, 888, 19, 2026]]),
]

DEFAULT_STARTER = {
    "python": "# Write your Python 3 solution here\n",
    "cpp": "#include <iostream>\nusing namespace std;\n\nint main() {\n    // Write your C++ solution here\n    return 0;\n}\n",
    "java": "import java.util.*;\n\npublic class Main {\n    public static void main(String[] args) {\n        Scanner sc = new Scanner(System.in);\n        // Write your Java solution here\n    }\n}\n",
}

def get_or_create_user(db, email, full_name, password, role):
    user = db.query(User).filter(User.email == email).first()
    if not user:
        user = User(
            email=email,
            full_name=full_name,
            hashed_password=pwd_context.hash(password),
            role=role,
            is_active=True,
            is_verified=True,
        )
        db.add(user)
        db.commit()
        db.refresh(user)
    return user

def run_seed():
    run_migrations()
    db = SessionLocal()
    try:
        # 1. Admin
        admin = get_or_create_user(
            db,
            os.getenv("ADMIN_EMAIL", "admin@example.com"),
            "System Admin",
            os.getenv("ADMIN_PASSWORD", "AdminPass123!"),
            "admin",
        )

        # 2. At least two judges (teachers)
        judge1 = get_or_create_user(
            db,
            os.getenv("TEACHER_EMAIL", "judge1@example.com"),
            "Prof. Tariq Mahmood",
            os.getenv("TEACHER_PASSWORD", "JudgePass123!"),
            "teacher",
        )
        judge2 = get_or_create_user(
            db,
            "judge2@example.com",
            "Dr. Ayesha Khan",
            os.getenv("TEACHER_PASSWORD", "JudgePass123!"),
            "teacher",
        )

        # 3. At least ten students
        students = []
        student_pass = os.getenv("STUDENT_PASSWORD", "StudentPass123!")
        for i in range(1, 11):
            email = os.getenv("STUDENT_EMAIL", "student1@example.com") if i == 1 else f"student{i}@example.com"
            st = get_or_create_user(db, email, f"Student {i}", student_pass, "student")
            students.append(st)

        # 4. At least ten problems (2 public + 8 hidden test cases each)
        created_problems = []
        for slug, title, desc, ref_sol, cases in PROBLEMS_DATA:
            prob = db.query(Problem).filter(Problem.slug == slug).first()
            if not prob:
                prob = Problem(
                    slug=slug,
                    title=title,
                    description=desc,
                    starter_code=DEFAULT_STARTER,
                    reference_solution=ref_sol,
                    reference_language="python",
                    reference_verified=True,
                    is_published=True,
                    created_by=judge1.id,
                )
                db.add(prob)
                db.commit()
                db.refresh(prob)

                for idx, (inp, out) in enumerate(cases):
                    tc = TestCase(
                        problem_id=prob.id,
                        order_index=idx + 1,
                        input_data=inp,
                        expected_output=out,
                        is_public=(idx < 2),  # First 2 public, next 8 hidden
                        points=10.0,
                    )
                    db.add(tc)
                db.commit()
            created_problems.append(prob)

        # 5. One ready-to-use test
        test = db.query(Test).filter(Test.slug == "midterm-coding-test").first()
        if not test:
            now = datetime.datetime.utcnow()
            test = Test(
                slug="midterm-coding-test",
                title="CS-301 Midterm Coding Assessment",
                access_code="CS301-2026",
                start_time=now - datetime.timedelta(hours=1),
                end_time=now + datetime.timedelta(days=7),
                duration_minutes=120,
                results_released=False,
                created_by=judge1.id,
                problems=created_problems[:5],
            )
            db.add(test)
            db.commit()
            db.refresh(test)

        # 6. Sample submissions (idempotent check)
        if db.query(Submission).count() == 0:
            s1 = Submission(
                user_id=students[0].id,
                problem_id=created_problems[0].id,
                test_id=test.id,
                language="python",
                source_code=created_problems[0].reference_solution,
                status="Completed",
                verdict="Accepted",
                passed_cases=10,
                total_cases=10,
                test_score=100.0,
                ai_score=95.0,
                ai_feedback={"verdict": "clean", "hardcoded": False, "summary": "Clean O(1) solution."},
                final_score=99.0,
            )
            s2 = Submission(
                user_id=students[1].id,
                problem_id=created_problems[0].id,
                test_id=test.id,
                language="python",
                source_code="print(0)\n",
                status="Completed",
                verdict="Wrong Answer",
                passed_cases=0,
                total_cases=10,
                test_score=0.0,
                ai_score=20.0,
                ai_feedback={"verdict": "suspicious", "hardcoded": True, "summary": "Outputs constant 0."},
                final_score=4.0,
            )
            db.add_all([s1, s2])
            db.commit()

        print(f"Seed complete! Users: {db.query(User).count()}, Problems: {db.query(Problem).count()}, TestCases: {db.query(TestCase).count()}, Tests: {db.query(Test).count()}, Submissions: {db.query(Submission).count()}")
    finally:
        db.close()

if __name__ == "__main__":
    run_seed()

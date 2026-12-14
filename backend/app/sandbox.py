import base64
import subprocess
import time
from dataclasses import dataclass
from typing import List, Optional

# Pre-built multi-language runner image or lightweight official images
SANDBOX_IMAGES = {
    "python": "python:3.11-slim",
    "cpp": "gcc:13-bookworm",
    "java": "eclipse-temurin:17-jdk-jammy",
}

@dataclass
class CaseResult:
    order_index: int
    passed: bool
    verdict: str
    actual_output: str
    error_message: str = ""
    exec_time_ms: int = 0

@dataclass
class ExecutionSummary:
    verdict: str
    passed_cases: int
    total_cases: int
    score: float
    case_results: List[CaseResult]
    error_detail: str = ""

def compare_outputs(actual: str, expected: str, mode: str = "trimmed") -> bool:
    if mode == "exact":
        return actual == expected
    elif mode == "whitespace_insensitive":
        return actual.split() == expected.split()
    else:  # default: trimmed
        act_lines = [line.rstrip() for line in actual.strip().splitlines()]
        exp_lines = [line.rstrip() for line in expected.strip().splitlines()]
        return act_lines == exp_lines

def ensure_sandbox_images():
    """Pull required images if not already cached locally."""
    for img in set(SANDBOX_IMAGES.values()):
        res = subprocess.run(["docker", "image", "inspect", img], capture_output=True)
        if res.returncode != 0:
            subprocess.run(["docker", "pull", img], check=False)

def _run_in_isolated_container(
    language: str,
    source_code: str,
    stdin_data: str,
    time_limit_sec: float = 2.0,
    memory_limit_mb: int = 128,
    output_limit_kb: int = 64,
    compile_only: bool = False,
) -> tuple[str, str, str]:
    """
    Runs code inside a completely isolated ephemeral Docker container:
    - --network none
    - --user 65534:65534 (nobody)
    - --read-only with /tmp tmpfs
    - --pids-limit 64
    - --memory <limit>m --memory-swap <limit>m
    Returns: (verdict, stdout, stderr)
    """
    image = SANDBOX_IMAGES.get(language)
    if not image:
        return "Internal Error", "", f"Unsupported language: {language}"

    code_b64 = base64.b64encode(source_code.encode("utf-8")).decode("ascii")
    stdin_b64 = base64.b64encode(stdin_data.encode("utf-8")).decode("ascii")
    max_bytes = output_limit_kb * 1024

    if language == "python":
        inner_cmd = (
            f"echo '{code_b64}' | base64 -d > /tmp/main.py && "
            f"echo '{stdin_b64}' | base64 -d > /tmp/in.txt && "
            + ("python3 -m py_compile /tmp/main.py" if compile_only else "python3 -B /tmp/main.py < /tmp/in.txt")
        )
    elif language == "cpp":
        inner_cmd = (
            f"echo '{code_b64}' | base64 -d > /tmp/main.cpp && "
            f"echo '{stdin_b64}' | base64 -d > /tmp/in.txt && "
            "g++ -O2 /tmp/main.cpp -o /tmp/main 2> /tmp/compile_err.txt || { cat /tmp/compile_err.txt >&2; exit 99; }; "
            + ("exit 0" if compile_only else "/tmp/main < /tmp/in.txt")
        )
    elif language == "java":
        inner_cmd = (
            f"echo '{code_b64}' | base64 -d > /tmp/Main.java && "
            f"echo '{stdin_b64}' | base64 -d > /tmp/in.txt && "
            "javac /tmp/Main.java 2> /tmp/compile_err.txt || { cat /tmp/compile_err.txt >&2; exit 99; }; "
            + ("exit 0" if compile_only else "java -Xmx" + str(max(32, memory_limit_mb - 32)) + "m -cp /tmp Main < /tmp/in.txt")
        )
    else:
        return "Internal Error", "", "Unsupported language"

    docker_cmd = [
        "docker", "run", "--rm",
        "--network", "none",
        "--user", "65534:65534",
        "--read-only",
        "--tmpfs", "/tmp:rw,exec,nosuid,size=64m",
        "--pids-limit", "64",
        "--memory", f"{memory_limit_mb}m",
        "--memory-swap", f"{memory_limit_mb}m",
        "--cpus", "1.0",
        "--security-opt", "no-new-privileges",
        image,
        "sh", "-c", inner_cmd,
    ]

    try:
        # Give extra buffer for JVM/g++ startup
        effective_timeout = time_limit_sec + (3.0 if language in ("java", "cpp") else 1.5)
        proc = subprocess.run(
            docker_cmd,
            capture_output=True,
            timeout=effective_timeout,
        )
    except subprocess.TimeoutExpired:
        return "Time Limit Exceeded", "", "Execution timed out."
    except Exception as e:
        return "Internal Error", "", f"Sandbox failure: {str(e)}"

    # Check output limit
    if len(proc.stdout) > max_bytes:
        return "Output Limit Exceeded", proc.stdout[:max_bytes].decode("utf-8", errors="replace"), "Output limit exceeded."

    stdout_str = proc.stdout.decode("utf-8", errors="replace")
    stderr_str = proc.stderr.decode("utf-8", errors="replace")

    if proc.returncode == 0:
        return "OK", stdout_str, stderr_str
    elif proc.returncode == 99 or (language == "python" and "SyntaxError" in stderr_str and compile_only):
        return "Compilation Error", stdout_str, stderr_str[:2000]
    elif proc.returncode == 137 or "MemoryError" in stderr_str or "OutOfMemoryError" in stderr_str or "std::bad_alloc" in stderr_str:
        return "Memory Limit Exceeded", stdout_str, "Memory limit exceeded."
    else:
        # In Python, syntax errors at runtime are reported as Compilation Error if syntax invalid
        if language == "python" and "SyntaxError:" in stderr_str:
            return "Compilation Error", stdout_str, stderr_str[:2000]
        return "Runtime Error", stdout_str, stderr_str[:2000]

def execute_submission(
    language: str,
    source_code: str,
    test_cases: list,
    time_limit_sec: float = 2.0,
    memory_limit_mb: int = 128,
    output_limit_kb: int = 64,
    comparison_mode: str = "trimmed",
    scoring_mode: str = "partial",
) -> ExecutionSummary:
    if language not in SANDBOX_IMAGES:
        return ExecutionSummary("Internal Error", 0, len(test_cases), 0.0, [], f"Unsupported language: {language}")

    # Step 1: Compile check once before running all test cases
    comp_status, _, comp_err = _run_in_isolated_container(
        language=language,
        source_code=source_code,
        stdin_data="",
        time_limit_sec=max(5.0, time_limit_sec),
        memory_limit_mb=max(256, memory_limit_mb),
        output_limit_kb=output_limit_kb,
        compile_only=True,
    )
    if comp_status != "OK":
        verdict = "Compilation Error" if comp_status in ("Compilation Error", "Runtime Error") else comp_status
        return ExecutionSummary(verdict, 0, len(test_cases), 0.0, [], comp_err)

    # Step 2: Run each test case in its own fresh sandbox container
    results: List[CaseResult] = []
    passed_count = 0
    total_points = sum(getattr(tc, "points", 10.0) for tc in test_cases) or 1.0
    earned_points = 0.0
    overall_verdict = "Accepted"
    first_error = ""

    for tc in test_cases:
        t0 = time.time()
        status, stdout_str, stderr_str = _run_in_isolated_container(
            language=language,
            source_code=source_code,
            stdin_data=tc.input_data,
            time_limit_sec=time_limit_sec,
            memory_limit_mb=memory_limit_mb,
            output_limit_kb=output_limit_kb,
            compile_only=False,
        )
        elapsed_ms = int((time.time() - t0) * 1000)

        if status == "OK":
            if compare_outputs(stdout_str, tc.expected_output, comparison_mode):
                passed_count += 1
                earned_points += getattr(tc, "points", 10.0)
                results.append(CaseResult(tc.order_index, True, "Accepted", stdout_str, "", elapsed_ms))
            else:
                if overall_verdict == "Accepted":
                    overall_verdict = "Wrong Answer"
                results.append(CaseResult(tc.order_index, False, "Wrong Answer", stdout_str, "", elapsed_ms))
        else:
            if overall_verdict == "Accepted":
                overall_verdict = status
                first_error = stderr_str
            results.append(CaseResult(tc.order_index, False, status, stdout_str, stderr_str, elapsed_ms))

    total = len(test_cases)
    if scoring_mode == "all_or_nothing":
        score = 100.0 if (total > 0 and passed_count == total) else 0.0
    else:
        score = round((earned_points / total_points) * 100.0, 2) if total > 0 else 0.0

    return ExecutionSummary(
        verdict=overall_verdict,
        passed_cases=passed_count,
        total_cases=total,
        score=score,
        case_results=results,
        error_detail=first_error,
    )

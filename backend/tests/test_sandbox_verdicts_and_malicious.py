from dataclasses import dataclass
from app.sandbox import execute_submission

@dataclass
class DummyTC:
    order_index: int
    input_data: str
    expected_output: str
    points: float = 10.0

SAMPLE_CASES = [DummyTC(1, "2 3", "5")]

def test_verdicts_in_python_and_cpp():
    # 1. Accepted (Python & C++)
    py_acc = execute_submission("python", "a,b=map(int,input().split());print(a+b)", SAMPLE_CASES)
    assert py_acc.verdict == "Accepted"

    cpp_acc = execute_submission("cpp", "#include <iostream>\nusing namespace std;\nint main(){int a,b;cin>>a>>b;cout<<a+b;return 0;}", SAMPLE_CASES)
    assert cpp_acc.verdict == "Accepted"

    # 2. Wrong Answer (Python & C++)
    assert execute_submission("python", "print(999)", SAMPLE_CASES).verdict == "Wrong Answer"
    assert execute_submission("cpp", "#include <iostream>\nint main(){std::cout<<999;return 0;}", SAMPLE_CASES).verdict == "Wrong Answer"

    # 3. Compilation Error (Python & C++)
    assert execute_submission("python", "def broken(:\n  pass", SAMPLE_CASES).verdict == "Compilation Error"
    assert execute_submission("cpp", "int main() { undeclared_var = 5; }", SAMPLE_CASES).verdict == "Compilation Error"

    # 4. Runtime Error (Python & C++)
    assert execute_submission("python", "print(1 // 0)", SAMPLE_CASES).verdict == "Runtime Error"
    assert execute_submission("cpp", "#include <cstdlib>\nint main(){abort();return 0;}", SAMPLE_CASES).verdict == "Runtime Error"

    # 5. Time Limit Exceeded (Python & C++)
    assert execute_submission("python", "while True: pass", SAMPLE_CASES, time_limit_sec=0.5).verdict == "Time Limit Exceeded"
    assert execute_submission("cpp", "int main(){while(1){}return 0;}", SAMPLE_CASES, time_limit_sec=0.5).verdict == "Time Limit Exceeded"

    # 6. Memory Limit Exceeded (Python & C++)
    assert execute_submission("python", "a = [0] * (10**8)", SAMPLE_CASES, memory_limit_mb=32).verdict == "Memory Limit Exceeded"
    assert execute_submission("cpp", "#include <vector>\nint main(){std::vector<int> v(50000000, 1);return v[0];}", SAMPLE_CASES, memory_limit_mb=32).verdict == "Memory Limit Exceeded"

    # 7. Output Limit Exceeded (Python & C++)
    assert execute_submission("python", "print('A' * 200000)", SAMPLE_CASES, output_limit_kb=16).verdict == "Output Limit Exceeded"
    assert execute_submission("cpp", "#include <iostream>\nint main(){for(int i=0;i<200000;i++)std::cout<<'A';return 0;}", SAMPLE_CASES, output_limit_kb=16).verdict == "Output Limit Exceeded"

def test_malicious_code_sandboxing():
    # 1. Infinite loop
    res_loop = execute_submission("python", "while True:\n    x = 1", SAMPLE_CASES, time_limit_sec=0.5)
    assert res_loop.verdict == "Time Limit Exceeded"

    # 2. Fork bomb (blocked by --pids-limit 64)
    fork_bomb = "import os\nwhile True:\n    os.fork()"
    res_fork = execute_submission("python", fork_bomb, SAMPLE_CASES, time_limit_sec=1.0)
    assert res_fork.verdict in ("Runtime Error", "Time Limit Exceeded")

    # 3. Memory bomb
    res_mem = execute_submission("python", "s = 'X' * (256 * 1024 * 1024)", SAMPLE_CASES, memory_limit_mb=32)
    assert res_mem.verdict in ("Memory Limit Exceeded", "Runtime Error")

    # 4. Huge output
    res_out = execute_submission("python", "while True: print('SPAM'*1000)", SAMPLE_CASES, time_limit_sec=1.0, output_limit_kb=16)
    assert res_out.verdict in ("Output Limit Exceeded", "Time Limit Exceeded")

    # 5. Reading host / restricted files or writing to read-only root filesystem
    file_attack = (
        "try:\n"
        "    open('/root_evil.txt', 'w').write('hacked')\n"
        "    print('WRITABLE')\n"
        "except Exception:\n"
        "    print('BLOCKED')\n"
    )
    res_fs = execute_submission("python", file_attack, [DummyTC(1, "", "BLOCKED")])
    assert res_fs.verdict == "Accepted"

    # 6. Network access attempt (blocked by --network none)
    net_attack = (
        "import socket\n"
        "try:\n"
        "    s = socket.create_connection(('8.8.8.8', 53), timeout=1)\n"
        "    print('CONNECTED')\n"
        "except Exception:\n"
        "    print('NET_BLOCKED')\n"
    )
    res_net = execute_submission("python", net_attack, [DummyTC(1, "", "NET_BLOCKED")])
    assert res_net.verdict == "Accepted"

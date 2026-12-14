import json
import os
from pathlib import Path
from typing import Any, Dict, List, Optional
from google import genai
from google.genai import types

PROMPTS_DIR = Path(__file__).resolve().parent.parent / "prompts"

def load_prompt_template(version: str = "v2") -> str:
    path = PROMPTS_DIR / f"judge_{version}.txt"
    if not path.exists():
        path = PROMPTS_DIR / "judge_v2.txt"
    return path.read_text(encoding="utf-8")

def parse_ai_judge_response(raw_text: str) -> Dict[str, Any]:
    cleaned = raw_text.strip()
    if cleaned.startswith("```"):
        lines = cleaned.splitlines()
        cleaned = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:])
    data = json.loads(cleaned)

    score = float(data.get("score", 0.0))
    score = max(0.0, min(100.0, score))
    hardcoded = bool(data.get("hardcoded", False))
    suspicious = bool(data.get("suspicious", False)) or hardcoded
    verdict = str(data.get("verdict", "suspicious" if suspicious else "clean"))
    summary = str(data.get("summary", "No summary provided."))
    issues = data.get("issues", [])
    if not isinstance(issues, list):
        issues = [str(issues)]

    return {
        "score": score,
        "hardcoded": hardcoded,
        "suspicious": suspicious,
        "verdict": verdict,
        "summary": summary,
        "issues": [str(i) for i in issues],
        "available": True,
    }

def evaluate_with_ai_judge(
    problem_title: str,
    problem_description: str,
    language: str,
    source_code: str,
    passed_cases: int,
    total_cases: int,
    exec_verdict: str,
    prompt_version: str = "v2",
    llm_callable: Optional[Any] = None,
) -> Dict[str, Any]:
    template = load_prompt_template(prompt_version)
    prompt = template.format(
        problem_title=problem_title,
        problem_description=problem_description,
        language=language,
        source_code=source_code,
        passed_cases=passed_cases,
        total_cases=total_cases,
        exec_verdict=exec_verdict,
    )

    try:
        if llm_callable is not None:
            raw_text = llm_callable(prompt)
        else:
            api_key = os.getenv("GEMINI_API_KEY", "")
            if not api_key or api_key == "your_api_key_here":
                raise RuntimeError("GEMINI_API_KEY not configured")
            model_name = os.getenv("AI_MODEL", "gemini-2.5-flash")
            client = genai.Client(api_key=api_key)
            resp = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.1,
                ),
            )
            raw_text = resp.text

        parsed = parse_ai_judge_response(raw_text)
        parsed["prompt_version"] = prompt_version
        return parsed
    except Exception as e:
        return {
            "score": None,
            "hardcoded": False,
            "suspicious": False,
            "verdict": "unavailable",
            "summary": f"AI Judge unavailable ({str(e)[:120]}). Scored using test cases only.",
            "issues": [],
            "available": False,
            "prompt_version": prompt_version,
        }

def propose_test_inputs_with_ai(
    problem_title: str,
    problem_description: str,
    count: int = 3,
    llm_callable: Optional[Any] = None,
) -> List[str]:
    prompt = (
        f"Generate {count} diverse edge-case stdin inputs for the following coding problem.\n"
        f"Return ONLY a JSON array of strings (each string is one raw stdin input).\n\n"
        f"Problem: {problem_title}\nDescription: {problem_description}"
    )
    try:
        if llm_callable is not None:
            raw_text = llm_callable(prompt)
        else:
            api_key = os.getenv("GEMINI_API_KEY", "")
            if not api_key or api_key == "your_api_key_here":
                raise RuntimeError("GEMINI_API_KEY not configured")
            model_name = os.getenv("AI_MODEL", "gemini-2.5-flash")
            client = genai.Client(api_key=api_key)
            resp = client.models.generate_content(
                model=model_name,
                contents=prompt,
                config=types.GenerateContentConfig(
                    response_mime_type="application/json",
                    temperature=0.4,
                ),
            )
            raw_text = resp.text

        cleaned = raw_text.strip()
        if cleaned.startswith("```"):
            lines = cleaned.splitlines()
            cleaned = "\n".join(lines[1:-1] if lines[-1].strip() == "```" else lines[1:])
        items = json.loads(cleaned)
        if isinstance(items, list):
            return [str(x) for x in items[:count]]
    except Exception:
        pass
    return ["0", "1", "42"][:count]

from typing import Optional

def calculate_final_score(
    test_score: float,
    ai_score: Optional[float],
    test_weight: float = 0.8,
    ai_weight: float = 0.2,
    override_score: Optional[float] = None,
) -> float:
    if override_score is not None:
        return round(float(override_score), 2)
    if ai_score is None:
        return round(float(test_score), 2)
    total_w = (test_weight + ai_weight) or 1.0
    combined = ((test_score * test_weight) + (ai_score * ai_weight)) / total_w
    return round(combined, 2)

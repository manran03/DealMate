"""All ranking maths. Pure functions, so every score can be explained and tested."""
import math
from datetime import date

SOURCE_WEIGHT = {"ticket": 1.0, "status": 3.0, "note": 3.0, "news": 2.0}
SIGNAL_WEIGHT = {"programme": 0.9, "leadership change": 0.8, "regulatory": 0.9, "acquisition": 0.8, "results": 0.5, "news": 0.5}
MIN_PEERS = 3  # below this, "similar clients" could identify someone


def days_between(then: str, today: date) -> int:
    return (today - date.fromisoformat(then[:10])).days


def signal_strength(evidence: list[dict], today: date) -> float:
    """More sources, richer sources and newer sources raise the score, with diminishing returns."""
    total = sum(SOURCE_WEIGHT.get(e["kind"], 1.0) * (1.0 if days_between(e["date"], today) <= 90 else 0.6) for e in evidence)
    return round(1 - math.exp(-total / 10), 3)


def fit(same_industry_case: bool, any_case: bool, peer_share: float | None) -> float:
    base = 0.6 + (0.2 if same_industry_case else 0.1 if any_case else 0)
    return round(min(1.0, base + 0.2 * (peer_share or 0)), 3)


def timing(sow_end: str | None, today: date) -> float:
    if not sow_end:
        return 0.5
    left = -days_between(sow_end, today)
    if left < 0:
        return 0.5
    return 1.0 if left <= 90 else 0.8 if left <= 180 else 0.6 if left <= 365 else 0.5


def opportunity_score(signal: float, fit_: float, timing_: float) -> int:
    return round(100 * signal * fit_ * timing_)


def recency(day: str, today: date) -> float:
    return round(math.exp(-max(0, days_between(day, today)) / 60), 3)


def prospect_strength(signals: list[dict], today: date) -> tuple[float, float]:
    """Returns (strength, recency of the newest signal). Several signals add up without passing 1."""
    miss = 1.0
    for s in signals:
        miss *= 1 - SIGNAL_WEIGHT.get(s["type"], 0.5)
    return round(1 - miss, 3), max((recency(s["date"], today) for s in signals), default=0.0)


def similarity(same_industry_wins: int, other_wins: int) -> float:
    """How closely a lead resembles past wins that solved the same problem."""
    return round(1 - 0.6 * 0.5 ** (same_industry_wins + 0.5 * other_wins), 3)

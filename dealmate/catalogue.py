import json
from functools import cache

from . import config


@cache
def load(name: str) -> list[dict]:
    return json.loads((config.DATA / "catalogue" / f"{name}.json").read_text("utf-8"))


def pain_ids() -> set[str]:
    return {p["id"] for p in load("pain_points")}


def pain_list() -> list[dict]:
    """Keywords go along as signs, so the model knows e.g. that missing lineage is a data quality problem."""
    return [{"id": p["id"], "name": p["name"], "signs": p["keywords"]} for p in load("pain_points")]

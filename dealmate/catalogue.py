import json
from functools import cache

from . import config


@cache
def load(name: str) -> list[dict]:
    return json.loads((config.DATA / "catalogue" / f"{name}.json").read_text("utf-8"))


def pain_ids() -> set[str]:
    return {p["id"] for p in load("pain_points")}


def pain_list() -> list[dict]:
    return [{"id": p["id"], "name": p["name"]} for p in load("pain_points")]

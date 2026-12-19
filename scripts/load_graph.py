"""Regenerates the synthetic data for today, tags it and loads it into the graph. Resets deals, drafts and leads."""
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path[:0] = [str(ROOT), str(ROOT / "scripts")]

import generate_data  # noqa: E402
from dealmate import catalogue, config, extract, graph  # noqa: E402
from dealmate.market import scan  # noqa: E402


def main() -> int:
    generate_data.main()
    data = {p.stem: json.loads(p.read_text("utf-8")) for p in (config.DATA / "clients").glob("*.json")}
    tags, methods = extract.tag_sources(data["sources"])
    print(f"{len(tags)} problems tagged using: {', '.join(sorted(methods))}")
    try:
        graph.load_all({n: catalogue.load(n) for n in ("pain_points", "offerings", "case_studies")}, data, tags)
        print("Graph loaded.")
        print("Saved market scan restored." if scan.restore() else "No saved market scan yet.")
    except graph.GraphDown:
        print("Cannot open the database. Stop the DealMate app first, then run this again.")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())

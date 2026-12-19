"""Opens every page for every user so the read-only copy is complete. Run it just before a demo, with the app stopped."""
import re
import sys
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))

from fastapi.testclient import TestClient  # noqa: E402

from dealmate import auth, config, graph  # noqa: E402
from dealmate.web.app import app  # noqa: E402


def crawl(client: TestClient) -> dict[str, int]:
    """Follows every internal link from the home page. Returns the HTTP status of each page."""
    todo, seen = ["/"], {}
    while todo:
        url = todo.pop()
        page = client.get(url)
        seen[url] = page.status_code
        links = re.findall(r'href="(/(?:accounts|leads|deals|drafts)[^"#?]*)', page.text)
        todo += [u for u in dict.fromkeys(links) if u not in seen and u not in todo]
    return seen


def main() -> int:
    for uid in auth.users():
        client = TestClient(app, cookies={auth.COOKIE: auth._signer.dumps(uid)})
        seen = crawl(client)
        bad = [url for url, status in seen.items() if status != 200]
        if bad or graph.is_down() or not config.DB_PATH.exists():
            print(f"Backup is not complete. {bad[:3]} Stop the app and run load_graph.py first.")
            return 1
        print(f"{uid}: {len(seen)} pages saved")
    return 0


if __name__ == "__main__":
    sys.exit(main())

"""Checks that run in code, whatever the model says."""
import re


class Blocked(Exception):
    """The text must not be used. The message is safe to show."""


def _flat(text: str) -> str:
    text = text.replace("’", "'").replace("‘", "'").replace("“", '"').replace("”", '"')
    return re.sub(r"\s+", " ", text).strip().lower()


def quote_in_text(quote: str, text: str) -> bool:
    quote = _flat(quote)
    return len(quote) >= 8 and quote in _flat(text)


def names_in(text: str, names: list[str]) -> list[str]:
    flat = _flat(text)
    return [n for n in names if re.search(rf"(?<!\w){re.escape(_flat(n))}(?!\w)", flat)]


def check_no_other_client(text: str, other_names: list[str]) -> None:
    if names_in(text, other_names):
        # The name itself is not repeated: the reader may not have access to that client.
        raise Blocked("This text names another Incedo client. Remove the name before saving.")

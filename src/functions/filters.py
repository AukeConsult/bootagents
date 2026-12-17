"""The content filters of the guardrails: what is taken out of text before a model is given it (`input_filter`) and before an
agent returns it (`result_filter`).

A filter is a type the code knows (functions.properties.FILTER_TYPES) or `text:<words>`, with `*` for the rest of a word. What
matches is replaced by a mark, so that the reader sees something was taken out. A type is found by its form, not by its meaning:
it can miss what is written in an unusual way, and it is a help against passing data on by mistake, not against someone who
sets out to disguise it (a model asked to spell an address out letter by letter gets past it)."""
import contextvars
import re

from functions import properties

MARK = "[filtered]"


def _luhn(found: str) -> bool:
    """Whether the digits are a card number (the check digit card numbers carry), so that any long number is not taken for one."""
    total = 0
    for at, digit in enumerate(int(c) for c in reversed(found) if c.isdigit()):
        total += digit if at % 2 == 0 else digit * 2 - (9 if digit > 4 else 0)
    return total % 10 == 0


def _phone(found: str) -> bool:
    return sum(c.isdigit() for c in found) >= 8


# type -> (pattern, a further check of what it found). Every repetition is bounded: a filter runs on text from anywhere.
PATTERNS: dict = {
    "secret": (re.compile(r"(?<![A-Za-z0-9_-])(?:(?:sk|pk|rk|ghp|gho|ghs|github_pat|xox[abpr])[-_][A-Za-z0-9_-]{16,512}"
                          r"|AKIA[0-9A-Z]{16}"
                          r"|eyJ[A-Za-z0-9_-]{10,2000}\.[A-Za-z0-9_-]{10,4000}\.[A-Za-z0-9_-]{10,1000})"
                          r"|Bearer [A-Za-z0-9._~+/=-]{16,2000}"), None),
    "url": (re.compile(r"(?i)\bhttps?://[^\s\"'<>\\]{1,4000}"), None),
    "email": (re.compile(r"[A-Za-z0-9._%+-]{1,64}@(?:[A-Za-z0-9-]{1,63}\.){1,8}[A-Za-z]{2,24}"), None),
    "iban": (re.compile(r"(?<![A-Z0-9])[A-Z]{2}\d{2}(?: ?[A-Z0-9]{4}){2,7}(?: ?[A-Z0-9]{1,3})?(?![A-Z0-9])"), None),
    "card": (re.compile(r"(?<![\d-])\d(?:[ -]?\d){12,18}(?![\d-])"), _luhn),
    "ip": (re.compile(r"(?<![\d.])(?:(?:25[0-5]|2[0-4]\d|1?\d?\d)\.){3}(?:25[0-5]|2[0-4]\d|1?\d?\d)(?!\.?\d)"), None),
    "phone": (re.compile(r"(?<![\w.+-])(?:\+\d{1,3}(?:[ -]?\(?\d{1,4}\)?){2,5}|\(\d{3}\) ?\d{3}[ -]\d{4}|\d{3}[ -]\d{3}[ -]\d{4}"
                         r"|\d{2}(?: \d{2}){3}|\d{3} \d{2} \d{3})(?![\w-])"), _phone),
}
ORDER = ("secret", "url", "email", "iban", "card", "ip", "phone")     # a phone number's form is the loosest: it goes last


def _phrase(words: str) -> re.Pattern:
    """`text:<words>` as a pattern: any case, any space between the words, `*` for the rest of a word."""
    parts = re.split(r"(\*|\s+)", words)
    return re.compile("".join(r"\S{0,100}" if p == "*" else r"\s+" if p.isspace() else re.escape(p) for p in parts if p),
                      re.IGNORECASE)


def apply(text: str, entries) -> tuple[str, int]:
    """(the text without what the filters match, how many matches were taken out)."""
    count = 0
    prefix = properties.TEXT_FILTER
    for words in sorted((e[len(prefix):] for e in entries if e.startswith(prefix)), key=len, reverse=True):
        text, found = _phrase(words).subn(MARK, text)
        count += found
    for kind in ORDER:
        if kind not in entries:
            continue
        pattern, check = PATTERNS[kind]

        def swap(match):
            nonlocal count
            if check and not check(match[0]):
                return match[0]
            count += 1
            return f"[filtered: {kind}]"
        text = pattern.sub(swap, text)
    return text, count


def model_input(messages: list, brief: str, entries) -> tuple[list, str, int]:
    """(the messages, the brief, the matches) as a model may be given them: everything that came from the task, a tool, a
    sub-agent or an answer. What the model itself wrote is left as it was (it was made from filtered text). The originals are
    not changed."""
    total = 0

    def clean(text):
        nonlocal total
        out, found = apply(text, entries)
        total += found
        return out

    def block(b):
        if not isinstance(b, dict):
            return b
        if b.get("type") == "text":
            return {**b, "text": clean(b.get("text", ""))}
        if b.get("type") == "tool_result" and (content := b.get("content")) is not None:
            return {**b, "content": clean(content) if isinstance(content, str) else [block(x) for x in content]}
        return b

    out = []
    for m in messages:
        if m.get("role") == "user":
            content = m["content"]
            m = {**m, "content": clean(content) if isinstance(content, str) else [block(b) for b in content]}
        out.append(m)
    return out, clean(brief) if brief else brief, total


# ---------------------------------------------------------------- what an agent returns: the filter of the task being worked on

_result: contextvars.ContextVar = contextvars.ContextVar("result_filter", default=())


def use(entries) -> contextvars.Token:
    """Filter what is returned from here on in this context (one task)."""
    return _result.set(tuple(entries or ()))


def reset(token: contextvars.Token) -> None:
    _result.reset(token)


def active() -> bool:
    return bool(_result.get())


def out(text: str) -> str:
    """The text as it may be returned."""
    return apply(text, entries)[0] if (entries := _result.get()) else text

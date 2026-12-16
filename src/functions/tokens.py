"""Token counting. Every model call is counted, every answer reports what it cost, and what sub-agents spent comes back up.

  Tokens       input and output tokens and the number of model calls, with `+`.
  Ledger       Tokens by agent role: an agent adds its own calls under its role, and merges in what each sub-agent
               reported, so the final result of a task carries the cost of the whole tree, and by_role says who spent it.
  to_dict/from_dict   the form that travels: A2A artifact (success) or status message (failure) metadata under KEY, and the
               `tokens` field of a result step in the page's session.

A live call is counted from the API's own usage numbers (input includes the cache-written and cache-read tokens, which are
billed too; `cache_read` and `cache_write` say how many of them: a read costs a tenth of a normal input token, a write a quarter more). The offline stand-in has no tokenizer, so it counts about one token per four characters and marks the totals
`estimated`; that mark survives every merge, so a total that includes an estimate says so.
Only an agent that calls a model has tokens: a plain agent reports zero calls."""
from dataclasses import dataclass

KEY = "tokens"                      # the metadata key the totals travel under


def estimate(text) -> int:
    """About how many tokens a text is (one per four characters), for the offline stand-in."""
    return max(1, len(str(text)) // 4)


@dataclass
class Tokens:
    input: int = 0
    output: int = 0
    calls: int = 0
    estimated: bool = False
    cache_read: int = 0             # of `input`: read from the prompt cache (billed at a tenth)
    cache_write: int = 0            # of `input`: written to it (billed at a quarter more)

    @property
    def total(self) -> int:
        return self.input + self.output

    def __add__(self, other: "Tokens") -> "Tokens":
        return Tokens(self.input + other.input, self.output + other.output, self.calls + other.calls,
                      self.estimated or other.estimated, self.cache_read + other.cache_read, self.cache_write + other.cache_write)

    def to_dict(self) -> dict:
        d = {"input": self.input, "output": self.output, "total": self.total, "calls": self.calls}
        if self.estimated: d["estimated"] = True
        if self.cache_read: d["cache_read"] = self.cache_read
        if self.cache_write: d["cache_write"] = self.cache_write
        return d

    @classmethod
    def from_dict(cls, d) -> "Tokens":
        """Tolerant: what arrives from another process is only trusted as far as it is a non-negative number."""
        if not isinstance(d, dict): return cls()
        def n(k):                                               # (A2A metadata is a protobuf Struct: its numbers come back as floats)
            v = d.get(k)
            return int(v) if isinstance(v, (int, float)) and not isinstance(v, bool) and v >= 0 and v == int(v) else 0
        return cls(n("input"), n("output"), n("calls"), d.get("estimated") is True, n("cache_read"), n("cache_write"))


class Ledger:
    """Tokens by role, for one task and everything below it."""

    def __init__(self):
        self.by_role: dict[str, Tokens] = {}

    def add(self, role: str, tokens: Tokens) -> None:
        if not (tokens.calls or tokens.total): return             # a role that spent nothing (a plain agent) is not listed
        self.by_role[role] = self.by_role.get(role, Tokens()) + tokens

    def merge(self, other) -> None:
        """Take in what a sub-agent reported (its to_dict() form, or a Ledger)."""
        if isinstance(other, Ledger):
            other = other.to_dict()
        if not isinstance(other, dict): return
        roles = other.get("by_role")
        if isinstance(roles, dict) and roles:
            for role, t in roles.items(): self.add(str(role)[:64], Tokens.from_dict(t))
        else:                                                                    # totals only: keep them under one name
            t = Tokens.from_dict(other)
            if t.calls or t.total: self.add("sub-agents", t)

    @property
    def total(self) -> Tokens:
        out = Tokens()
        for t in self.by_role.values(): out = out + t
        return out

    def to_dict(self) -> dict:
        return {**self.total.to_dict(), "by_role": {r: t.to_dict() for r, t in sorted(self.by_role.items())}}


def lines(d) -> list[str]:
    """The totals and then one line per role, as Markdown list items (for the session); empty if no model was called."""
    first = describe(d)
    if not first: return []
    roles = d.get("by_role") if isinstance(d, dict) and isinstance(d.get("by_role"), dict) else {}
    return [f"- **Total:** {first}"] + [f"- {role}: {Tokens.from_dict(t).total:,} (in {Tokens.from_dict(t).input:,}, "
                                         f"out {Tokens.from_dict(t).output:,}, {Tokens.from_dict(t).calls} call"
                                         f"{'s' if Tokens.from_dict(t).calls != 1 else ''})" for role, t in roles.items()]


def describe(d) -> str:
    """One line for a person: '1,234 tokens (in 900, out 334) in 5 model calls, estimated'. Empty if no model was called."""
    t = Tokens.from_dict(d)
    if not t.calls and not t.total: return ""
    return (f"{t.total:,} tokens (in {t.input:,}, out {t.output:,}) in {t.calls} model call{'s' if t.calls != 1 else ''}"
            + (f", {t.cache_read:,} of the input read from the cache" if t.cache_read else "") + (", estimated" if t.estimated else ""))

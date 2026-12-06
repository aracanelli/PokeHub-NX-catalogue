"""Version ordering, mirroring core/src/version.cpp. Ordering is only claimed when certain (None = uncertain)."""
from __future__ import annotations

import re

_WORDS = {"dev": -50, "nightly": -50, "snapshot": -50, "alpha": -40, "a": -40, "beta": -30, "b": -30,
          "pre": -25, "preview": -25, "rc": -20, "release": 0, "final": 0, "stable": 0, "full": 0,
          "hotfix": 10, "hf": 10, "patch": 10, "fix": 10, "p": 10}


def tokenize(v: str) -> list:
    """'v2.1.0-beta3' -> [2, 1, 0, 'beta', 3]"""
    s = v.lower().lstrip()
    if s.startswith("version"):
        s = s[7:]
    elif s.startswith("ver"):
        s = s[3:]
    s = s.lstrip(". ")
    if len(s) > 1 and s[0] == "v" and s[1].isdigit():
        s = s[1:]
    return [int(t) if t.isdigit() else t for t in re.findall(r"\d+|[a-z]+", s)]


def _rank(w: str):
    return _WORDS.get(w)  # None = unknown word


def is_prerelease(v: str) -> bool:
    return any(isinstance(t, str) and ((_rank(t) or 0) < 0 or t == "demo") for t in tokenize(v))


def compare(a: str, b: str, history: list[str] | None = None):
    """1 if a newer, -1 if older, 0 equal, None if the order cannot be determined."""
    if a == b:
        return 0
    if history and a in history and b in history:  # newest first
        return 1 if history.index(a) < history.index(b) else -1
    ta, tb = tokenize(a), tokenize(b)
    if not ta or not tb or not isinstance(ta[0], int) or not isinstance(tb[0], int):
        return None
    for i in range(max(len(ta), len(tb))):
        ea, eb = i >= len(ta), i >= len(tb)
        if ea or eb:
            rest = tb[i] if ea else ta[i]
            sign = -1 if ea else 1
            if isinstance(rest, int):
                return sign
            r = _rank(rest)
            if r is None:
                return None
            if r < 0:
                return -sign
            if r > 0:
                return sign
            continue
        x, y = ta[i], tb[i]
        if isinstance(x, int) and isinstance(y, int):
            if x != y:
                return -1 if x < y else 1
            continue
        if isinstance(x, int) != isinstance(y, int):
            w = y if isinstance(x, int) else x
            r = _rank(w)
            if r is None:
                return None
            if r < 0:
                return 1 if isinstance(x, int) else -1
            return None
        if x == y:
            continue
        rx, ry = _rank(x), _rank(y)
        if rx is None or ry is None:
            return None
        if rx != ry:
            return -1 if rx < ry else 1
    return 0


def order_versions(versions: list[dict]) -> list[dict]:
    """Newest first. Re-sorts only if EVERY pair is comparable and unambiguous; otherwise keeps the given order."""
    names = [v["version"] for v in versions]
    n = len(names)
    cmp = [[compare(names[i], names[j]) for j in range(n)] for i in range(n)]
    if any(cmp[i][j] is None or cmp[i][j] == 0 for i in range(n) for j in range(n) if i != j):
        return list(versions)
    ranked = sorted(range(n), key=lambda i: sum(1 for j in range(n) if j != i and cmp[i][j] > 0), reverse=True)
    return [versions[i] for i in ranked]


def ordering_warnings(versions: list[dict]) -> list[str]:
    """Adjacent pairs whose declared order contradicts a certain comparison."""
    out = []
    for a, b in zip(versions, versions[1:]):
        if compare(a["version"], b["version"]) == -1:
            out.append(f"{a['version']} listed before newer {b['version']}")
    return out


def update_available(versions: list[dict], installed: str):
    """True/False when certain, None when uncertain. Never claims an update on uncertain ordering."""
    stable = [v["version"] for v in versions if v.get("channel", "stable") == "stable"]
    names = [v["version"] for v in versions]
    if not stable:
        return None
    latest = stable[0]
    if installed == latest:
        return False
    if installed in names:  # history order is authoritative
        return names.index(latest) < names.index(installed)
    c = compare(latest, installed, names)
    return None if c is None else c > 0

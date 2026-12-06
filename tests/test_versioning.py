import pytest

from pokehub_catalogue.versioning import compare, is_prerelease, order_versions, ordering_warnings, update_available


@pytest.mark.parametrize("a,b,r", [
    ("1.2", "1.10", -1), ("v2.0", "2.0", 0), ("4.1", "4.0", 1), ("1.2", "1.2.1", -1),
    ("1.2-beta", "1.2", -1), ("2.0rc1", "2.0", -1), ("1.0 hotfix", "1.0", 1),
    ("Redux", "1.0", None), ("1.0-foo", "1.0", None), ("unknown", "1.0", None), ("1.0", "1.0.0", -1),
])
def test_compare(a, b, r):
    assert compare(a, b) == r


def test_history_wins():
    assert compare("Remastered", "Original", ["Remastered", "Original"]) == 1


def test_prerelease():
    assert is_prerelease("1.0-beta2") and is_prerelease("demo") and not is_prerelease("1.0")


def V(n, ch="stable"):
    return {"version": n, "channel": ch}


def test_order_sorts_only_when_certain():
    assert [v["version"] for v in order_versions([V("1.0"), V("1.1"), V("2.0")])] == ["2.0", "1.1", "1.0"]
    uncertain = [V("Redux"), V("1.0"), V("Final Cut")]
    assert order_versions(uncertain) == uncertain          # untouched


def test_ordering_warnings():
    assert ordering_warnings([V("1.0"), V("1.1")]) and not ordering_warnings([V("1.1"), V("1.0")])


def test_update_available_never_guesses():
    vs = [V("4.1"), V("4.0"), V("3.1")]
    assert update_available(vs, "4.1") is False
    assert update_available(vs, "4.0") is True          # listed order is authoritative
    assert update_available(vs, "5.0") is False         # installed newer than latest
    assert update_available([V("unknown")], "1.0") is None
    assert update_available([V("Redux"), V("Classic")], "Weird build") is None
    assert update_available([V("2.0", "prerelease")], "1.0") is None   # no stable version

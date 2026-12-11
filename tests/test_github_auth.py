import urllib.request

from conftest import make_http


def test_actions_token_is_used_only_for_the_official_github_api(monkeypatch):
    monkeypatch.setenv("GITHUB_TOKEN", "synthetic-test-token")
    api = "https://api.github.com/repos/creator/test/releases"
    other = "https://creator.example/patch.bps"
    http = make_http({api: (200, "[]"), other: (200, "patch")})
    http.get(api)
    http.get(other)
    for url, headers in http.net.calls:
        if url.startswith("https://api.github.com/"):
            assert headers.get("Authorization") == "Bearer synthetic-test-token"
        else:
            assert "Authorization" not in headers


def test_cross_origin_redirect_does_not_forward_authorization():
    from pokehub_catalogue.http import SafeRedirect
    request = urllib.request.Request("https://api.github.com/test", headers={"Authorization": "Bearer synthetic-test-token"})
    redirected = SafeRedirect().redirect_request(request, None, 302, "Found", {}, "https://other.example/test")
    assert redirected.get_header("Authorization") is None

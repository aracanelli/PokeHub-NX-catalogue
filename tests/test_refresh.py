from datetime import date, timedelta

from pokehub_catalogue.providers import FetchContext


def test_daily_sweep_refreshes_every_page_even_with_new_pages():
    urls = [f"https://test.example/{i:03}" for i in range(100)]
    seen = set()
    for day in range(20):
        ctx = FetchContext(http=None, max_pages=10, today=date(2026, 12, 1) + timedelta(days=day))
        selected = ctx.refresh_urls(urls, urls[:30])
        assert len(selected) == len(set(selected)) == 10
        seen.update(selected)
    assert seen == set(urls)


def test_refresh_empty_or_zero_budget():
    ctx = FetchContext(http=None, max_pages=0)
    assert ctx.refresh_urls(["x"], ["x"]) == []
    assert ctx.refresh_urls([], []) == []

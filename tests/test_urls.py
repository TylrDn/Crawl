import pytest

from crawl.urls import hamming, normalize_url, simhash


@pytest.mark.parametrize(
    "raw,expected",
    [
        ("HTTPS://GitHub.com:443/Owner/Repo#readme", "https://github.com/Owner/Repo"),
        ("http://example.com:80", "http://example.com/"),
        ("http://example.com:8080/a", "http://example.com:8080/a"),
        ("https://example.com/a/./b/../c", "https://example.com/a/c"),
        ("https://example.com/?b=2&a=1", "https://example.com/?a=1&b=2"),
        ("https://example.com/%7euser/%2f", "https://example.com/~user/%2F"),
        ("https://user:pw@example.com/", "https://example.com/"),
        ("https://example.com./x", "https://example.com/x"),
        ("https://bücher.example/", "https://xn--bcher-kva.example/"),
    ],
)
def test_normalize(raw, expected):
    assert normalize_url(raw) == expected


def test_normalize_is_idempotent():
    once = normalize_url("HTTP://Example.COM/a/../b?z=1&y=2#f")
    assert normalize_url(once) == once


@pytest.mark.parametrize(
    "bad", ["ftp://example.com/", "file:///etc/passwd", "//x", "https://", "x"]
)
def test_rejects_non_http_urls(bad):
    with pytest.raises(ValueError):
        normalize_url(bad)


def test_simhash_is_stable_and_close_for_near_duplicates():
    base = "a polite web crawler that stores evidence for every claim it makes " * 5
    near = base.replace("polite", "careful", 1)
    other = "completely unrelated text about cooking pasta with tomato sauce " * 5
    assert simhash(base) == simhash(base)
    assert 0 <= simhash(base) < 2**64
    assert hamming(simhash(base), simhash(near)) < hamming(simhash(base), simhash(other))
    assert hamming(simhash(base), simhash(near)) <= 8


def test_simhash_of_empty_text_is_zero():
    assert simhash("") == 0

import pytest

from crawl.egress import Refused, check_destination


def resolver(table):
    def resolve(host):
        return table[host]

    return resolve


PUBLIC = resolver({"example.com": ["93.184.216.34"], "v6.example": ["2606:2800:220:1::1"]})


def test_public_host_returns_its_validated_addresses():
    assert check_destination("https://example.com/a", PUBLIC) == ["93.184.216.34"]
    assert check_destination("http://v6.example/", PUBLIC) == ["2606:2800:220:1::1"]


@pytest.mark.parametrize(
    "address",
    [
        "127.0.0.1",
        "10.1.2.3",
        "172.16.0.9",
        "192.168.1.1",
        "169.254.169.254",  # cloud metadata
        "169.254.1.1",
        "100.64.0.1",  # carrier-grade NAT
        "0.0.0.0",
        "224.0.0.1",
        "::1",
        "fe80::1",
        "fc00::1",
        "fd00:ec2::254",  # IPv6 metadata
        "::ffff:127.0.0.1",  # IPv4-mapped loopback
        "::ffff:10.0.0.1",
        "64:ff9b::7f00:1",  # NAT64 form of 127.0.0.1
    ],
)
def test_private_and_special_addresses_are_refused(address):
    with pytest.raises(Refused, match="not a public address"):
        check_destination("https://internal.example/", resolver({"internal.example": [address]}))
    literal = f"[{address}]" if ":" in address else address
    with pytest.raises(Refused):
        check_destination(f"http://{literal}/", PUBLIC)


def test_one_private_answer_among_public_ones_refuses_the_host():
    mixed = resolver({"rebind.example": ["93.184.216.34", "127.0.0.1"]})
    with pytest.raises(Refused):
        check_destination("https://rebind.example/", mixed)


@pytest.mark.parametrize(
    "url,reason",
    [
        ("ftp://example.com/", "scheme"),
        ("file:///etc/passwd", "scheme"),
        ("gopher://example.com/", "scheme"),
        ("https://user:secret@example.com/", "credentials"),
        ("https://example.com:8443/", "port"),
        ("http://example.com:22/", "port"),
        ("https:///nohost", "host"),
        ("http://2130706433/", "not a public address"),  # decimal 127.0.0.1
        ("http://0x7f.1/", "not a public address"),
        ("http://localhost/", "not a public address"),
    ],
)
def test_other_unsafe_destinations_are_refused(url, reason):
    table = resolver({"localhost": ["127.0.0.1"], "example.com": ["93.184.216.34"]})
    with pytest.raises(Refused, match=reason):
        check_destination(url, table)


def test_unresolvable_host_is_refused_not_an_error():
    def fail(host):
        raise OSError("no such host")

    with pytest.raises(Refused, match="does not resolve"):
        check_destination("https://missing.example/", fail)
    with pytest.raises(Refused, match="does not resolve"):
        check_destination("https://empty.example/", resolver({"empty.example": []}))

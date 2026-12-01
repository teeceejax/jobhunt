import socket

import httpx
import pytest

from jobhunt.detect import DetectionError, detect_board
from jobhunt.netguard import BlockedAddress, PublicOnlyTransport

PUBLIC = "93.184.216.34"
PUBLIC_2 = "93.184.216.35"


@pytest.fixture()
def network(monkeypatch):
    """Fake DNS and sockets: records lookups and what would have been connected to."""

    class Network:
        dns: dict = {}
        lookups: list = []
        sent: list = []
        unreachable: set = set()
        responses: dict = {}

    net = Network()
    net.dns, net.lookups, net.sent, net.unreachable, net.responses = {}, [], [], set(), {}

    def getaddrinfo(host, port, **kwargs):
        net.lookups.append(host)
        answers = net.dns.get(host, [[host]])
        # Each lookup consumes one answer; the last one repeats (models rebinding).
        current = answers.pop(0) if len(answers) > 1 else answers[0]
        return [(socket.AF_INET, socket.SOCK_STREAM, 6, "", (ip, port)) for ip in current]

    def send(transport, request):
        net.sent.append(request)
        if request.url.host in net.unreachable:
            raise httpx.ConnectError("unreachable", request=request)
        return net.responses.get(request.headers["host"], httpx.Response(200, text="ok"))

    monkeypatch.setattr(socket, "getaddrinfo", getaddrinfo)
    monkeypatch.setattr(httpx.HTTPTransport, "handle_request", send)
    return net


def _client():
    return httpx.Client(transport=PublicOnlyTransport(), follow_redirects=True)


@pytest.mark.parametrize(
    "url",
    [
        "http://127.0.0.1/",
        "http://10.0.0.1/",
        "http://169.254.169.254/latest/meta-data/",
        "http://[::1]/",
        "http://[::ffff:127.0.0.1]/",
        "http://224.0.0.1/",
    ],
)
def test_private_addresses_are_refused(network, url):
    with _client() as client, pytest.raises(BlockedAddress):
        client.get(url)
    assert network.sent == []


def test_connects_to_the_checked_address_and_keeps_the_hostname(network):
    network.dns["jobs.example"] = [[PUBLIC]]
    with _client() as client:
        response = client.get("https://jobs.example/careers")
    sent = network.sent[0]
    assert sent.url.host == PUBLIC
    assert sent.headers["host"] == "jobs.example"
    assert sent.extensions["sni_hostname"] == "jobs.example"
    assert str(response.url) == "https://jobs.example/careers"


def test_dns_rebinding_cannot_swap_the_address(network):
    network.dns["rebind.example"] = [[PUBLIC], ["127.0.0.1"]]
    with _client() as client:
        client.get("https://rebind.example/")
    assert network.lookups == ["rebind.example"]
    assert [r.url.host for r in network.sent] == [PUBLIC]


def test_any_private_answer_refuses_the_host(network):
    network.dns["mixed.example"] = [[PUBLIC, "10.0.0.5"]]
    with _client() as client, pytest.raises(BlockedAddress):
        client.get("https://mixed.example/")
    assert network.sent == []


def test_redirect_to_a_private_address_is_refused(network):
    network.dns["jobs.example"] = [[PUBLIC]]
    network.responses["jobs.example"] = httpx.Response(
        302, headers={"location": "http://127.0.0.1/admin"}
    )
    with _client() as client, pytest.raises(BlockedAddress):
        client.get("https://jobs.example/")
    assert len(network.sent) == 1


def test_next_checked_address_is_tried(network):
    network.dns["jobs.example"] = [[PUBLIC, PUBLIC_2]]
    network.unreachable.add(PUBLIC)
    with _client() as client:
        assert client.get("https://jobs.example/").status_code == 200
    assert [r.url.host for r in network.sent] == [PUBLIC, PUBLIC_2]


@pytest.mark.parametrize("url", ["http://127.0.0.1:5432/", "http://[::1]/careers"])
def test_detection_reports_blocked_addresses(network, url):
    with pytest.raises(DetectionError, match="not a public website"):
        detect_board(url)


def test_other_schemes_are_refused(network):
    with _client() as client, pytest.raises(BlockedAddress, match="only http and https"):
        client.get("ftp://example.com/")
    assert network.sent == []


def test_localhost_name_is_refused(network):
    network.dns["localhost"] = [["127.0.0.1"]]
    with _client() as client, pytest.raises(BlockedAddress):
        client.get("http://localhost:5432/")
    assert network.sent == []

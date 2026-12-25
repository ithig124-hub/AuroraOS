"""Self-contained mDNS advertisement for the Chronicle phone link.

No real phone or network is needed: one test answers a real UDP query on
127.0.0.1, the others check the DNS records directly.
"""

from __future__ import annotations

import socket
import struct

from aurora_api.config import load_settings
from aurora_services import chronicle_mdns


def _query(name: str, qtype: int = chronicle_mdns.TYPE_PTR) -> bytes:
    header = struct.pack("!HHHHHH", 0, 0, 1, 0, 0, 0)
    return header + chronicle_mdns._encode_name(name) + struct.pack("!HH", qtype, 1)


def test_announcement_has_the_records_the_phone_needs():
    records = chronicle_mdns._service_records(["homecloud.local"], ["192.168.1.50"], 8788)
    parsed = chronicle_mdns.parse_records(chronicle_mdns.build_announcement(records))
    found = {(item["name"].lower(), item["type"]): item for item in parsed}
    assert found[("_aurora._tcp.local", chronicle_mdns.TYPE_PTR)]["value"] == "AuroraOS._aurora._tcp.local"
    assert found[("_chronicle._tcp.local", chronicle_mdns.TYPE_PTR)]["value"] == "AuroraOS._chronicle._tcp.local"
    srv = found[("auroraos._chronicle._tcp.local", chronicle_mdns.TYPE_SRV)]["value"]
    assert srv["port"] == 8788 and srv["target"] == "homecloud.local"
    txt = found[("auroraos._chronicle._tcp.local", chronicle_mdns.TYPE_TXT)]["value"]
    assert "path=/api/chronicle/v1" in txt and "version=v1" in txt
    assert found[("homecloud.local", chronicle_mdns.TYPE_A)]["value"] == "192.168.1.50"


def test_responder_answers_a_wire_query_and_ignores_other_names():
    settings = load_settings()
    advertiser = chronicle_mdns.ChronicleMdns(
        settings,
        hostnames=["homecloud.local"],
        port=8788,
        bind_address="127.0.0.1",
        mdns_port=0,
        multicast_group=None,
        join_multicast=False,
    )
    answer = advertiser.response_for(_query("_chronicle._tcp.local"), unicast=True)
    assert answer is not None
    parsed = chronicle_mdns.parse_records(answer)
    names = {(item["name"].lower(), item["type"]) for item in parsed}
    assert ("_chronicle._tcp.local", chronicle_mdns.TYPE_PTR) in names
    assert ("auroraos._chronicle._tcp.local", chronicle_mdns.TYPE_SRV) in names
    assert advertiser.response_for(_query("_printer._tcp.local"), unicast=True) is None
    assert advertiser.response_for(
        _query("_chronicle._tcp.local", qtype=chronicle_mdns.TYPE_ANY), unicast=True
    ) is not None


def test_responder_answers_over_udp_without_root():
    settings = load_settings()
    advertiser = chronicle_mdns.ChronicleMdns(
        settings,
        hostnames=["testbox.local"],
        port=8788,
        bind_address="127.0.0.1",
        mdns_port=0,
        multicast_group=None,
        join_multicast=False,
    )
    assert advertiser.start() is True
    try:
        sock = socket.socket(socket.AF_INET, socket.SOCK_DGRAM)
        sock.settimeout(2.0)
        sock.sendto(_query("_aurora._tcp.local"), ("127.0.0.1", advertiser.mdns_port))
        data, _ = sock.recvfrom(9000)
        sock.close()
        parsed = chronicle_mdns.parse_records(data)
        assert any(
            item["name"].lower() == "_aurora._tcp.local" and item["type"] == chronicle_mdns.TYPE_PTR
            for item in parsed
        )
    finally:
        advertiser.stop()
    assert advertiser.status()["running"] is False


def test_responder_can_be_disabled(monkeypatch):
    monkeypatch.setenv("AURORA_CHRONICLE_MDNS", "0")
    advertiser = chronicle_mdns.ChronicleMdns(load_settings())
    assert advertiser.start() is False
    assert advertiser.status()["reason"] == "disabled"

"""Home services registry and Memory album membership: real targets, real links."""

from __future__ import annotations

import socket

API = "/api/v1"


def test_album_membership_accepts_only_real_albums(client):
    album = client.post(f"{API}/memory/albums", json={"name": "Summer 2026"})
    assert album.status_code == 200, album.text
    album_id = album.json()["item"]["id"]

    item = client.post(
        f"{API}/memory/items",
        json={"title": "Beach at dusk", "album_id": album_id, "kind": "photo"},
    )
    assert item.status_code == 200, item.text
    assert item.json()["item"]["album_id"] == album_id

    overview = client.get(f"{API}/memory").json()
    assert overview["count"] == 1
    assert overview["unfiled"] == 0
    assert [entry["count"] for entry in overview["albums"]] == [1]

    # Reassigning to an album that does not exist is refused, and the item keeps
    # the album it already had.
    rejected = client.patch(
        f"{API}/memory/items/{item.json()['item']['id']}", json={"album_id": "no-such-album"}
    )
    assert rejected.status_code == 400
    assert rejected.json()["error"]["code"] == "invalid_value"
    after = client.get(f"{API}/memory/items").json()["items"][0]
    assert after["album_id"] == album_id

    # Filing and unfiling updates the counts rather than inventing members.
    client.patch(f"{API}/memory/items/{item.json()['item']['id']}", json={"album_id": ""})
    overview = client.get(f"{API}/memory").json()
    assert overview["unfiled"] == 1
    assert [entry["count"] for entry in overview["albums"]] == [0]


def test_service_registry_probes_a_real_listener(client):
    listener = socket.socket()
    listener.bind(("127.0.0.1", 0))
    listener.listen(4)
    port = listener.getsockname()[1]

    try:
        created = client.post(
            f"{API}/services",
            json={"name": "Home media", "host": "127.0.0.1", "port": port},
        )
        assert created.status_code == 200, created.text
        listed = client.get(f"{API}/services").json()
        assert listed["count"] == 1
        assert listed["up"] == 1 and listed["down"] == 0
        entry = listed["items"][0]
        assert entry["status"] == "up"
        assert entry["latency_ms"] is not None and entry["latency_ms"] >= 0
    finally:
        listener.close()

    # With the listener gone the same declared port must read down, with a reason.
    gone = client.get(f"{API}/services").json()
    assert gone["items"][0]["status"] == "down"
    assert gone["items"][0]["reason"]
    assert gone["up"] == 0 and gone["down"] == 1


def test_service_validation_refuses_nonsense(client):
    bad_port = client.post(f"{API}/services", json={"name": "x", "host": "nas.local", "port": 0})
    assert bad_port.status_code == 400
    assert "between 1 and 65535" in bad_port.json()["error"]["message"]

    missing_port = client.post(f"{API}/services", json={"name": "x", "host": "nas.local"})
    assert missing_port.status_code == 400

    bad_host = client.post(
        f"{API}/services", json={"name": "x", "host": "not a host!", "port": 445}
    )
    assert bad_host.status_code == 400
    assert bad_host.json()["error"]["code"] == "invalid_value"

    no_name = client.post(f"{API}/services", json={"host": "nas.local", "port": 445})
    assert no_name.status_code == 400
    assert client.get(f"{API}/services").json()["count"] == 0


def test_service_removal_is_explicit(client):
    created = client.post(
        f"{API}/services", json={"name": "SSH", "host": "127.0.0.1", "port": 22}
    )
    service_id = created.json()["item"]["id"]
    removed = client.delete(f"{API}/services/{service_id}")
    assert removed.status_code == 200
    assert removed.json()["removed"] == 1
    assert client.get(f"{API}/services").json()["count"] == 0
    assert client.delete(f"{API}/services/{service_id}").status_code == 404

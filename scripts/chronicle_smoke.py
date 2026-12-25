#!/usr/bin/env python3
"""Live smoke test for the AuroraOS Chronicle v1 routes.

Usage: python3 scripts/chronicle_smoke.py http://127.0.0.1:8788

Calls the same paths and shapes as Chronicle's AuroraV1HttpClient.kt, with a
device token from pairing. Uses only the Python standard library.
"""

from __future__ import annotations

import base64
import hashlib
import json
import sys
import urllib.error
import urllib.parse
import urllib.request

# A valid 1x1 PNG.
PNG = base64.b64decode(
    "iVBORw0KGgoAAAANSUhEUgAAAAEAAAABCAYAAAAfFcSJAAAADUlEQVR42mNk+M9QDwADhgGAWjR9awAAAABJRU5ErkJggg=="
)


def call(base: str, method: str, path: str, *, token: str | None = None,
         body: bytes | None = None, json_body: dict | None = None,
         headers: dict | None = None) -> tuple[int, bytes, dict]:
    url = base.rstrip("/") + path
    data = body
    hdrs = dict(headers or {})
    if json_body is not None:
        data = json.dumps(json_body).encode("utf-8")
        hdrs["Content-Type"] = "application/json; charset=utf-8"
    hdrs["Accept"] = "application/json"
    if token:
        hdrs["Authorization"] = f"Bearer {token}"
    request = urllib.request.Request(url, data=data, method=method, headers=hdrs)
    try:
        with urllib.request.urlopen(request, timeout=20) as response:
            return response.status, response.read(), dict(response.headers)
    except urllib.error.HTTPError as exc:
        return exc.code, exc.read(), dict(exc.headers)


def expect(condition: bool, message: str) -> None:
    if not condition:
        print(f"FAIL: {message}")
        raise SystemExit(1)
    print(f"PASS: {message}")


def main() -> None:
    base = sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8788"
    api = "/api/chronicle/v1"

    status, raw, _ = call(base, "GET", f"{api}/health")
    health = json.loads(raw)
    expect(status == 200 and health.get("service") == "chronicle" and health.get("apiVersion") == "v1",
           f"GET /health answered: {health.get('serverName')} ({health.get('serverId')})")

    status, raw, _ = call(base, "GET", f"{api}/pair-request?deviceLabel=Smoke%20client&platform=android&appVersion=1.0.0")
    offer = json.loads(raw)
    if status == 200 and offer.get("pending") and offer.get("source") == "phone":
        expect(offer.get("approved") is False, "GET /pair-request created an incoming phone request")
        status, raw, _ = call(base, "GET", f"{api}/pair-request/incoming")
        incoming = json.loads(raw)
        expect(status == 200 and incoming.get("requestId") == offer.get("requestId"),
               "GET /pair-request/incoming shows the phone request")
        status, raw, _ = call(base, "POST", f"{api}/pair-request/accept",
                              json_body={"requestId": offer["requestId"]})
        accepted = json.loads(raw)
        expect(status == 200 and accepted.get("approved") is True,
               "POST /pair-request/accept accepted the phone request")
        status, raw, _ = call(base, "POST", f"{api}/devices/pair",
                              json_body={"inviteCode": "", "deviceLabel": "Smoke client",
                                         "platform": "android", "appVersion": "1.0.0",
                                         "requestId": offer["requestId"], "pairToken": offer["pairToken"]})
    else:
        status, raw, _ = call(base, "POST", f"{api}/devices/pair",
                              json_body={"inviteCode": "smoke", "deviceLabel": "Smoke client",
                                         "platform": "android", "appVersion": "1.0.0"})
    paired = json.loads(raw)
    expect(status == 200 and paired.get("deviceToken"), "POST /devices/pair issued a device token")
    token = paired["deviceToken"]

    status, raw, _ = call(base, "GET", f"{api}/capabilities", token=token)
    caps = json.loads(raw)
    expect(status == 200 and caps.get("chunkLimitBytes") == 4 * 1024 * 1024 and caps.get("quotaBytes"),
           "GET /capabilities answered with chunk limit and disk totals")

    status, raw, _ = call(base, "POST", f"{api}/folders", token=token,
                          json_body={"name": "Smoke Trips", "parentId": None})
    folder = json.loads(raw)
    expect(status == 200 and folder.get("type") == "folder", "POST /folders created a folder")

    digest = hashlib.sha256(PNG).hexdigest()
    status, raw, _ = call(base, "POST", f"{api}/uploads", token=token,
                          json_body={"name": "smoke.png", "parentId": folder["id"], "sizeBytes": len(PNG),
                                     "mimeType": "image/png", "sha256": digest,
                                     "idempotencyKey": "smoke-key-1"})
    session = json.loads(raw)
    expect(status == 200 and session.get("uploadId") and session.get("acknowledgedOffset") == 0,
           "POST /uploads started a session")
    upload_id = session["uploadId"]

    split = len(PNG) // 2
    for offset, part in ((0, PNG[:split]), (split, PNG[split:])):
        status, raw, _ = call(
            base, "PUT", f"{api}/uploads/{upload_id}/chunk?offset={offset}", token=token,
            body=part,
            headers={"Content-Type": "application/octet-stream",
                     "Content-Range": f"bytes {offset}-{offset + len(part) - 1}/*"},
        )
        expect(status == 200 and json.loads(raw).get("acknowledgedOffset") == offset + len(part),
               f"PUT /uploads/{{id}}/chunk?offset={offset} acknowledged {offset + len(part)} bytes")

    status, raw, _ = call(base, "GET", f"{api}/uploads/{upload_id}", token=token)
    expect(status == 200 and json.loads(raw).get("acknowledgedOffset") == len(PNG),
           "GET /uploads/{id} reports the resume offset")

    status, raw, _ = call(base, "POST", f"{api}/uploads/{upload_id}/commit", token=token, body=b"")
    commit = json.loads(raw)
    expect(status == 200 and commit.get("verified") is True and commit.get("itemId")
           and commit.get("sha256") == digest, "POST /uploads/{id}/commit verified the SHA-256")
    item_id = commit["itemId"]

    status, raw, _ = call(base, "GET", f"{api}/items?parentId={urllib.parse.quote(folder['id'])}&limit=100",
                          token=token)
    page = json.loads(raw)
    expect(status == 200 and any(item["id"] == item_id for item in page.get("items", [])),
           "GET /items?parentId= listed the committed photo")

    status, raw, _ = call(base, "GET", f"{api}/items?filter=image", token=token)
    expect(status == 200 and any(item["id"] == item_id for item in json.loads(raw).get("items", [])),
           "GET /items?filter=image returned the photo timeline")

    status, raw, headers = call(base, "GET", f"{api}/items/{item_id}/thumbnail", token=token,
                                headers={"Accept": "image/*"})
    expect(status == 200 and raw[:2] == b"\xff\xd8", "GET /items/{id}/thumbnail returned a JPEG")

    status, raw, _ = call(base, "GET", f"{api}/items/{item_id}/content", token=token)
    expect(status == 200 and raw == PNG, "GET /items/{id}/content returned the original bytes")

    status, raw, _ = call(base, "PATCH", f"{api}/items/{item_id}", token=token,
                          json_body={"name": "renamed.png", "tags": ["smoke"], "revision": 1})
    patched = json.loads(raw)
    expect(status == 200 and patched.get("name") == "renamed.png" and patched.get("tags") == ["smoke"]
           and patched.get("revision") == 2, "PATCH /items/{id} renamed and tagged the item")

    status, raw, _ = call(base, "POST", f"{api}/albums", token=token, json_body={"name": "Smoke Album"})
    album = json.loads(raw)
    expect(status == 200 and album.get("id"), "POST /albums created an album")

    status, raw, _ = call(base, "POST", f"{api}/albums/{album['id']}/items", token=token,
                          json_body={"itemId": item_id, "order": 0})
    expect(status == 200 and json.loads(raw).get("itemIds") == [item_id],
           "POST /albums/{id}/items linked the photo")

    status, raw, _ = call(base, "POST", f"{api}/trash", token=token, json_body={"itemId": item_id})
    expect(status == 200, "POST /trash moved the item to Aurora trash")

    status, raw, _ = call(base, "POST", f"{api}/restore", token=token, json_body={"itemId": item_id})
    expect(status == 200, "POST /restore restored the item")

    status, raw, _ = call(base, "POST", f"{api}/trash", token=token, json_body={"itemId": item_id})
    status, raw, _ = call(base, "POST", f"{api}/trash/empty", token=token, body=b"")
    expect(status == 200 and json.loads(raw).get("removed", 0) >= 1,
           "POST /trash/empty emptied Aurora trash")

    status, raw, _ = call(base, "POST", f"{api}/uploads", token=token,
                          json_body={"name": "bad.bin", "parentId": None, "sizeBytes": 3,
                                     "mimeType": "application/octet-stream", "sha256": "0" * 64,
                                     "idempotencyKey": "smoke-key-bad"})
    bad_id = json.loads(raw)["uploadId"]
    call(base, "PUT", f"{api}/uploads/{bad_id}/chunk?offset=0", token=token, body=b"abc")
    status, raw, _ = call(base, "POST", f"{api}/uploads/{bad_id}/commit", token=token, body=b"")
    expect(status == 409 and json.loads(raw).get("error", {}).get("code") == "checksum_mismatch",
           "bad checksum is refused with 409 checksum_mismatch")

    print("ALL CHRONICLE SMOKE CHECKS PASSED")


if __name__ == "__main__":
    main()

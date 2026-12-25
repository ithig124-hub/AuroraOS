"""Google Drive: OAuth client setup, CHILLDRIVE folder detection and uploads.

Google itself is replaced by a small fake HTTP function, so no real Google
account, network call or credential is used in these tests.
"""

from __future__ import annotations

import json
import re
import urllib.parse

import pytest

API = "/api/v1/gdrive"
CLIENT_ID = "1234567890-abcdef.apps.googleusercontent.com"
CLIENT_SECRET = "GOCSPX-example-secret"


class FakeGoogle:
    def __init__(self) -> None:
        self.calls: list[tuple[str, str, dict, bytes | None]] = []
        self.folder_files = [
            {
                "id": "folder-123",
                "name": "CHILLDRIVE",
                "mimeType": "application/vnd.google-apps.folder",
                "webViewLink": "https://drive.google.com/drive/folders/folder-123",
            }
        ]
        self.uploads: dict[str, dict] = {}
        self.token_error = ""
        self.fail_refresh = False

    def __call__(self, method, url, headers=None, data=None, timeout=45):
        headers = headers or {}
        self.calls.append((method, url, dict(headers), data))
        if url == "https://oauth2.googleapis.com/token":
            form = dict(urllib.parse.parse_qsl((data or b"").decode()))
            if self.token_error:
                return 400, {}, json.dumps({"error": self.token_error}).encode()
            if form.get("grant_type") == "authorization_code":
                if form.get("code") != "good-code":
                    return 400, {}, b'{"error":"invalid_grant"}'
                return 200, {}, json.dumps(
                    {"access_token": "access-1", "refresh_token": "refresh-1", "expires_in": 3600, "scope": "https://www.googleapis.com/auth/drive"}
                ).encode()
            if form.get("grant_type") == "refresh_token":
                if self.fail_refresh:
                    return 400, {}, b'{"error":"invalid_grant"}'
                return 200, {}, json.dumps({"access_token": "access-2", "expires_in": 3600}).encode()
            raise AssertionError(f"unexpected token form {form}")
        if url.startswith("https://www.googleapis.com/drive/v3/about"):
            return 200, {}, json.dumps({"user": {"emailAddress": "ithiel@example.com", "displayName": "Ithiel"}}).encode()
        if url.startswith("https://www.googleapis.com/drive/v3/files") and method == "GET":
            assert "name = 'CHILLDRIVE'" in urllib.parse.unquote_plus(url)
            assert headers.get("Authorization") in {"Bearer access-1", "Bearer access-2"}
            return 200, {}, json.dumps({"files": self.folder_files}).encode()
        if url.startswith("https://www.googleapis.com/drive/v3/files") and method == "POST":
            meta = json.loads((data or b"{}").decode())
            assert meta["parents"] == ["folder-123"]
            return 200, {}, json.dumps({"id": "empty-1", "name": meta["name"], "size": "0", "webViewLink": "https://drive.google.com/file/d/empty-1/view"}).encode()
        if url.startswith("https://www.googleapis.com/upload/drive/v3/files") and method == "POST":
            meta = json.loads((data or b"{}").decode())
            assert meta["parents"] == ["folder-123"]
            session = f"https://upload.example/session/{len(self.uploads) + 1}"
            self.uploads[session] = {
                "meta": meta,
                "received": bytearray(),
                "total": int(headers.get("X-Upload-Content-Length") or 0),
                "mime": headers.get("X-Upload-Content-Type"),
            }
            return 200, {"location": session}, b""
        if url.startswith("https://upload.example/session/") and method == "PUT":
            session = self.uploads[url]
            match = re.match(r"bytes (\d+)-(\d+)/(\d+)", headers.get("Content-Range", ""))
            assert match, headers.get("Content-Range")
            start, end, total = int(match.group(1)), int(match.group(2)), int(match.group(3))
            assert start == len(session["received"])
            assert end - start + 1 == len(data or b"")
            assert total == session["total"]
            session["received"].extend(data or b"")
            if len(session["received"]) < total:
                return 308, {"range": f"bytes=0-{len(session['received']) - 1}"}, b""
            return 200, {}, json.dumps(
                {
                    "id": "file-1",
                    "name": session["meta"]["name"],
                    "size": str(total),
                    "webViewLink": "https://drive.google.com/file/d/file-1/view",
                }
            ).encode()
        raise AssertionError(f"unexpected request {method} {url}")


@pytest.fixture()
def fake_google(monkeypatch):
    from aurora_services import gdrive

    fake = FakeGoogle()
    monkeypatch.setattr(gdrive, "_http", fake)
    return fake


def _configure(client) -> None:
    response = client.post(f"{API}/config", json={"clientId": CLIENT_ID, "clientSecret": CLIENT_SECRET})
    assert response.status_code == 200, response.text


def _connect(client) -> tuple[dict, dict]:
    _configure(client)
    started = client.post(f"{API}/connect", json={"mode": "auto"})
    assert started.status_code == 200, started.text
    payload = started.json()
    state = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(payload["authUrl"]).query))["state"]
    callback = client.get(f"/api/v1/gdrive/callback?code=good-code&state={state}", follow_redirects=False)
    assert callback.status_code == 303
    assert callback.headers["location"].startswith("/#/gdrive?gdrive=connected")
    status = client.get(f"{API}/status").json()
    return payload, status


def test_setup_status_and_client_secret_stays_server_side(client):
    status = client.get(f"{API}/status").json()
    assert status["configured"] is False
    assert status["connected"] is False
    assert status["folderName"] == "CHILLDRIVE"
    assert status["redirectUris"]["web"] == "http://testserver/api/v1/gdrive/callback"
    assert status["redirectUris"]["loopback"].startswith("http://127.0.0.1:")
    assert status["redirectUris"]["loopback"].startswith("http://127.0.0.1:")

    bad = client.post(f"{API}/config", json={"clientId": "not-a-google-id", "clientSecret": CLIENT_SECRET})
    assert bad.status_code == 400
    assert bad.json()["error"]["code"] == "invalid_client"

    _configure(client)
    configured = client.get(f"{API}/status").json()
    assert configured["configured"] is True
    assert configured["connected"] is False
    assert configured["clientId"] == CLIENT_ID
    assert CLIENT_SECRET not in json.dumps(configured)

    from aurora_services import gdrive

    settings = client.app.state.settings
    account_dir = settings.data_dir / "gdrive"
    assert (account_dir / "client.json").is_file()
    assert (account_dir / "client.json").stat().st_mode & 0o777 == 0o600


def test_connect_finds_chilldrive_and_remembers_it(client, fake_google):
    payload, status = _connect(client)
    query = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(payload["authUrl"]).query))
    assert query["client_id"] == CLIENT_ID
    assert query["scope"] == "https://www.googleapis.com/auth/drive"
    assert query["access_type"] == "offline"
    assert query["prompt"] == "consent"
    assert query["redirect_uri"] == "http://testserver/api/v1/gdrive/callback"
    assert query["code_challenge_method"] == "S256"
    assert query["code_challenge"]

    assert status["connected"] is True
    assert status["account"] == {"email": "ithiel@example.com", "name": "Ithiel"}
    assert status["folder"]["id"] == "folder-123"
    assert status["folder"]["name"] == "CHILLDRIVE"
    assert status["folder"]["url"] == "https://drive.google.com/drive/folders/folder-123"
    assert "CHILLDRIVE" in status["message"]
    assert CLIENT_SECRET not in json.dumps(status)

    # The refresh token is stored only on disk, owner-only.
    account_file = client.app.state.settings.data_dir / "gdrive" / "account.json"
    saved = json.loads(account_file.read_text())
    assert saved["token"]["refresh_token"] == "refresh-1"
    assert account_file.stat().st_mode & 0o777 == 0o600

    # A second search keeps the remembered folder.
    again = client.post(f"{API}/folder/detect").json()
    assert again["found"] is True
    assert again["status"]["folder"]["id"] == "folder-123"


def test_missing_chilldrive_is_reported_in_plain_words(client, fake_google):
    fake_google.folder_files = []
    _payload, status = _connect(client)
    assert status["connected"] is True
    assert status["folder"] is None
    assert "CHILLDRIVE" in status["folderError"]
    assert "no folder named CHILLDRIVE" in status["folderError"]

    # Uploads are refused until the folder exists - Aurora does not upload elsewhere.
    started = client.post(f"{API}/uploads", json={"name": "a.txt", "size": 5, "mimeType": "text/plain"})
    assert started.status_code == 409
    assert started.json()["error"]["code"] == "folder_missing"
    assert "CHILLDRIVE" in started.json()["error"]["message"]

    # Creating the folder in Drive and searching again finds it.
    fake_google.folder_files = [{"id": "folder-999", "name": "CHILLDRIVE", "webViewLink": "https://drive.google.com/drive/folders/folder-999"}]
    found = client.post(f"{API}/folder/detect").json()
    assert found["found"] is True
    assert found["status"]["folder"]["id"] == "folder-999"


def test_expired_or_wrong_sign_in_code_returns_to_page_with_plain_error(client, fake_google):
    _configure(client)
    started = client.post(f"{API}/connect", json={"mode": "auto"}).json()
    state = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(started["authUrl"]).query))["state"]
    callback = client.get(f"/api/v1/gdrive/callback?code=bad-code&state={state}", follow_redirects=False)
    assert callback.status_code == 303
    location = callback.headers["location"]
    assert location.startswith("/#/gdrive?gdrive=error&message=")
    message = urllib.parse.parse_qs(location.split("?", 1)[1])["message"][0]
    assert "expired" in message and "already been used" in message
    status = client.get(f"{API}/status").json()
    assert status["connected"] is False

    # Reusing the same state is refused too.
    reused = client.get(f"/api/v1/gdrive/callback?code=good-code&state={state}", follow_redirects=False)
    assert "gdrive=error" in reused.headers["location"]


def test_desktop_loopback_paste_flow(client, fake_google):
    _configure(client)
    started = client.post(f"{API}/connect", json={"mode": "loopback"}).json()
    query = dict(urllib.parse.parse_qsl(urllib.parse.urlparse(started["authUrl"]).query))
    assert query["redirect_uri"].startswith("http://127.0.0.1:")
    assert started["mode"] == "loopback"
    pasted = f"{query['redirect_uri']}?code=good-code&state={query['state']}"
    finished = client.post(f"{API}/complete", json={"redirectUrl": pasted})
    assert finished.status_code == 200, finished.text
    body = finished.json()
    assert body["connected"] is True
    assert body["folder"]["id"] == "folder-123"


def test_upload_uses_resumable_chunks_and_reports_progress(client, fake_google):
    _payload, _status = _connect(client)
    content = b"hello world"
    started = client.post(f"{API}/uploads", json={"name": "notes.txt", "size": len(content), "mimeType": "text/plain"})
    assert started.status_code == 200, started.text
    upload = started.json()
    upload_id = upload["uploadId"]
    assert upload["done"] is False
    assert upload["folder"]["id"] == "folder-123"
    assert upload["chunkSize"] == 4 * 1024 * 1024

    first = client.put(f"{API}/uploads/{upload_id}?offset=0", content=content[:5], headers={"Content-Type": "application/octet-stream"})
    assert first.status_code == 200, first.text
    assert first.json()["done"] is False
    assert first.json()["offset"] == 5

    # A wrong offset is refused, not silently accepted.
    wrong = client.put(f"{API}/uploads/{upload_id}?offset=2", content=content[2:5], headers={"Content-Type": "application/octet-stream"})
    assert wrong.status_code == 409
    assert wrong.json()["error"]["code"] == "offset_mismatch"

    second = client.put(f"{API}/uploads/{upload_id}?offset=5", content=content[5:], headers={"Content-Type": "application/octet-stream"})
    assert second.status_code == 200, second.text
    done = second.json()
    assert done["done"] is True
    assert done["offset"] == len(content)
    assert done["file"]["id"] == "file-1"
    assert done["file"]["url"] == "https://drive.google.com/file/d/file-1/view"

    # Google really received the bytes in CHILLDRIVE under the chosen name.
    session = next(iter(fake_google.uploads.values()))
    assert bytes(session["received"]) == content
    assert session["meta"]["name"] == "notes.txt"
    assert session["meta"]["parents"] == ["folder-123"]

    empty = client.put(f"{API}/uploads/{upload_id}?offset=0", content=b"", headers={"Content-Type": "application/octet-stream"})
    assert empty.status_code == 200
    assert empty.json()["done"] is True


def test_empty_file_upload_creates_file_without_session(client, fake_google):
    _payload, _status = _connect(client)
    started = client.post(f"{API}/uploads", json={"name": "empty.txt", "size": 0, "mimeType": "text/plain"})
    assert started.status_code == 200, started.text
    body = started.json()
    assert body["done"] is True
    assert body["file"]["id"] == "empty-1"
    assert body["file"]["name"] == "empty.txt"


def test_expired_sign_in_asks_to_connect_again(client, fake_google):
    _payload, _status = _connect(client)
    fake_google.fail_refresh = True
    from aurora_services import gdrive

    # Force the stored access token to look expired so a refresh is attempted.
    account_file = client.app.state.settings.data_dir / "gdrive" / "account.json"
    account = json.loads(account_file.read_text())
    account["token"]["expires_at"] = 0
    account_file.write_text(json.dumps(account))
    with pytest.raises(gdrive.DriveError) as caught:
        gdrive.detect_folder(client.app.state.settings)
    assert caught.value.code == "reauth"
    assert "Press Connect Google Drive again" in caught.value.message
    status = client.get(f"{API}/status").json()
    assert status["connected"] is False
    assert status["needsReauth"] is True
    assert "expired" in status["message"].lower()

    disconnect = client.post(f"{API}/disconnect")
    assert disconnect.status_code == 200
    assert disconnect.json()["connected"] is False
    assert not account_file.exists()


def test_gdrive_writes_are_cross_origin_protected(client):
    response = client.post(
        f"{API}/config",
        json={"clientId": CLIENT_ID, "clientSecret": CLIENT_SECRET},
        headers={"Origin": "https://evil.example"},
    )
    assert response.status_code == 403
    assert response.json()["error"]["code"] == "cross_origin"

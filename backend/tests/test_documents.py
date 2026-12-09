import hashlib

import httpx
import pytest
from httpx import AsyncClient

from app.services.storage import get_storage_service

API = "/api/v1"


async def _register_and_get_workspace(client: AsyncClient, email: str) -> tuple[dict, str]:
    reg = await client.post(
        f"{API}/auth/register",
        json={"email": email, "password": "Password123!", "full_name": email.split("@")[0]},
    )
    assert reg.status_code == 201
    headers = {"Authorization": f"Bearer {reg.json()['access_token']}"}
    ws_resp = await client.get(f"{API}/workspaces", headers=headers)
    assert ws_resp.status_code == 200
    return headers, ws_resp.json()[0]["id"]


@pytest.mark.asyncio
async def test_presigned_upload_dedupe_view_and_delete_against_minio(client: AsyncClient):
    await get_storage_service().ensure_bucket_exists()
    headers, ws_id = await _register_and_get_workspace(client, "uploader@example.com")

    content = b"# Architecture Notes\n\nDirect upload to MinIO works.\n"
    sha256 = hashlib.sha256(content).hexdigest()

    # 1. Initiate upload -> returns PENDING doc + presigned PUT URL
    init_resp = await client.post(
        f"{API}/workspaces/{ws_id}/documents/upload-init",
        json={
            "filename": "notes.md",
            "mime_type": "text/markdown",
            "file_size": len(content),
            "sha256": sha256,
        },
        headers=headers,
    )
    assert init_resp.status_code == 200, init_resp.text
    init_body = init_resp.json()
    assert init_body["duplicate"] is False
    assert init_body["document"]["status"] == "pending"
    doc_id = init_body["document"]["id"]
    upload_url = init_body["upload_url"]

    # Completing before uploading to MinIO fails cleanly
    premature = await client.post(
        f"{API}/workspaces/{ws_id}/documents/{doc_id}/upload-complete",
        headers=headers,
    )
    assert premature.status_code == 400

    # 2. Client uploads bytes directly to MinIO via presigned PUT URL
    async with httpx.AsyncClient() as s3_client:
        put_resp = await s3_client.put(
            upload_url,
            content=content,
            headers=init_body["upload_headers"],
        )
    assert put_resp.status_code in {200, 204}, put_resp.text

    # 3. Notify FastAPI -> verifies object in MinIO and transitions to QUEUED
    complete_resp = await client.post(
        f"{API}/workspaces/{ws_id}/documents/{doc_id}/upload-complete",
        headers=headers,
    )
    assert complete_resp.status_code == 200
    assert complete_resp.json()["status"] == "queued"

    # 4. Duplicate SHA-256 in same workspace short-circuits without issuing upload URL
    dup_resp = await client.post(
        f"{API}/workspaces/{ws_id}/documents/upload-init",
        json={
            "filename": "notes-copy.md",
            "mime_type": "text/markdown",
            "file_size": len(content),
            "sha256": sha256,
        },
        headers=headers,
    )
    assert dup_resp.status_code == 200
    assert dup_resp.json()["duplicate"] is True
    assert dup_resp.json()["upload_url"] is None
    assert dup_resp.json()["document"]["id"] == doc_id

    # 5. List & presigned view URL -> downloads exact bytes directly from MinIO
    list_resp = await client.get(f"{API}/workspaces/{ws_id}/documents", headers=headers)
    assert list_resp.status_code == 200
    assert len(list_resp.json()) == 1

    view_resp = await client.get(
        f"{API}/workspaces/{ws_id}/documents/{doc_id}/view-url", headers=headers
    )
    assert view_resp.status_code == 200
    async with httpx.AsyncClient() as s3_client:
        get_resp = await s3_client.get(view_resp.json()["url"])
    assert get_resp.status_code == 200
    assert get_resp.content == content

    # 6. Delete removes both DB row and MinIO object
    del_resp = await client.delete(f"{API}/workspaces/{ws_id}/documents/{doc_id}", headers=headers)
    assert del_resp.status_code == 204

    after_del = await client.get(f"{API}/workspaces/{ws_id}/documents/{doc_id}", headers=headers)
    assert after_del.status_code == 404


@pytest.mark.asyncio
async def test_document_rbac_and_validation(client: AsyncClient):
    owner_headers, ws_id = await _register_and_get_workspace(client, "owner@example.com")
    viewer_headers, _ = await _register_and_get_workspace(client, "viewer@example.com")
    outsider_headers, _ = await _register_and_get_workspace(client, "outsider@example.com")

    # Add viewer to owner's workspace
    add_resp = await client.post(
        f"{API}/workspaces/{ws_id}/members",
        json={"email": "viewer@example.com", "role": "viewer"},
        headers=owner_headers,
    )
    assert add_resp.status_code == 201

    payload = {
        "filename": "report.pdf",
        "mime_type": "application/pdf",
        "file_size": 1024,
        "sha256": "a" * 64,
    }

    # Outsider and Viewer cannot initiate uploads
    assert (
        await client.post(
            f"{API}/workspaces/{ws_id}/documents/upload-init",
            json=payload,
            headers=outsider_headers,
        )
    ).status_code == 403
    assert (
        await client.post(
            f"{API}/workspaces/{ws_id}/documents/upload-init",
            json=payload,
            headers=viewer_headers,
        )
    ).status_code == 403

    # Unsupported MIME type rejected
    bad_mime = await client.post(
        f"{API}/workspaces/{ws_id}/documents/upload-init",
        json={**payload, "mime_type": "application/x-msdownload"},
        headers=owner_headers,
    )
    assert bad_mime.status_code == 415

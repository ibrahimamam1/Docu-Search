import pytest
from httpx import AsyncClient

API = "/api/v1"


async def _register(
    client: AsyncClient, email: str, password: str = "StrongPass123!", full_name: str = "Test User"
) -> dict:
    resp = await client.post(
        f"{API}/auth/register",
        json={"email": email, "password": password, "full_name": full_name},
    )
    assert resp.status_code == 201, resp.text
    return resp.json()


@pytest.mark.asyncio
async def test_register_login_refresh_and_logout_flow(client: AsyncClient):
    # Register creates user + personal workspace and sets HTTP-only refresh cookie
    reg_resp = await client.post(
        f"{API}/auth/register",
        json={
            "email": "alice@example.com",
            "password": "Password123!",
            "full_name": "Alice Smith",
        },
    )
    assert reg_resp.status_code == 201
    reg_body = reg_resp.json()
    assert reg_body["user"]["email"] == "alice@example.com"
    assert "refresh_token" in reg_resp.cookies

    access_token = reg_body["access_token"]
    me_resp = await client.get(
        f"{API}/auth/me",
        headers={"Authorization": f"Bearer {access_token}"},
    )
    assert me_resp.status_code == 200
    assert me_resp.json()["full_name"] == "Alice Smith"

    # Duplicate email rejected
    dup_resp = await client.post(
        f"{API}/auth/register",
        json={"email": "alice@example.com", "password": "Password123!", "full_name": "Alice 2"},
    )
    assert dup_resp.status_code == 409

    # Refresh token rotates session using cookie
    refresh_resp = await client.post(f"{API}/auth/refresh")
    assert refresh_resp.status_code == 200
    assert refresh_resp.json()["access_token"]

    # Refresh token cannot be used as a Bearer access token
    refresh_cookie = reg_resp.cookies["refresh_token"]
    bad_me = await client.get(
        f"{API}/auth/me",
        headers={"Authorization": f"Bearer {refresh_cookie}"},
    )
    assert bad_me.status_code == 401

    # Logout clears cookie; subsequent refresh fails
    logout_resp = await client.post(f"{API}/auth/logout")
    assert logout_resp.status_code == 204
    client.cookies.clear()
    after_logout = await client.post(f"{API}/auth/refresh")
    assert after_logout.status_code == 401

    # Login with wrong password fails; valid password succeeds
    bad_login = await client.post(
        f"{API}/auth/login",
        json={"email": "alice@example.com", "password": "WrongPassword"},
    )
    assert bad_login.status_code == 401

    good_login = await client.post(
        f"{API}/auth/login",
        json={"email": "alice@example.com", "password": "Password123!"},
    )
    assert good_login.status_code == 200
    assert good_login.json()["access_token"]


@pytest.mark.asyncio
async def test_demo_login_is_idempotent(client: AsyncClient):
    first = await client.post(f"{API}/auth/demo")
    assert first.status_code == 200
    first_token = first.json()["access_token"]

    ws_list = await client.get(
        f"{API}/workspaces",
        headers={"Authorization": f"Bearer {first_token}"},
    )
    assert ws_list.status_code == 200
    demo_ws = next(ws for ws in ws_list.json() if ws["name"] == "Demo Workspace")

    docs_resp = await client.get(
        f"{API}/workspaces/{demo_ws['id']}/documents",
        headers={"Authorization": f"Bearer {first_token}"},
    )
    assert docs_resp.status_code == 200
    docs = docs_resp.json()
    assert len(docs) == 3
    assert all(d["status"] == "ready" for d in docs)

    # Second demo call reuses the same demo user and workspace without duplicating docs
    second = await client.post(f"{API}/auth/demo")
    assert second.status_code == 200
    assert second.json()["user"]["id"] == first.json()["user"]["id"]

    docs_after = await client.get(
        f"{API}/workspaces/{demo_ws['id']}/documents",
        headers={"Authorization": f"Bearer {first_token}"},
    )
    assert len(docs_after.json()) == 3


@pytest.mark.asyncio
async def test_workspace_tenant_isolation_and_rbac(client: AsyncClient):
    alice = await _register(client, "alice@example.com", full_name="Alice")
    bob = await _register(client, "bob@example.com", full_name="Bob")

    alice_headers = {"Authorization": f"Bearer {alice['access_token']}"}
    bob_headers = {"Authorization": f"Bearer {bob['access_token']}"}

    # Alice creates a shared workspace
    ws_resp = await client.post(
        f"{API}/workspaces",
        json={"name": "Engineering Docs"},
        headers=alice_headers,
    )
    assert ws_resp.status_code == 201
    ws_id = ws_resp.json()["id"]
    assert ws_resp.json()["role"] == "owner"

    # Bob is NOT a member -> 403 on read, update, and delete
    assert (await client.get(f"{API}/workspaces/{ws_id}", headers=bob_headers)).status_code == 403
    assert (
        await client.patch(
            f"{API}/workspaces/{ws_id}",
            json={"name": "Hacked"},
            headers=bob_headers,
        )
    ).status_code == 403
    assert (
        await client.delete(f"{API}/workspaces/{ws_id}", headers=bob_headers)
    ).status_code == 403

    # Alice adds Bob as a Viewer
    add_bob = await client.post(
        f"{API}/workspaces/{ws_id}/members",
        json={"email": "bob@example.com", "role": "viewer"},
        headers=alice_headers,
    )
    assert add_bob.status_code == 201
    assert add_bob.json()["role"] == "viewer"

    # Bob can now read workspace & list members, but still cannot rename or invite
    assert (await client.get(f"{API}/workspaces/{ws_id}", headers=bob_headers)).status_code == 200
    assert (
        await client.get(f"{API}/workspaces/{ws_id}/members", headers=bob_headers)
    ).status_code == 200
    assert (
        await client.patch(
            f"{API}/workspaces/{ws_id}",
            json={"name": "Viewer Rename"},
            headers=bob_headers,
        )
    ).status_code == 403

    # Alice cannot demote herself when she is the only Owner
    demote_self = await client.patch(
        f"{API}/workspaces/{ws_id}/members/{alice['user']['id']}",
        json={"role": "editor"},
        headers=alice_headers,
    )
    assert demote_self.status_code == 400

    # Alice promotes Bob to Editor, then removes Bob
    promote_bob = await client.patch(
        f"{API}/workspaces/{ws_id}/members/{bob['user']['id']}",
        json={"role": "editor"},
        headers=alice_headers,
    )
    assert promote_bob.status_code == 200
    assert promote_bob.json()["role"] == "editor"

    remove_bob = await client.delete(
        f"{API}/workspaces/{ws_id}/members/{bob['user']['id']}",
        headers=alice_headers,
    )
    assert remove_bob.status_code == 204
    assert (await client.get(f"{API}/workspaces/{ws_id}", headers=bob_headers)).status_code == 403

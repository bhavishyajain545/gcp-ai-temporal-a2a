"""Live checks through the public tunnel (no credentials needed): both UIs exist and both demand a Keycloak sign-in."""
import os

import httpx

D = os.environ.get("DOMAIN", "jainosoft.com")
c = httpx.Client(timeout=30, follow_redirects=False)


def test_desk_is_up_and_signed_out():
    r = c.get(f"https://refunds.{D}/api/session")
    assert r.status_code == 200 and r.json()["user"] is None


def test_desk_api_needs_sign_in():
    assert c.get(f"https://refunds.{D}/api/cases").status_code == 401
    assert c.post(f"https://refunds.{D}/api/cases", json={"order_id": 1, "message": "x"}).status_code == 401


def test_desk_login_goes_to_keycloak():
    r = c.get(f"https://refunds.{D}/login")
    assert r.status_code in (302, 307) and f"auth.{D}/realms/mcp" in r.headers["location"] and "client_id=refund-desk" in r.headers["location"]


def test_temporal_ui_login_goes_to_keycloak():
    r = c.get(f"https://temporal.{D}/auth/sso")
    assert r.status_code in (302, 307) and f"auth.{D}/realms/mcp" in r.headers["location"] and "client_id=temporal-ui" in r.headers["location"]

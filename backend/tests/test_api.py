import os
import tempfile
from datetime import datetime, timezone

os.environ["DATABASE_URL"] = "sqlite:///" + os.path.join(tempfile.mkdtemp(), "t.db")
os.environ["ADMIN_TOKEN"] = "admintok"
os.environ["JWT_SECRET"] = "x" * 40
os.environ["FRONTEND_DIR"] = "/nonexistent"

import pytest
from fastapi.testclient import TestClient

from app import push as P
from app.main import app, auth_limit
from app.sync import merge, sanitize


@pytest.fixture(scope="module")
def c():
    with TestClient(app) as cl:
        yield cl


def reg(c, email, name="Ali", pw="parol12345"):
    auth_limit.hits.clear()
    r = c.post("/api/auth/register", json={"email": email, "password": pw, "name": name})
    assert r.status_code == 200, r.text
    return {"Authorization": "Bearer " + r.json()["token"]}


def test_health_and_seed(c):
    assert c.get("/api/health").json() == {"ok": True}
    r = c.get("/api/content?kind=hadith&limit=100").json()
    assert r["total"] == 35 and not r["items"][0]["verified"]
    assert c.get("/api/content?kind=fiqh").json()["total"] == 13


def test_content_search_paging(c):
    r = c.get("/api/content?q=niyat&limit=5").json()
    assert r["total"] >= 1 and len(r["items"]) <= 5
    assert c.get("/api/content?q=%25%25").status_code == 200
    assert c.get("/api/content/nope").status_code == 404


def test_auth_flow(c):
    h = reg(c, "a@x.uz")
    assert c.get("/api/me", headers=h).json()["email"] == "a@x.uz"
    assert c.post("/api/auth/register", json={"email": "a@x.uz", "password": "parol12345"}).status_code == 409
    assert c.post("/api/auth/login", json={"email": "a@x.uz", "password": "wrong-pass"}).status_code == 401
    assert c.post("/api/auth/login", json={"email": "A@x.uz", "password": "parol12345"}).status_code == 200
    assert c.get("/api/me").status_code == 401
    assert c.post("/api/auth/register", json={"email": "b@x.uz", "password": "short"}).status_code == 422


def test_rate_limit(c):
    auth_limit.hits.clear()
    codes = [c.post("/api/auth/login", json={"email": "z@x.uz", "password": "nope-nope"}).status_code for _ in range(12)]
    assert codes[-1] == 429
    auth_limit.hits.clear()


def test_sync_merge_two_devices(c):
    h = reg(c, "s@x.uz")
    d1 = {"items": {"fotiha": {"box": 2, "due": 10, "lvl": 2, "seen": 3}}, "days": {"100": 1}, "xp": 50, "streak": 2, "last": 100}
    d2 = {"items": {"ikhlos": {"box": 1, "due": 5, "lvl": 1, "seen": 1}, "fotiha": {"box": 1, "due": 3}}, "days": {"101": 1}, "xp": 80, "streak": 3, "last": 101}
    c.put("/api/sync", headers=h, json={"state": d1})
    s = c.put("/api/sync", headers=h, json={"state": d2}).json()["state"]
    assert s["items"]["fotiha"]["box"] == 2 and "ikhlos" in s["items"]
    assert set(s["days"]) == {"100", "101"} and s["xp"] == 80 and s["streak"] == 3
    assert c.get("/api/sync", headers=h).json()["state"]["xp"] == 80


def test_sync_rejects_junk(c):
    h = reg(c, "j@x.uz")
    assert c.put("/api/sync", headers=h, json={"state": {"xp": "abc"}}).status_code == 422
    s = c.put("/api/sync", headers=h, json={"state": {"xp": 10**12, "items": {"a": {"box": 99}}, "evil": 1}}).json()["state"]
    assert s["xp"] == 10**7 and s["items"]["a"]["box"] == 5 and "evil" not in s


def test_leaderboard_optin_and_groups(c):
    h1, h2 = reg(c, "l1@x.uz", "Vali"), reg(c, "l2@x.uz", "Soli")
    c.put("/api/sync", headers=h1, json={"state": {"xp": 300}})
    c.put("/api/sync", headers=h2, json={"state": {"xp": 100}})
    assert all(r["name"] != "Vali" for r in c.get("/api/leaderboard").json())  # private by default
    c.patch("/api/me", headers=h1, json={"show_in_board": True})
    assert any(r["name"] == "Vali" and r["xp"] == 300 for r in c.get("/api/leaderboard").json())
    g = c.post("/api/groups", headers=h1, json={"name": "Mahalla"}).json()
    assert c.post("/api/groups/join", headers=h2, json={"code": g["code"].lower()}).status_code == 200
    mine = c.get("/api/groups", headers=h2).json()
    assert [m["name"] for m in mine[0]["members"]] == ["Vali", "Soli"]
    assert c.post("/api/groups/join", headers=h2, json={"code": "ZZZZZZ"}).status_code == 404


def test_admin_content_and_verify(c):
    body = {"kind": "hadith", "slug": "hadith-test", "title": "T", "data": {"uz": "x"}}
    assert c.post("/api/admin/content", json=body).status_code == 403
    A = {"X-Admin-Token": "admintok"}
    assert c.post("/api/admin/content", json=body, headers=A).status_code == 200
    v = c.post("/api/admin/content/hadith-test/verify", json={"verified": True, "by": "Ustoz A"}, headers=A).json()
    assert v["verified"] and v["verified_by"] == "Ustoz A"
    e = c.put("/api/admin/content/hadith-test", json={**body, "title": "T2"}, headers=A).json()
    assert e["verified"] is False  # edit resets review
    assert c.delete("/api/admin/content/hadith-test", headers=A).status_code == 200


def test_delete_account(c):
    h = reg(c, "d@x.uz")
    c.put("/api/sync", headers=h, json={"state": {"xp": 5}})
    assert c.delete("/api/me", headers=h).status_code == 200
    assert c.get("/api/me", headers=h).status_code == 401


def test_push_subscribe_and_schedule(c):
    sub = {"endpoint": "https://push.example/abc", "keys": {"p256dh": "k", "auth": "a"}}
    assert c.post("/api/push/subscribe", json={"subscription": {"endpoint": "http://bad"}}).status_code == 422
    assert c.post("/api/push/subscribe", json={"subscription": sub, "time": "20:00", "tz_min": 300}).status_code == 200

    class S:  # 20:00 local at UTC+5 == 15:00 UTC
        remind, tz_min, last_sent = "20:00", 300, ""

    assert P.is_due(S, datetime(2026, 12, 18, 15, 5, tzinfo=timezone.utc))
    assert not P.is_due(S, datetime(2026, 12, 18, 14, 55, tzinfo=timezone.utc))  # before
    assert not P.is_due(S, datetime(2026, 12, 18, 17, 5, tzinfo=timezone.utc))  # window over
    assert not P.is_due(S, datetime(2026, 12, 18, 15, 5, tzinfo=timezone.utc), studied_today=True)
    S.last_sent = "2026-12-18"
    assert not P.is_due(S, datetime(2026, 12, 18, 15, 5, tzinfo=timezone.utc))

    from app.db import SessionLocal
    sent = []
    with SessionLocal() as db:
        n = P.run_once(db, datetime(2026, 12, 18, 15, 1, tzinfo=timezone.utc), sender=lambda s, t: sent.append(t) or True)
        n2 = P.run_once(db, datetime(2026, 12, 18, 15, 2, tzinfo=timezone.utc), sender=lambda s, t: sent.append(t) or True)
    assert n == 1 and n2 == 0 and len(sent) == 1  # once per day


def test_merge_unit():
    assert merge({}, sanitize({"xp": 5}))["xp"] == 5

"""슬라이스 1: 좌석 조회·선점 (docs/slices/slice-01-seat-hold.md)."""
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from backend.app.main import create_app


@pytest.fixture
def client():
    return TestClient(create_app())


def hold(client, seat_id="A1", user_id="u1", concert_id=1):
    return client.post(
        f"/concerts/{concert_id}/seats/{seat_id}/hold", json={"user_id": user_id}
    )


def seat_of(client, seat_id):
    seats = client.get("/concerts/1/seats").json()["seats"]
    return next(s for s in seats if s["seat_id"] == seat_id)


# ---------- 조회 ----------

def test_list_seats_returns_seed_in_order(client):
    r = client.get("/concerts/1/seats")
    assert r.status_code == 200
    assert r.json() == {
        "concert_id": 1,
        "seats": [
            {"seat_id": "A1", "status": "AVAILABLE", "held_by": None},
            {"seat_id": "A2", "status": "AVAILABLE", "held_by": None},
            {"seat_id": "A3", "status": "AVAILABLE", "held_by": None},
            {"seat_id": "A4", "status": "AVAILABLE", "held_by": None},
            {"seat_id": "A5", "status": "RESERVED", "held_by": None},
        ],
    }


def test_list_seats_unknown_concert_404(client):
    r = client.get("/concerts/999/seats")
    assert r.status_code == 404
    assert r.json() == {"detail": "concert not found"}


# ---------- 선점 성공 ----------

def test_hold_success_returns_updated_seat(client):
    r = hold(client, "A1", "alice")
    assert r.status_code == 200
    assert r.json() == {"seat_id": "A1", "status": "HELD", "held_by": "alice"}


def test_hold_is_reflected_in_listing_and_only_that_seat(client):
    hold(client, "A2", "bob")
    assert seat_of(client, "A2") == {"seat_id": "A2", "status": "HELD", "held_by": "bob"}
    for sid in ("A1", "A3", "A4"):
        assert seat_of(client, sid) == {"seat_id": sid, "status": "AVAILABLE", "held_by": None}
    assert seat_of(client, "A5")["status"] == "RESERVED"


def test_different_users_can_hold_different_seats(client):
    assert hold(client, "A1", "alice").status_code == 200
    assert hold(client, "A2", "bob").status_code == 200


def test_create_app_state_is_not_shared_between_apps():
    c1 = TestClient(create_app())
    c2 = TestClient(create_app())
    assert hold(c1, "A1", "alice").status_code == 200
    assert seat_of(c2, "A1") == {"seat_id": "A1", "status": "AVAILABLE", "held_by": None}
    assert hold(c2, "A1", "bob").status_code == 200


# ---------- 404 ----------

def test_hold_unknown_concert_404(client):
    r = hold(client, "A1", "alice", concert_id=999)
    assert r.status_code == 404
    assert r.json() == {"detail": "concert not found"}


def test_hold_unknown_seat_404(client):
    r = hold(client, "Z9", "alice")
    assert r.status_code == 404
    assert r.json() == {"detail": "seat not found"}


# ---------- 409 ----------

def test_hold_already_held_by_other_user_409(client):
    assert hold(client, "A1", "alice").status_code == 200
    r = hold(client, "A1", "bob")
    assert r.status_code == 409
    assert r.json() == {"detail": "seat not available"}
    assert seat_of(client, "A1") == {"seat_id": "A1", "status": "HELD", "held_by": "alice"}


def test_hold_same_user_again_409(client):
    assert hold(client, "A1", "alice").status_code == 200
    r = hold(client, "A1", "alice")
    assert r.status_code == 409
    assert r.json() == {"detail": "seat not available"}


def test_hold_reserved_seat_409(client):
    r = hold(client, "A5", "alice")
    assert r.status_code == 409
    assert r.json() == {"detail": "seat not available"}
    assert seat_of(client, "A5") == {"seat_id": "A5", "status": "RESERVED", "held_by": None}


# ---------- 422 ----------

def test_hold_missing_user_id_422(client):
    r = client.post("/concerts/1/seats/A1/hold", json={})
    assert r.status_code == 422
    assert seat_of(client, "A1")["status"] == "AVAILABLE"


def test_hold_missing_body_422(client):
    assert client.post("/concerts/1/seats/A1/hold").status_code == 422


def test_hold_empty_user_id_422(client):
    r = client.post("/concerts/1/seats/A1/hold", json={"user_id": ""})
    assert r.status_code == 422
    assert seat_of(client, "A1")["status"] == "AVAILABLE"


@pytest.mark.parametrize("bad", [123, None, ["a"], {"x": 1}])
def test_hold_non_string_user_id_422(client, bad):
    r = client.post("/concerts/1/seats/A1/hold", json={"user_id": bad})
    assert r.status_code == 422
    assert seat_of(client, "A1")["status"] == "AVAILABLE"


# ---------- 동시성 ----------

def test_concurrent_holds_exactly_one_wins(client):
    n = 20
    barrier = threading.Barrier(n)

    def attempt(i):
        barrier.wait()
        return i, hold(client, "A1", f"user{i}")

    with ThreadPoolExecutor(max_workers=n) as ex:
        results = list(ex.map(attempt, range(n)))

    winners = [i for i, r in results if r.status_code == 200]
    codes = sorted(r.status_code for _, r in results)
    assert codes == [200] + [409] * (n - 1)
    assert len(winners) == 1
    assert seat_of(client, "A1") == {
        "seat_id": "A1",
        "status": "HELD",
        "held_by": f"user{winners[0]}",
    }


def test_concurrent_holds_repeated_rounds_always_one_winner():
    for _ in range(5):
        c = TestClient(create_app())
        n = 20
        barrier = threading.Barrier(n)

        def attempt(i):
            barrier.wait()
            return hold(c, "A2", f"u{i}").status_code

        with ThreadPoolExecutor(max_workers=n) as ex:
            codes = list(ex.map(attempt, range(n)))
        assert codes.count(200) == 1
        assert codes.count(409) == n - 1

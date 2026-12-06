"""슬라이스 2: 선점 만료(TTL)·예약 확정·선점 해제 (docs/slices/slice-02-hold-expiry-confirm.md)."""
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from backend.app.main import create_app

TTL = 60
NOT_HELD = {"detail": "seat not held by user"}


@pytest.fixture
def now():
    return [1000.0]


@pytest.fixture
def client(now):
    return TestClient(create_app(clock=lambda: now[0], hold_ttl_seconds=TTL))


def hold(client, seat_id="A1", user_id="u1", concert_id=1):
    return client.post(
        f"/concerts/{concert_id}/seats/{seat_id}/hold", json={"user_id": user_id}
    )


def confirm(client, seat_id="A1", user_id="u1", concert_id=1):
    return client.post(
        f"/concerts/{concert_id}/seats/{seat_id}/confirm", json={"user_id": user_id}
    )


def release(client, seat_id="A1", user_id="u1", concert_id=1):
    return client.post(
        f"/concerts/{concert_id}/seats/{seat_id}/release", json={"user_id": user_id}
    )


def seat_of(client, seat_id="A1"):
    seats = client.get("/concerts/1/seats").json()["seats"]
    return next(s for s in seats if s["seat_id"] == seat_id)


AVAILABLE_A1 = {"seat_id": "A1", "status": "AVAILABLE", "held_by": None}


# ---------- 만료 경계 ----------

def test_hold_still_held_just_before_ttl(client, now):
    assert hold(client, "A1", "alice").status_code == 200
    now[0] += TTL - 0.001
    assert seat_of(client) == {"seat_id": "A1", "status": "HELD", "held_by": "alice"}
    assert hold(client, "A1", "bob").status_code == 409


def test_hold_expires_exactly_at_ttl(client, now):
    assert hold(client, "A1", "alice").status_code == 200
    now[0] += TTL
    assert seat_of(client) == AVAILABLE_A1


def test_hold_stays_expired_long_after_ttl(client, now):
    hold(client, "A1", "alice")
    now[0] += TTL * 100
    assert seat_of(client) == AVAILABLE_A1


def test_expiry_only_affects_expired_seat(client, now):
    hold(client, "A1", "alice")
    now[0] += 30
    hold(client, "A2", "bob")
    now[0] += 30  # A1: 60초 경과, A2: 30초 경과
    assert seat_of(client, "A1") == AVAILABLE_A1
    assert seat_of(client, "A2") == {"seat_id": "A2", "status": "HELD", "held_by": "bob"}


def test_reserved_seat_never_expires(client, now):
    assert seat_of(client, "A5") == {"seat_id": "A5", "status": "RESERVED", "held_by": None}
    now[0] += TTL * 1000
    assert seat_of(client, "A5") == {"seat_id": "A5", "status": "RESERVED", "held_by": None}
    assert hold(client, "A5", "alice").status_code == 409


def test_confirmed_seat_never_expires(client, now):
    hold(client, "A1", "alice")
    assert confirm(client, "A1", "alice").status_code == 200
    now[0] += TTL * 1000
    assert seat_of(client) == {"seat_id": "A1", "status": "RESERVED", "held_by": None}


# ---------- 만료 후 재선점 ----------

def test_other_user_can_hold_after_expiry(client, now):
    hold(client, "A1", "alice")
    now[0] += TTL
    r = hold(client, "A1", "bob")
    assert r.status_code == 200
    assert r.json() == {"seat_id": "A1", "status": "HELD", "held_by": "bob"}


def test_original_holder_can_rehold_after_expiry(client, now):
    hold(client, "A1", "alice")
    now[0] += TTL
    r = hold(client, "A1", "alice")
    assert r.status_code == 200
    assert r.json() == {"seat_id": "A1", "status": "HELD", "held_by": "alice"}


def test_rehold_restarts_ttl_from_new_t0(client, now):
    hold(client, "A1", "alice")
    now[0] += TTL
    assert hold(client, "A1", "bob").status_code == 200
    now[0] += TTL - 0.001
    assert seat_of(client) == {"seat_id": "A1", "status": "HELD", "held_by": "bob"}
    now[0] += 0.001
    assert seat_of(client) == AVAILABLE_A1


def test_failed_hold_does_not_extend_ttl(client, now):
    hold(client, "A1", "alice")
    now[0] += 30
    assert hold(client, "A1", "bob").status_code == 409
    assert hold(client, "A1", "alice").status_code == 409
    now[0] += 30  # 최초 선점 기준 60초
    assert seat_of(client) == AVAILABLE_A1


# ---------- confirm ----------

def test_confirm_success(client):
    hold(client, "A1", "alice")
    r = confirm(client, "A1", "alice")
    assert r.status_code == 200
    assert r.json() == {"seat_id": "A1", "status": "RESERVED", "held_by": None}
    assert seat_of(client) == {"seat_id": "A1", "status": "RESERVED", "held_by": None}


def test_confirm_just_before_ttl_succeeds(client, now):
    hold(client, "A1", "alice")
    now[0] += TTL - 0.001
    r = confirm(client, "A1", "alice")
    assert r.status_code == 200
    assert r.json()["status"] == "RESERVED"


def test_confirm_at_ttl_expired_409(client, now):
    hold(client, "A1", "alice")
    now[0] += TTL
    r = confirm(client, "A1", "alice")
    assert r.status_code == 409
    assert r.json() == NOT_HELD
    assert seat_of(client) == AVAILABLE_A1


def test_confirm_available_409(client):
    r = confirm(client, "A1", "alice")
    assert r.status_code == 409
    assert r.json() == NOT_HELD
    assert seat_of(client) == AVAILABLE_A1


def test_confirm_other_users_hold_409(client):
    hold(client, "A1", "alice")
    r = confirm(client, "A1", "bob")
    assert r.status_code == 409
    assert r.json() == NOT_HELD
    assert seat_of(client) == {"seat_id": "A1", "status": "HELD", "held_by": "alice"}


def test_confirm_already_reserved_409(client):
    r = confirm(client, "A5", "alice")
    assert r.status_code == 409
    assert r.json() == NOT_HELD
    assert seat_of(client, "A5") == {"seat_id": "A5", "status": "RESERVED", "held_by": None}


def test_confirm_twice_second_409(client):
    hold(client, "A1", "alice")
    assert confirm(client, "A1", "alice").status_code == 200
    r = confirm(client, "A1", "alice")
    assert r.status_code == 409
    assert r.json() == NOT_HELD
    assert seat_of(client)["status"] == "RESERVED"


def test_confirm_unknown_concert_404(client):
    r = confirm(client, "A1", "alice", concert_id=999)
    assert r.status_code == 404
    assert r.json() == {"detail": "concert not found"}


def test_confirm_unknown_seat_404(client):
    r = confirm(client, "Z9", "alice")
    assert r.status_code == 404
    assert r.json() == {"detail": "seat not found"}


def test_confirm_missing_user_id_422(client):
    hold(client, "A1", "alice")
    assert client.post("/concerts/1/seats/A1/confirm", json={}).status_code == 422
    assert seat_of(client)["status"] == "HELD"


def test_confirm_missing_body_422(client):
    assert client.post("/concerts/1/seats/A1/confirm").status_code == 422


def test_confirm_empty_user_id_422(client):
    hold(client, "A1", "alice")
    r = client.post("/concerts/1/seats/A1/confirm", json={"user_id": ""})
    assert r.status_code == 422
    assert seat_of(client)["status"] == "HELD"


@pytest.mark.parametrize("bad", [123, None, ["a"], {"x": 1}])
def test_confirm_non_string_user_id_422(client, bad):
    hold(client, "A1", "alice")
    r = client.post("/concerts/1/seats/A1/confirm", json={"user_id": bad})
    assert r.status_code == 422
    assert seat_of(client)["status"] == "HELD"


# ---------- release ----------

def test_release_success(client):
    hold(client, "A1", "alice")
    r = release(client, "A1", "alice")
    assert r.status_code == 200
    assert r.json() == AVAILABLE_A1
    assert seat_of(client) == AVAILABLE_A1


def test_release_lets_other_user_hold_immediately(client):
    hold(client, "A1", "alice")
    assert release(client, "A1", "alice").status_code == 200
    r = hold(client, "A1", "bob")
    assert r.status_code == 200
    assert r.json() == {"seat_id": "A1", "status": "HELD", "held_by": "bob"}


def test_release_just_before_ttl_succeeds(client, now):
    hold(client, "A1", "alice")
    now[0] += TTL - 0.001
    assert release(client, "A1", "alice").status_code == 200
    assert seat_of(client) == AVAILABLE_A1


def test_release_at_ttl_expired_409(client, now):
    hold(client, "A1", "alice")
    now[0] += TTL
    r = release(client, "A1", "alice")
    assert r.status_code == 409
    assert r.json() == NOT_HELD


def test_release_available_409(client):
    r = release(client, "A1", "alice")
    assert r.status_code == 409
    assert r.json() == NOT_HELD
    assert seat_of(client) == AVAILABLE_A1


def test_release_other_users_hold_409(client):
    hold(client, "A1", "alice")
    r = release(client, "A1", "bob")
    assert r.status_code == 409
    assert r.json() == NOT_HELD
    assert seat_of(client) == {"seat_id": "A1", "status": "HELD", "held_by": "alice"}


def test_release_reserved_409(client):
    r = release(client, "A5", "alice")
    assert r.status_code == 409
    assert r.json() == NOT_HELD
    assert seat_of(client, "A5") == {"seat_id": "A5", "status": "RESERVED", "held_by": None}


def test_release_confirmed_seat_409(client):
    hold(client, "A1", "alice")
    confirm(client, "A1", "alice")
    r = release(client, "A1", "alice")
    assert r.status_code == 409
    assert r.json() == NOT_HELD
    assert seat_of(client)["status"] == "RESERVED"


def test_release_twice_second_409(client):
    hold(client, "A1", "alice")
    assert release(client, "A1", "alice").status_code == 200
    r = release(client, "A1", "alice")
    assert r.status_code == 409
    assert r.json() == NOT_HELD


def test_release_unknown_concert_404(client):
    r = release(client, "A1", "alice", concert_id=999)
    assert r.status_code == 404
    assert r.json() == {"detail": "concert not found"}


def test_release_unknown_seat_404(client):
    r = release(client, "Z9", "alice")
    assert r.status_code == 404
    assert r.json() == {"detail": "seat not found"}


def test_release_missing_user_id_422(client):
    hold(client, "A1", "alice")
    assert client.post("/concerts/1/seats/A1/release", json={}).status_code == 422
    assert seat_of(client)["status"] == "HELD"


def test_release_missing_body_422(client):
    assert client.post("/concerts/1/seats/A1/release").status_code == 422


def test_release_empty_user_id_422(client):
    hold(client, "A1", "alice")
    r = client.post("/concerts/1/seats/A1/release", json={"user_id": ""})
    assert r.status_code == 422
    assert seat_of(client)["status"] == "HELD"


@pytest.mark.parametrize("bad", [123, None, ["a"], {"x": 1}])
def test_release_non_string_user_id_422(client, bad):
    hold(client, "A1", "alice")
    r = client.post("/concerts/1/seats/A1/release", json={"user_id": bad})
    assert r.status_code == 422
    assert seat_of(client)["status"] == "HELD"


# ---------- 좌석 객체 모양 (필드 추가 금지) ----------

def test_seat_object_keys_unchanged(client):
    hold(client, "A1", "alice")
    expected = {"seat_id", "status", "held_by"}
    assert set(hold(client, "A2", "bob").json()) == expected
    assert set(confirm(client, "A1", "alice").json()) == expected
    assert set(release(client, "A2", "bob").json()) == expected
    for s in client.get("/concerts/1/seats").json()["seats"]:
        assert set(s) == expected


# ---------- 기본 인자 create_app() ----------

def test_default_create_app_supports_confirm_and_release():
    c = TestClient(create_app())
    assert hold(c, "A1", "alice").status_code == 200
    assert confirm(c, "A1", "alice").json() == {
        "seat_id": "A1", "status": "RESERVED", "held_by": None,
    }
    assert hold(c, "A2", "bob").status_code == 200
    assert release(c, "A2", "bob").json() == {
        "seat_id": "A2", "status": "AVAILABLE", "held_by": None,
    }


def test_default_create_app_hold_not_expired_quickly():
    # 기본 TTL 300초 — 테스트 실행 시간 안에는 만료되지 않는다.
    c = TestClient(create_app())
    assert hold(c, "A1", "alice").status_code == 200
    assert seat_of(c) == {"seat_id": "A1", "status": "HELD", "held_by": "alice"}
    assert confirm(c, "A1", "alice").status_code == 200


def test_default_ttl_is_300_seconds(now):
    c = TestClient(create_app(clock=lambda: now[0]))
    hold(c, "A1", "alice")
    now[0] += 299.999
    assert seat_of(c)["status"] == "HELD"
    now[0] += 0.001
    assert seat_of(c) == AVAILABLE_A1


def test_ttl_is_configurable(now):
    c = TestClient(create_app(clock=lambda: now[0], hold_ttl_seconds=5))
    hold(c, "A1", "alice")
    now[0] += 4.999
    assert seat_of(c)["status"] == "HELD"
    now[0] += 0.001
    assert seat_of(c) == AVAILABLE_A1


def test_apps_do_not_share_clock_or_state(now):
    other_now = [1000.0]
    c1 = TestClient(create_app(clock=lambda: now[0], hold_ttl_seconds=TTL))
    c2 = TestClient(create_app(clock=lambda: other_now[0], hold_ttl_seconds=TTL))
    hold(c1, "A1", "alice")
    hold(c2, "A1", "bob")
    now[0] += TTL
    assert seat_of(c1) == AVAILABLE_A1
    assert seat_of(c2) == {"seat_id": "A1", "status": "HELD", "held_by": "bob"}


# ---------- 동시성 ----------

def test_concurrent_confirms_same_user_exactly_one_wins(client):
    hold(client, "A1", "alice")
    n = 20
    barrier = threading.Barrier(n)

    def attempt(_):
        barrier.wait()
        return confirm(client, "A1", "alice").status_code

    with ThreadPoolExecutor(max_workers=n) as ex:
        codes = list(ex.map(attempt, range(n)))

    assert codes.count(200) == 1
    assert codes.count(409) == n - 1
    assert seat_of(client) == {"seat_id": "A1", "status": "RESERVED", "held_by": None}


def test_concurrent_holds_on_expired_seat_exactly_one_wins(client, now):
    hold(client, "A1", "old")
    now[0] += TTL  # 만료
    n = 20
    barrier = threading.Barrier(n)

    def attempt(i):
        barrier.wait()
        return i, hold(client, "A1", f"user{i}").status_code

    with ThreadPoolExecutor(max_workers=n) as ex:
        results = list(ex.map(attempt, range(n)))

    codes = [c for _, c in results]
    winners = [i for i, c in results if c == 200]
    assert codes.count(200) == 1
    assert codes.count(409) == n - 1
    assert seat_of(client) == {
        "seat_id": "A1", "status": "HELD", "held_by": f"user{winners[0]}",
    }


def test_concurrent_confirm_and_release_exactly_one_wins():
    for _ in range(10):
        now = [1000.0]
        c = TestClient(create_app(clock=lambda: now[0], hold_ttl_seconds=TTL))
        hold(c, "A1", "alice")
        barrier = threading.Barrier(2)

        def run(op):
            barrier.wait()
            return op, op(c, "A1", "alice").status_code

        with ThreadPoolExecutor(max_workers=2) as ex:
            results = dict(ex.map(run, [confirm, release]))

        assert sorted(results.values()) == [200, 409]
        if results[confirm] == 200:
            assert seat_of(c) == {"seat_id": "A1", "status": "RESERVED", "held_by": None}
        else:
            assert seat_of(c) == AVAILABLE_A1


def test_concurrent_confirm_and_release_repeated_rounds_with_many_threads(client):
    # 같은 선점자가 confirm/release를 10개씩 동시에 → 성공은 전체에서 정확히 1개.
    hold(client, "A1", "alice")
    n = 20
    barrier = threading.Barrier(n)

    def attempt(i):
        barrier.wait()
        op = confirm if i % 2 == 0 else release
        return op, op(client, "A1", "alice").status_code

    with ThreadPoolExecutor(max_workers=n) as ex:
        results = list(ex.map(attempt, range(n)))

    ok = [op for op, code in results if code == 200]
    assert len(ok) == 1
    assert all(code in (200, 409) for _, code in results)
    expected = (
        {"seat_id": "A1", "status": "RESERVED", "held_by": None}
        if ok[0] is confirm
        else AVAILABLE_A1
    )
    assert seat_of(client) == expected

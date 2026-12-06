"""슬라이스 3: 대기열 입장·예약 조회 (docs/slices/slice-03-waiting-queue-reservations.md)."""
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from backend.app.main import create_app

TTL = 60


def make_client(admit_limit=None, now=None):
    now = now if now is not None else [1000.0]
    app = create_app(clock=lambda: now[0], hold_ttl_seconds=TTL, admit_limit=admit_limit)
    return TestClient(app), now


@pytest.fixture
def gated():
    """admit_limit=2 — 게이트 켜짐."""
    return make_client(admit_limit=2)


@pytest.fixture
def client(gated):
    return gated[0]


def entry(user_id, status, position, concert_id=1):
    return {"concert_id": concert_id, "user_id": user_id, "status": status, "position": position}


def join(c, user_id, concert_id=1):
    return c.post(f"/concerts/{concert_id}/queue", json={"user_id": user_id})


def status_of(c, user_id, concert_id=1):
    return c.get(f"/concerts/{concert_id}/queue/{user_id}")


def leave(c, user_id, concert_id=1):
    return c.delete(f"/concerts/{concert_id}/queue/{user_id}")


def hold(c, seat_id, user_id, concert_id=1):
    return c.post(f"/concerts/{concert_id}/seats/{seat_id}/hold", json={"user_id": user_id})


def confirm(c, seat_id, user_id, concert_id=1):
    return c.post(f"/concerts/{concert_id}/seats/{seat_id}/confirm", json={"user_id": user_id})


def release(c, seat_id, user_id, concert_id=1):
    return c.post(f"/concerts/{concert_id}/seats/{seat_id}/release", json={"user_id": user_id})


def reservations(c, user_id):
    return c.get(f"/users/{user_id}/reservations")


def seat_of(c, seat_id):
    seats = c.get("/concerts/1/seats").json()["seats"]
    return next(s for s in seats if s["seat_id"] == seat_id)


# ---------- 참가 ----------

def test_join_with_free_slot_is_admitted(client):
    r = join(client, "u1")
    assert r.status_code == 200
    assert r.json() == entry("u1", "ADMITTED", None)


def test_join_when_full_is_waiting_in_fifo_order(client):
    join(client, "u1")
    join(client, "u2")
    r3 = join(client, "u3")
    r4 = join(client, "u4")
    assert r3.status_code == 200
    assert r3.json() == entry("u3", "WAITING", 1)
    assert r4.json() == entry("u4", "WAITING", 2)


def test_join_entry_has_exact_keys(client):
    assert set(join(client, "u1").json()) == {"concert_id", "user_id", "status", "position"}


def test_join_is_idempotent_for_admitted(client):
    join(client, "u1")
    r = join(client, "u1")
    assert r.status_code == 200
    assert r.json() == entry("u1", "ADMITTED", None)
    # 새 항목이 생기지 않았으므로 자리는 하나만 쓴다
    assert join(client, "u2").json() == entry("u2", "ADMITTED", None)
    assert join(client, "u3").json() == entry("u3", "WAITING", 1)


def test_join_is_idempotent_for_waiting_and_keeps_position(client):
    join(client, "u1")
    join(client, "u2")
    join(client, "u3")
    join(client, "u4")
    r = join(client, "u3")
    assert r.status_code == 200
    assert r.json() == entry("u3", "WAITING", 1)
    assert join(client, "u5").json() == entry("u5", "WAITING", 3)


def test_join_unknown_concert_404(client):
    r = join(client, "u1", concert_id=999)
    assert r.status_code == 404
    assert r.json() == {"detail": "concert not found"}


def test_join_missing_user_id_422(client):
    assert client.post("/concerts/1/queue", json={}).status_code == 422


def test_join_missing_body_422(client):
    assert client.post("/concerts/1/queue").status_code == 422


def test_join_empty_user_id_422(client):
    assert client.post("/concerts/1/queue", json={"user_id": ""}).status_code == 422


@pytest.mark.parametrize("bad", [123, None, ["a"], {"x": 1}])
def test_join_non_string_user_id_422(client, bad):
    assert client.post("/concerts/1/queue", json={"user_id": bad}).status_code == 422


def test_failed_join_does_not_take_a_slot(client):
    client.post("/concerts/1/queue", json={"user_id": ""})
    assert join(client, "u1").json() == entry("u1", "ADMITTED", None)


# ---------- 조회 ----------

def test_get_queue_status_admitted(client):
    join(client, "u1")
    r = status_of(client, "u1")
    assert r.status_code == 200
    assert r.json() == entry("u1", "ADMITTED", None)


def test_get_queue_status_position_computed_at_query_time(client):
    for u in ("u1", "u2", "u3", "u4", "u5"):
        join(client, u)
    assert status_of(client, "u3").json() == entry("u3", "WAITING", 1)
    assert status_of(client, "u4").json() == entry("u4", "WAITING", 2)
    assert status_of(client, "u5").json() == entry("u5", "WAITING", 3)
    leave(client, "u3")  # 대기 중인 앞사람이 나가면 순번이 당겨진다
    assert status_of(client, "u4").json() == entry("u4", "WAITING", 1)
    assert status_of(client, "u5").json() == entry("u5", "WAITING", 2)


def test_get_queue_unknown_concert_404(client):
    r = status_of(client, "u1", concert_id=999)
    assert r.status_code == 404
    assert r.json() == {"detail": "concert not found"}


def test_get_queue_user_not_in_queue_404(client):
    r = status_of(client, "ghost")
    assert r.status_code == 404
    assert r.json() == {"detail": "not in queue"}


# ---------- 나가기 ----------

def test_leave_returns_204_without_body(client):
    join(client, "u1")
    r = leave(client, "u1")
    assert r.status_code == 204
    assert r.content == b""
    assert status_of(client, "u1").status_code == 404


def test_leave_admitted_promotes_first_waiting(client):
    for u in ("u1", "u2", "u3", "u4"):
        join(client, u)
    assert leave(client, "u1").status_code == 204
    assert status_of(client, "u3").json() == entry("u3", "ADMITTED", None)
    assert status_of(client, "u4").json() == entry("u4", "WAITING", 1)
    assert status_of(client, "u2").json() == entry("u2", "ADMITTED", None)


def test_leave_waiting_does_not_promote_and_pulls_up_followers(client):
    for u in ("u1", "u2", "u3", "u4", "u5"):
        join(client, u)
    assert leave(client, "u3").status_code == 204
    assert status_of(client, "u1").json()["status"] == "ADMITTED"
    assert status_of(client, "u2").json()["status"] == "ADMITTED"
    assert status_of(client, "u4").json() == entry("u4", "WAITING", 1)
    assert status_of(client, "u5").json() == entry("u5", "WAITING", 2)


def test_leave_unknown_concert_404(client):
    r = leave(client, "u1", concert_id=999)
    assert r.status_code == 404
    assert r.json() == {"detail": "concert not found"}


def test_leave_not_in_queue_404(client):
    r = leave(client, "ghost")
    assert r.status_code == 404
    assert r.json() == {"detail": "not in queue"}


def test_leave_twice_second_404(client):
    join(client, "u1")
    assert leave(client, "u1").status_code == 204
    r = leave(client, "u1")
    assert r.status_code == 404
    assert r.json() == {"detail": "not in queue"}


def test_leave_twice_does_not_promote_twice(client):
    for u in ("u1", "u2", "u3", "u4"):
        join(client, u)
    leave(client, "u1")
    leave(client, "u1")
    assert status_of(client, "u3").json()["status"] == "ADMITTED"
    assert status_of(client, "u4").json() == entry("u4", "WAITING", 1)


def test_rejoin_after_leaving_goes_to_back(client):
    for u in ("u1", "u2", "u3"):
        join(client, u)
    leave(client, "u1")  # u3 승격
    r = join(client, "u1")
    assert r.json() == entry("u1", "WAITING", 1)


def test_leave_keeps_existing_held_seat(client):
    join(client, "u1")
    assert hold(client, "A1", "u1").status_code == 200
    assert leave(client, "u1").status_code == 204
    assert seat_of(client, "A1") == {"seat_id": "A1", "status": "HELD", "held_by": "u1"}


def test_leaver_can_still_confirm_held_seat_without_gate(gated):
    c, _ = gated
    join(c, "u1")
    hold(c, "A1", "u1")
    leave(c, "u1")
    r = confirm(c, "A1", "u1")
    assert r.status_code == 200
    assert r.json() == {"seat_id": "A1", "status": "RESERVED", "held_by": None}


def test_leaver_held_seat_still_expires_by_ttl(gated):
    c, now = gated
    join(c, "u1")
    hold(c, "A1", "u1")
    leave(c, "u1")
    now[0] += TTL
    assert seat_of(c, "A1") == {"seat_id": "A1", "status": "AVAILABLE", "held_by": None}


def test_leaver_can_release_without_gate(gated):
    c, _ = gated
    join(c, "u1")
    hold(c, "A1", "u1")
    leave(c, "u1")
    assert release(c, "A1", "u1").status_code == 200


# ---------- 게이트 (admit_limit 정수) ----------

def test_hold_by_admitted_user_ok(client):
    join(client, "u1")
    r = hold(client, "A1", "u1")
    assert r.status_code == 200
    assert r.json() == {"seat_id": "A1", "status": "HELD", "held_by": "u1"}


def test_hold_by_user_not_in_queue_403(client):
    r = hold(client, "A1", "stranger")
    assert r.status_code == 403
    assert r.json() == {"detail": "user not admitted"}
    assert seat_of(client, "A1") == {"seat_id": "A1", "status": "AVAILABLE", "held_by": None}


def test_hold_by_waiting_user_403(client):
    for u in ("u1", "u2", "u3"):
        join(client, u)
    r = hold(client, "A1", "u3")
    assert r.status_code == 403
    assert r.json() == {"detail": "user not admitted"}
    assert seat_of(client, "A1")["status"] == "AVAILABLE"


def test_hold_after_promotion_allowed(client):
    for u in ("u1", "u2", "u3"):
        join(client, u)
    assert hold(client, "A1", "u3").status_code == 403
    leave(client, "u1")
    assert hold(client, "A1", "u3").status_code == 200


def test_hold_after_leaving_queue_403(client):
    join(client, "u1")
    leave(client, "u1")
    r = hold(client, "A1", "u1")
    assert r.status_code == 403
    assert r.json() == {"detail": "user not admitted"}


def test_gate_check_order_unknown_concert_before_403(client):
    r = hold(client, "A1", "stranger", concert_id=999)
    assert r.status_code == 404
    assert r.json() == {"detail": "concert not found"}


def test_gate_check_order_unknown_seat_before_403(client):
    r = hold(client, "Z9", "stranger")
    assert r.status_code == 404
    assert r.json() == {"detail": "seat not found"}


def test_gate_check_order_403_before_409_available_seat_state(client):
    join(client, "u1")
    hold(client, "A1", "u1")
    # 좌석이 이미 HELD여도 비입장자는 409가 아니라 403
    r = hold(client, "A1", "stranger")
    assert r.status_code == 403
    assert r.json() == {"detail": "user not admitted"}
    # 시드 RESERVED 좌석도 마찬가지
    r = hold(client, "A5", "stranger")
    assert r.status_code == 403


def test_admitted_user_gets_409_when_seat_taken(client):
    join(client, "u1")
    join(client, "u2")
    hold(client, "A1", "u1")
    r = hold(client, "A1", "u2")
    assert r.status_code == 409
    assert r.json() == {"detail": "seat not available"}


def test_admitted_user_gets_409_on_reserved_seat(client):
    join(client, "u1")
    r = hold(client, "A5", "u1")
    assert r.status_code == 409
    assert r.json() == {"detail": "seat not available"}


def test_hold_422_still_applies_with_gate(client):
    assert client.post("/concerts/1/seats/A1/hold", json={}).status_code == 422


def test_gate_not_applied_to_confirm_and_release_error_paths(client):
    # 대기열에 없는 사용자의 confirm/release는 403이 아니라 슬라이스 2의 409
    r1 = confirm(client, "A1", "stranger")
    r2 = release(client, "A1", "stranger")
    assert r1.status_code == 409 and r1.json() == {"detail": "seat not held by user"}
    assert r2.status_code == 409 and r2.json() == {"detail": "seat not held by user"}


def test_admit_limit_one_admits_exactly_one():
    c, _ = make_client(admit_limit=1)
    assert join(c, "u1").json() == entry("u1", "ADMITTED", None)
    assert join(c, "u2").json() == entry("u2", "WAITING", 1)


# ---------- 게이트 꺼짐 (admit_limit=None) ----------

def test_gate_off_everyone_admitted_immediately():
    c, _ = make_client(admit_limit=None)
    for i in range(30):
        r = join(c, f"u{i}")
        assert r.status_code == 200
        assert r.json() == entry(f"u{i}", "ADMITTED", None)


def test_gate_off_hold_works_without_queue():
    c, _ = make_client(admit_limit=None)
    r = hold(c, "A1", "stranger")
    assert r.status_code == 200
    assert r.json() == {"seat_id": "A1", "status": "HELD", "held_by": "stranger"}


def test_gate_off_default_create_app_hold_works_without_queue():
    c = TestClient(create_app())
    assert hold(c, "A1", "stranger").status_code == 200


def test_gate_off_queue_api_still_works():
    c, _ = make_client(admit_limit=None)
    join(c, "u1")
    assert status_of(c, "u1").json() == entry("u1", "ADMITTED", None)
    assert leave(c, "u1").status_code == 204
    assert status_of(c, "u1").status_code == 404


def test_gate_off_confirm_removes_queued_user_from_queue():
    c, _ = make_client(admit_limit=None)
    join(c, "u1")
    hold(c, "A1", "u1")
    assert confirm(c, "A1", "u1").status_code == 200
    r = status_of(c, "u1")
    assert r.status_code == 404
    assert r.json() == {"detail": "not in queue"}


def test_gate_off_confirm_without_queue_membership_still_ok():
    c, _ = make_client(admit_limit=None)
    hold(c, "A1", "u1")
    assert confirm(c, "A1", "u1").status_code == 200


def test_gate_off_slice2_expiry_still_works():
    c, now = make_client(admit_limit=None)
    hold(c, "A1", "u1")
    now[0] += TTL
    assert seat_of(c, "A1") == {"seat_id": "A1", "status": "AVAILABLE", "held_by": None}


# ---------- confirm 시 자동 퇴장·승격 ----------

def test_confirm_auto_leaves_queue_and_promotes_next(client):
    for u in ("u1", "u2", "u3", "u4"):
        join(client, u)
    hold(client, "A1", "u1")
    assert confirm(client, "A1", "u1").status_code == 200
    r = status_of(client, "u1")
    assert r.status_code == 404
    assert r.json() == {"detail": "not in queue"}
    assert status_of(client, "u3").json() == entry("u3", "ADMITTED", None)
    assert status_of(client, "u4").json() == entry("u4", "WAITING", 1)


def test_confirm_failure_does_not_leave_queue(client):
    for u in ("u1", "u2", "u3"):
        join(client, u)
    # u2는 선점하지 않았으므로 confirm 409 → 대기열 유지, 승격 없음
    assert confirm(client, "A1", "u2").status_code == 409
    assert status_of(client, "u2").json() == entry("u2", "ADMITTED", None)
    assert status_of(client, "u3").json() == entry("u3", "WAITING", 1)


def test_confirm_expired_does_not_leave_queue(gated):
    c, now = gated
    for u in ("u1", "u2", "u3"):
        join(c, u)
    hold(c, "A1", "u1")
    now[0] += TTL
    assert confirm(c, "A1", "u1").status_code == 409
    assert status_of(c, "u1").json() == entry("u1", "ADMITTED", None)
    assert status_of(c, "u3").json() == entry("u3", "WAITING", 1)


def test_release_does_not_leave_queue(client):
    for u in ("u1", "u2", "u3"):
        join(client, u)
    hold(client, "A1", "u1")
    assert release(client, "A1", "u1").status_code == 200
    assert status_of(client, "u1").json() == entry("u1", "ADMITTED", None)
    assert status_of(client, "u3").json() == entry("u3", "WAITING", 1)


def test_hold_expiry_does_not_leave_queue(gated):
    c, now = gated
    for u in ("u1", "u2", "u3"):
        join(c, u)
    hold(c, "A1", "u1")
    now[0] += TTL
    assert status_of(c, "u1").json() == entry("u1", "ADMITTED", None)
    assert status_of(c, "u3").json() == entry("u3", "WAITING", 1)


def test_confirmed_user_cannot_hold_again_without_rejoining(client):
    join(client, "u1")
    hold(client, "A1", "u1")
    confirm(client, "A1", "u1")
    r = hold(client, "A2", "u1")
    assert r.status_code == 403
    assert r.json() == {"detail": "user not admitted"}
    assert join(client, "u1").json() == entry("u1", "ADMITTED", None)
    assert hold(client, "A2", "u1").status_code == 200


# ---------- 예약 조회 ----------

def test_reservations_empty_for_unknown_user(client):
    r = reservations(client, "nobody")
    assert r.status_code == 200
    assert r.json() == {"user_id": "nobody", "reservations": []}


def test_reservations_after_confirm(client):
    join(client, "u1")
    hold(client, "A2", "u1")
    confirm(client, "A2", "u1")
    r = reservations(client, "u1")
    assert r.status_code == 200
    assert r.json() == {"user_id": "u1", "reservations": [{"concert_id": 1, "seat_id": "A2"}]}


def test_reservations_in_confirm_order(client):
    join(client, "u1")
    hold(client, "A3", "u1")
    hold(client, "A1", "u1")
    confirm(client, "A3", "u1")
    # confirm으로 퇴장했으므로 이어서 선점하려면 재참가
    join(client, "u1")
    confirm(client, "A1", "u1")
    assert reservations(client, "u1").json()["reservations"] == [
        {"concert_id": 1, "seat_id": "A3"},
        {"concert_id": 1, "seat_id": "A1"},
    ]


def test_reservations_confirm_order_is_not_hold_order_or_seat_order(client):
    join(client, "u1")
    hold(client, "A1", "u1")
    hold(client, "A2", "u1")
    confirm(client, "A2", "u1")
    join(client, "u1")
    confirm(client, "A1", "u1")
    assert reservations(client, "u1").json()["reservations"] == [
        {"concert_id": 1, "seat_id": "A2"},
        {"concert_id": 1, "seat_id": "A1"},
    ]


def test_reservations_are_per_user(client):
    join(client, "u1")
    join(client, "u2")
    hold(client, "A1", "u1")
    hold(client, "A2", "u2")
    confirm(client, "A1", "u1")
    confirm(client, "A2", "u2")
    assert reservations(client, "u1").json()["reservations"] == [{"concert_id": 1, "seat_id": "A1"}]
    assert reservations(client, "u2").json()["reservations"] == [{"concert_id": 1, "seat_id": "A2"}]


def test_reservations_exclude_seed_reserved_seat(client):
    assert seat_of(client, "A5")["status"] == "RESERVED"
    for u in ("u1", "u2", "nobody"):
        assert reservations(client, u).json()["reservations"] == []


def test_reservations_exclude_held_not_confirmed(client):
    join(client, "u1")
    hold(client, "A1", "u1")
    assert reservations(client, "u1").json()["reservations"] == []


def test_reservations_exclude_released_and_expired(gated):
    c, now = gated
    join(c, "u1")
    hold(c, "A1", "u1")
    release(c, "A1", "u1")
    hold(c, "A2", "u1")
    now[0] += TTL
    assert confirm(c, "A2", "u1").status_code == 409
    assert reservations(c, "u1").json()["reservations"] == []


def test_reservations_exclude_failed_confirms(client):
    join(client, "u1")
    join(client, "u2")
    hold(client, "A1", "u1")
    assert confirm(client, "A1", "u2").status_code == 409
    assert reservations(client, "u2").json()["reservations"] == []
    assert reservations(client, "u1").json()["reservations"] == []


def test_reservation_entries_have_exact_keys(client):
    join(client, "u1")
    hold(client, "A1", "u1")
    confirm(client, "A1", "u1")
    body = reservations(client, "u1").json()
    assert set(body) == {"user_id", "reservations"}
    assert set(body["reservations"][0]) == {"concert_id", "seat_id"}


def test_reservations_work_with_gate_off_and_default_app():
    c = TestClient(create_app())
    hold(c, "A1", "u1")
    confirm(c, "A1", "u1")
    assert reservations(c, "u1").json() == {
        "user_id": "u1",
        "reservations": [{"concert_id": 1, "seat_id": "A1"}],
    }


def test_apps_do_not_share_queue_or_reservations():
    c1, _ = make_client(admit_limit=1)
    c2, _ = make_client(admit_limit=1)
    join(c1, "u1")
    hold(c1, "A1", "u1")
    confirm(c1, "A1", "u1")
    assert status_of(c2, "u1").status_code == 404
    assert reservations(c2, "u1").json()["reservations"] == []
    assert join(c2, "u9").json() == entry("u9", "ADMITTED", None)


def test_seat_object_shape_unchanged_with_gate(client):
    join(client, "u1")
    assert set(hold(client, "A1", "u1").json()) == {"seat_id", "status", "held_by"}
    for s in client.get("/concerts/1/seats").json()["seats"]:
        assert set(s) == {"seat_id", "status", "held_by"}


# ---------- 기존 인자 호환 ----------

def test_create_app_accepts_admit_limit_alone():
    c = TestClient(create_app(admit_limit=2))
    assert join(c, "u1").json() == entry("u1", "ADMITTED", None)


def test_create_app_explicit_none_matches_default_behavior():
    c = TestClient(create_app(admit_limit=None))
    assert hold(c, "A1", "u1").status_code == 200
    assert hold(c, "A1", "u2").status_code == 409


# ---------- 동시성 ----------

def test_concurrent_joins_admit_exactly_limit_and_positions_are_exact():
    c, _ = make_client(admit_limit=3)
    n = 20
    barrier = threading.Barrier(n)

    def attempt(i):
        barrier.wait()
        r = join(c, f"user{i}")
        return r.status_code, r.json()

    with ThreadPoolExecutor(max_workers=n) as ex:
        results = list(ex.map(attempt, range(n)))

    assert all(code == 200 for code, _ in results)
    admitted = [b for _, b in results if b["status"] == "ADMITTED"]
    waiting = [b for _, b in results if b["status"] == "WAITING"]
    assert len(admitted) == 3
    assert len(waiting) == 17
    assert sorted(b["position"] for b in waiting) == list(range(1, 18))
    assert all(b["position"] is None for b in admitted)

    # 이후 GET으로 본 최종 상태도 같아야 한다
    final = [status_of(c, f"user{i}").json() for i in range(n)]
    assert sum(1 for b in final if b["status"] == "ADMITTED") == 3
    assert sorted(b["position"] for b in final if b["status"] == "WAITING") == list(range(1, 18))


def test_concurrent_joins_repeated_rounds_never_exceed_limit():
    for _ in range(5):
        c, _ = make_client(admit_limit=3)
        n = 20
        barrier = threading.Barrier(n)

        def attempt(i):
            barrier.wait()
            return join(c, f"u{i}").json()["status"]

        with ThreadPoolExecutor(max_workers=n) as ex:
            statuses = list(ex.map(attempt, range(n)))
        assert statuses.count("ADMITTED") == 3
        assert statuses.count("WAITING") == 17


def test_concurrent_duplicate_joins_create_single_entry():
    c, _ = make_client(admit_limit=1)
    join(c, "first")  # 유일한 자리를 차지
    n = 20
    barrier = threading.Barrier(n)

    def attempt(_):
        barrier.wait()
        r = join(c, "dup")
        return r.status_code, r.json()

    with ThreadPoolExecutor(max_workers=n) as ex:
        results = list(ex.map(attempt, range(n)))

    assert all(code == 200 for code, _ in results)
    assert all(b == entry("dup", "WAITING", 1) for _, b in results)
    # 중복 항목이 없으므로 다음 사용자의 순번은 2
    assert join(c, "next").json() == entry("next", "WAITING", 2)


def test_concurrent_leave_and_confirm_promote_only_once():
    c, _ = make_client(admit_limit=1)
    join(c, "u1")
    join(c, "u2")
    join(c, "u3")
    assert hold(c, "A1", "u1").status_code == 200

    n = 20
    barrier = threading.Barrier(n)

    def attempt(i):
        barrier.wait()
        if i % 2 == 0:
            return "leave", leave(c, "u1").status_code
        return "confirm", confirm(c, "A1", "u1").status_code

    with ThreadPoolExecutor(max_workers=n) as ex:
        results = list(ex.map(attempt, range(n)))

    confirms = [code for kind, code in results if kind == "confirm"]
    leaves = [code for kind, code in results if kind == "leave"]
    assert confirms.count(200) == 1
    assert confirms.count(409) == len(confirms) - 1
    assert leaves.count(204) <= 1
    assert all(code in (204, 404) for code in leaves)

    # 승격은 한 번만: u2만 ADMITTED, u3는 WAITING 1번, u1은 대기열에 없음
    assert status_of(c, "u1").status_code == 404
    assert status_of(c, "u2").json() == entry("u2", "ADMITTED", None)
    assert status_of(c, "u3").json() == entry("u3", "WAITING", 1)
    assert seat_of(c, "A1") == {"seat_id": "A1", "status": "RESERVED", "held_by": None}
    assert reservations(c, "u1").json()["reservations"] == [{"concert_id": 1, "seat_id": "A1"}]


def test_concurrent_leave_and_confirm_repeated_rounds_admitted_never_exceeds_limit():
    for _ in range(5):
        c, _ = make_client(admit_limit=1)
        for u in ("u1", "u2", "u3", "u4"):
            join(c, u)
        hold(c, "A1", "u1")
        n = 16
        barrier = threading.Barrier(n)

        def attempt(i):
            barrier.wait()
            return leave(c, "u1") if i % 2 == 0 else confirm(c, "A1", "u1")

        with ThreadPoolExecutor(max_workers=n) as ex:
            list(ex.map(attempt, range(n)))

        statuses = [status_of(c, u) for u in ("u1", "u2", "u3", "u4")]
        admitted = [r for r in statuses if r.status_code == 200 and r.json()["status"] == "ADMITTED"]
        assert len(admitted) == 1
        assert status_of(c, "u2").json()["status"] == "ADMITTED"


def test_concurrent_hold_by_admitted_and_waiting_users_respects_gate():
    c, _ = make_client(admit_limit=2)
    users = [f"u{i}" for i in range(10)]
    for u in users:
        join(c, u)  # u0,u1 ADMITTED / u2..u9 WAITING
    seats = ["A1", "A2", "A3", "A4"]
    n = len(users) * len(seats)
    barrier = threading.Barrier(n)

    def attempt(args):
        u, s = args
        barrier.wait()
        return u, hold(c, s, u).status_code

    with ThreadPoolExecutor(max_workers=n) as ex:
        results = list(ex.map(attempt, [(u, s) for u in users for s in seats]))

    for u, code in results:
        if u not in ("u0", "u1"):
            assert code == 403
    assert sum(1 for _, code in results if code == 200) == 4
    holders = {s["held_by"] for s in c.get("/concerts/1/seats").json()["seats"] if s["status"] == "HELD"}
    assert holders <= {"u0", "u1"}

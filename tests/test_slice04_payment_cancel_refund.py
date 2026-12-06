"""슬라이스 4: 결제·예약 확정 상태 전이·취소/환불 (docs/slices/slice-04-payment-cancel-refund.md)."""
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from backend.app.main import create_app

TTL = 60
OK = "tok_ok"
DECLINED = "tok_declined"
PRICE = 50000
RES_KEYS = {"reservation_id", "concert_id", "seat_id", "user_id", "status", "amount", "payment_status"}


def make_client(admit_limit=None, now=None):
    now = now if now is not None else [1000.0]
    app = create_app(clock=lambda: now[0], hold_ttl_seconds=TTL, admit_limit=admit_limit)
    return TestClient(app), now


@pytest.fixture
def plain():
    """게이트 꺼짐."""
    return make_client()


@pytest.fixture
def client(plain):
    return plain[0]


@pytest.fixture
def gated():
    """admit_limit=2 — 게이트 켜짐."""
    return make_client(admit_limit=2)


def entry(user_id, status, position, concert_id=1):
    return {"concert_id": concert_id, "user_id": user_id, "status": status, "position": position}


def join(c, user_id, concert_id=1):
    return c.post(f"/concerts/{concert_id}/queue", json={"user_id": user_id})


def status_of(c, user_id, concert_id=1):
    return c.get(f"/concerts/{concert_id}/queue/{user_id}")


def hold(c, seat_id, user_id, concert_id=1):
    return c.post(f"/concerts/{concert_id}/seats/{seat_id}/hold", json={"user_id": user_id})


def confirm(c, seat_id, user_id, concert_id=1):
    return c.post(f"/concerts/{concert_id}/seats/{seat_id}/confirm", json={"user_id": user_id})


def release(c, seat_id, user_id, concert_id=1):
    return c.post(f"/concerts/{concert_id}/seats/{seat_id}/release", json={"user_id": user_id})


def pay(c, seat_id, user_id, token=OK, concert_id=1):
    return c.post(
        f"/concerts/{concert_id}/seats/{seat_id}/payments",
        json={"user_id": user_id, "card_token": token},
    )


def get_res(c, rid):
    return c.get(f"/reservations/{rid}")


def cancel(c, rid, user_id):
    return c.post(f"/reservations/{rid}/cancel", json={"user_id": user_id})


def reservations(c, user_id):
    return c.get(f"/users/{user_id}/reservations")


def res_list(c, user_id):
    return reservations(c, user_id).json()["reservations"]


def seat_of(c, seat_id):
    seats = c.get("/concerts/1/seats").json()["seats"]
    return next(s for s in seats if s["seat_id"] == seat_id)


def item(seat_id, concert_id=1):
    return {"concert_id": concert_id, "seat_id": seat_id}


def available(seat_id):
    return {"seat_id": seat_id, "status": "AVAILABLE", "held_by": None}


def reserved(seat_id):
    return {"seat_id": seat_id, "status": "RESERVED", "held_by": None}


def held(seat_id, user_id):
    return {"seat_id": seat_id, "status": "HELD", "held_by": user_id}


def book(c, seat_id, user_id):
    """hold + pay 성공. 예약 객체를 돌려준다."""
    assert hold(c, seat_id, user_id).status_code == 200
    r = pay(c, seat_id, user_id)
    assert r.status_code == 201, r.text
    return r.json()


# ---------- 결제 승인 ----------

def test_pay_success_201_and_reservation_object(client):
    hold(client, "A2", "u1")
    r = pay(client, "A2", "u1")
    assert r.status_code == 201
    body = r.json()
    assert set(body) == RES_KEYS
    assert isinstance(body["reservation_id"], str) and body["reservation_id"]
    assert body["concert_id"] == 1
    assert body["seat_id"] == "A2"
    assert body["user_id"] == "u1"
    assert body["status"] == "CONFIRMED"
    assert body["payment_status"] == "PAID"
    assert body["amount"] == PRICE
    assert type(body["amount"]) is int


def test_pay_success_seat_becomes_reserved(client):
    hold(client, "A2", "u1")
    pay(client, "A2", "u1")
    assert seat_of(client, "A2") == reserved("A2")


def test_pay_success_seat_object_shape_unchanged(client):
    hold(client, "A2", "u1")
    assert pay(client, "A2", "u1").status_code == 201
    seats = client.get("/concerts/1/seats").json()["seats"]
    assert all(set(s) == {"seat_id", "status", "held_by"} for s in seats)


def test_pay_success_appends_to_user_reservation_list(client):
    hold(client, "A2", "u1")
    pay(client, "A2", "u1")
    r = reservations(client, "u1")
    assert r.status_code == 200
    assert r.json() == {"user_id": "u1", "reservations": [item("A2")]}


def test_reservation_list_entries_keep_exact_keys(client):
    book(client, "A2", "u1")
    assert all(set(e) == {"concert_id", "seat_id"} for e in res_list(client, "u1"))


def test_pay_success_other_users_list_unaffected(client):
    book(client, "A2", "u1")
    assert res_list(client, "u2") == []


def test_pay_order_in_list_is_payment_order_not_hold_or_seat_order(client):
    hold(client, "A1", "u1")
    hold(client, "A3", "u1")
    hold(client, "A2", "u1")
    pay(client, "A3", "u1")
    pay(client, "A1", "u1")
    pay(client, "A2", "u1")
    assert res_list(client, "u1") == [item("A3"), item("A1"), item("A2")]


def test_pay_and_confirm_share_one_list_in_completion_order(client):
    hold(client, "A1", "u1")
    hold(client, "A2", "u1")
    hold(client, "A3", "u1")
    pay(client, "A2", "u1")
    confirm(client, "A1", "u1")
    pay(client, "A3", "u1")
    assert res_list(client, "u1") == [item("A2"), item("A1"), item("A3")]


def test_each_payment_gets_unique_reservation_id(client):
    ids = {book(client, s, "u1")["reservation_id"] for s in ("A1", "A2", "A3")}
    ids.add(book(client, "A4", "u2")["reservation_id"])
    assert len(ids) == 4


def test_reservation_ids_unique_across_cancel_and_rebook(client):
    first = book(client, "A1", "u1")
    cancel(client, first["reservation_id"], "u1")
    second = book(client, "A1", "u2")
    assert first["reservation_id"] != second["reservation_id"]


def test_pay_works_with_gate_off_without_queue(client):
    assert hold(client, "A1", "u1").status_code == 200
    assert pay(client, "A1", "u1").status_code == 201


def test_pay_not_gated_even_after_leaving_queue(gated):
    c, _ = gated
    join(c, "u1")
    hold(c, "A1", "u1")
    assert c.delete("/concerts/1/queue/u1").status_code == 204
    assert pay(c, "A1", "u1").status_code == 201


def test_pay_with_any_nonempty_token_is_approved(client):
    hold(client, "A1", "u1")
    assert pay(client, "A1", "u1", token="whatever-123").status_code == 201


# ---------- 결제 승인: 대기열 자동 퇴장·승격 ----------

def test_pay_success_auto_leaves_queue_and_promotes_next(gated):
    c, _ = gated
    for u in ("u1", "u2", "u3", "u4"):
        join(c, u)
    hold(c, "A1", "u1")
    assert pay(c, "A1", "u1").status_code == 201
    r = status_of(c, "u1")
    assert r.status_code == 404
    assert r.json() == {"detail": "not in queue"}
    assert status_of(c, "u3").json() == entry("u3", "ADMITTED", None)
    assert status_of(c, "u4").json() == entry("u4", "WAITING", 1)
    assert status_of(c, "u2").json() == entry("u2", "ADMITTED", None)


def test_pay_success_promoted_user_can_now_hold(gated):
    c, _ = gated
    for u in ("u1", "u2", "u3"):
        join(c, u)
    assert hold(c, "A2", "u3").status_code == 403
    hold(c, "A1", "u1")
    pay(c, "A1", "u1")
    assert hold(c, "A2", "u3").status_code == 200


def test_pay_success_without_queue_membership_ok(gated):
    # 게이트가 켜져 있어도 대기열에 없던 선점자(퇴장 후)는 결제 가능, 승격은 일어나지 않는다
    c, _ = gated
    for u in ("u1", "u2", "u3"):
        join(c, u)
    hold(c, "A1", "u1")
    c.delete("/concerts/1/queue/u1")  # u3 승격
    assert pay(c, "A1", "u1").status_code == 201
    assert status_of(c, "u3").json() == entry("u3", "ADMITTED", None)
    assert status_of(c, "u2").json() == entry("u2", "ADMITTED", None)


# ---------- 결제 거절 ----------

def test_pay_declined_402_and_detail(client):
    hold(client, "A2", "u1")
    r = pay(client, "A2", "u1", token=DECLINED)
    assert r.status_code == 402
    assert r.json() == {"detail": "payment declined"}


def test_pay_declined_releases_hold(client):
    hold(client, "A2", "u1")
    pay(client, "A2", "u1", token=DECLINED)
    assert seat_of(client, "A2") == available("A2")


def test_pay_declined_creates_no_reservation(client):
    hold(client, "A2", "u1")
    assert pay(client, "A2", "u1", token=DECLINED).status_code == 402
    assert res_list(client, "u1") == []


def test_pay_declined_leaves_existing_reservations_untouched(client):
    book(client, "A1", "u1")
    hold(client, "A2", "u1")
    pay(client, "A2", "u1", token=DECLINED)
    assert res_list(client, "u1") == [item("A1")]
    assert seat_of(client, "A1") == reserved("A1")


def test_pay_declined_seat_can_be_held_again_by_anyone(client):
    hold(client, "A2", "u1")
    pay(client, "A2", "u1", token=DECLINED)
    r = hold(client, "A2", "u2")
    assert r.status_code == 200
    assert seat_of(client, "A2") == held("A2", "u2")


def test_pay_declined_same_user_can_hold_and_pay_again(client):
    hold(client, "A2", "u1")
    pay(client, "A2", "u1", token=DECLINED)
    assert hold(client, "A2", "u1").status_code == 200
    assert pay(client, "A2", "u1").status_code == 201


def test_pay_declined_second_attempt_is_409_because_hold_is_gone(client):
    hold(client, "A2", "u1")
    pay(client, "A2", "u1", token=DECLINED)
    r = pay(client, "A2", "u1")
    assert r.status_code == 409
    assert r.json() == {"detail": "seat not held by user"}


def test_pay_declined_keeps_queue_state(gated):
    c, _ = gated
    for u in ("u1", "u2", "u3", "u4"):
        join(c, u)
    hold(c, "A1", "u1")
    assert pay(c, "A1", "u1", token=DECLINED).status_code == 402
    assert status_of(c, "u1").json() == entry("u1", "ADMITTED", None)
    assert status_of(c, "u3").json() == entry("u3", "WAITING", 1)
    assert status_of(c, "u4").json() == entry("u4", "WAITING", 2)


def test_pay_declined_admitted_user_can_hold_another_seat(gated):
    c, _ = gated
    for u in ("u1", "u2"):
        join(c, u)
    hold(c, "A1", "u1")
    assert pay(c, "A1", "u1", token=DECLINED).status_code == 402
    assert hold(c, "A2", "u1").status_code == 200


def test_pay_declined_gate_rules_apply_to_regrab(gated):
    # 풀린 좌석을 대기 중인 사용자는 여전히 선점할 수 없다
    c, _ = gated
    for u in ("u1", "u2", "u3"):
        join(c, u)
    hold(c, "A1", "u1")
    pay(c, "A1", "u1", token=DECLINED)
    assert hold(c, "A1", "u3").status_code == 403
    assert hold(c, "A1", "u2").status_code == 200


# ---------- 결제 404 / 409 / 422 ----------

def test_pay_unknown_concert_404(client):
    r = pay(client, "A1", "u1", concert_id=999)
    assert r.status_code == 404
    assert r.json() == {"detail": "concert not found"}


def test_pay_unknown_seat_404(client):
    r = pay(client, "ZZ", "u1")
    assert r.status_code == 404
    assert r.json() == {"detail": "seat not found"}


def test_pay_404_concert_checked_before_seat(client):
    r = pay(client, "ZZ", "u1", concert_id=999)
    assert r.status_code == 404
    assert r.json() == {"detail": "concert not found"}


def test_pay_404_before_declined_token(client):
    assert pay(client, "ZZ", "u1", token=DECLINED).json() == {"detail": "seat not found"}


def test_pay_available_seat_409(client):
    r = pay(client, "A1", "u1")
    assert r.status_code == 409
    assert r.json() == {"detail": "seat not held by user"}
    assert seat_of(client, "A1") == available("A1")
    assert res_list(client, "u1") == []


def test_pay_other_users_hold_409_and_hold_untouched(client):
    hold(client, "A1", "u2")
    r = pay(client, "A1", "u1")
    assert r.status_code == 409
    assert r.json() == {"detail": "seat not held by user"}
    assert seat_of(client, "A1") == held("A1", "u2")
    assert res_list(client, "u1") == []
    assert res_list(client, "u2") == []


def test_pay_declined_on_other_users_hold_is_409_and_does_not_release_it(client):
    hold(client, "A1", "u2")
    r = pay(client, "A1", "u1", token=DECLINED)
    assert r.status_code == 409
    assert r.json() == {"detail": "seat not held by user"}
    assert seat_of(client, "A1") == held("A1", "u2")


def test_pay_declined_on_available_seat_is_409_not_402(client):
    r = pay(client, "A1", "u1", token=DECLINED)
    assert r.status_code == 409
    assert r.json() == {"detail": "seat not held by user"}


def test_pay_seed_reserved_seat_409(client):
    r = pay(client, "A5", "u1")
    assert r.status_code == 409
    assert r.json() == {"detail": "seat not held by user"}
    assert seat_of(client, "A5") == reserved("A5")


def test_pay_on_seat_reserved_via_confirm_409(client):
    hold(client, "A1", "u1")
    confirm(client, "A1", "u1")
    r = pay(client, "A1", "u1")
    assert r.status_code == 409
    assert r.json() == {"detail": "seat not held by user"}
    assert res_list(client, "u1") == [item("A1")]


def test_pay_twice_second_is_409_and_no_duplicate(client):
    hold(client, "A1", "u1")
    assert pay(client, "A1", "u1").status_code == 201
    r = pay(client, "A1", "u1")
    assert r.status_code == 409
    assert r.json() == {"detail": "seat not held by user"}
    assert res_list(client, "u1") == [item("A1")]


def test_pay_after_release_409(client):
    hold(client, "A1", "u1")
    release(client, "A1", "u1")
    assert pay(client, "A1", "u1").status_code == 409


def test_pay_just_before_expiry_ok(plain):
    c, now = plain
    hold(c, "A1", "u1")
    now[0] += TTL - 1
    assert pay(c, "A1", "u1").status_code == 201


def test_pay_at_exact_expiry_boundary_409(plain):
    c, now = plain
    hold(c, "A1", "u1")
    now[0] += TTL
    r = pay(c, "A1", "u1")
    assert r.status_code == 409
    assert r.json() == {"detail": "seat not held by user"}
    assert seat_of(c, "A1") == available("A1")
    assert res_list(c, "u1") == []


def test_pay_after_expiry_409(plain):
    c, now = plain
    hold(c, "A1", "u1")
    now[0] += TTL + 30
    assert pay(c, "A1", "u1").status_code == 409


def test_pay_declined_after_expiry_is_409_not_402(plain):
    c, now = plain
    hold(c, "A1", "u1")
    now[0] += TTL
    assert pay(c, "A1", "u1", token=DECLINED).status_code == 409


def test_pay_after_expiry_and_rehold_by_other_409(plain):
    c, now = plain
    hold(c, "A1", "u1")
    now[0] += TTL
    assert hold(c, "A1", "u2").status_code == 200
    assert pay(c, "A1", "u1").status_code == 409
    assert seat_of(c, "A1") == held("A1", "u2")


def test_pay_expired_does_not_leave_queue(gated):
    c, now = gated
    for u in ("u1", "u2", "u3"):
        join(c, u)
    hold(c, "A1", "u1")
    now[0] += TTL
    assert pay(c, "A1", "u1").status_code == 409
    assert status_of(c, "u1").json() == entry("u1", "ADMITTED", None)
    assert status_of(c, "u3").json() == entry("u3", "WAITING", 1)


def test_pay_409_does_not_leave_queue(gated):
    c, _ = gated
    for u in ("u1", "u2", "u3"):
        join(c, u)
    assert pay(c, "A1", "u2").status_code == 409
    assert status_of(c, "u2").json() == entry("u2", "ADMITTED", None)
    assert status_of(c, "u3").json() == entry("u3", "WAITING", 1)


def test_pay_success_clears_expiry(plain):
    # 결제 후 시간이 지나도 좌석은 RESERVED로 유지(만료 시각 삭제)
    c, now = plain
    hold(c, "A1", "u1")
    pay(c, "A1", "u1")
    now[0] += TTL * 10
    assert seat_of(c, "A1") == reserved("A1")
    assert hold(c, "A1", "u2").status_code == 409


def test_pay_missing_body_422(client):
    hold(client, "A1", "u1")
    assert client.post("/concerts/1/seats/A1/payments").status_code == 422


def test_pay_missing_user_id_422(client):
    hold(client, "A1", "u1")
    r = client.post("/concerts/1/seats/A1/payments", json={"card_token": OK})
    assert r.status_code == 422


def test_pay_missing_card_token_422(client):
    hold(client, "A1", "u1")
    r = client.post("/concerts/1/seats/A1/payments", json={"user_id": "u1"})
    assert r.status_code == 422


def test_pay_empty_user_id_422(client):
    hold(client, "A1", "u1")
    assert pay(client, "A1", "").status_code == 422


def test_pay_empty_card_token_422(client):
    hold(client, "A1", "u1")
    assert pay(client, "A1", "u1", token="").status_code == 422


@pytest.mark.parametrize("bad", [123, None, ["a"], {"x": 1}])
def test_pay_non_string_user_id_422(client, bad):
    hold(client, "A1", "u1")
    r = client.post("/concerts/1/seats/A1/payments", json={"user_id": bad, "card_token": OK})
    assert r.status_code == 422


@pytest.mark.parametrize("bad", [123, None, ["a"], {"x": 1}])
def test_pay_non_string_card_token_422(client, bad):
    hold(client, "A1", "u1")
    r = client.post("/concerts/1/seats/A1/payments", json={"user_id": "u1", "card_token": bad})
    assert r.status_code == 422


def test_pay_422_leaves_hold_and_state_intact(client):
    hold(client, "A1", "u1")
    pay(client, "A1", "u1", token="")
    client.post("/concerts/1/seats/A1/payments", json={"card_token": OK})
    assert seat_of(client, "A1") == held("A1", "u1")
    assert res_list(client, "u1") == []
    assert pay(client, "A1", "u1").status_code == 201


# ---------- 예약 조회 ----------

def test_get_reservation_200_matches_payment_response(client):
    created = book(client, "A2", "u1")
    r = get_res(client, created["reservation_id"])
    assert r.status_code == 200
    assert r.json() == created
    assert set(r.json()) == RES_KEYS


def test_get_reservation_unknown_404(client):
    r = get_res(client, "nope")
    assert r.status_code == 404
    assert r.json() == {"detail": "reservation not found"}


def test_get_reservation_not_created_by_declined_payment(client):
    hold(client, "A2", "u1")
    assert pay(client, "A2", "u1", token=DECLINED).status_code == 402
    assert get_res(client, "1").status_code == 404


def test_get_reservation_lookup_is_by_id_among_many(client):
    a = book(client, "A1", "u1")
    b = book(client, "A2", "u2")
    assert get_res(client, a["reservation_id"]).json()["seat_id"] == "A1"
    assert get_res(client, b["reservation_id"]).json()["user_id"] == "u2"


# ---------- 취소 ----------

def test_cancel_200_state_transition(client):
    created = book(client, "A2", "u1")
    r = cancel(client, created["reservation_id"], "u1")
    assert r.status_code == 200
    assert r.json() == {**created, "status": "CANCELLED", "payment_status": "REFUNDED"}
    assert r.json()["amount"] == PRICE


def test_cancel_response_has_exact_keys_and_same_id(client):
    created = book(client, "A2", "u1")
    body = cancel(client, created["reservation_id"], "u1").json()
    assert set(body) == RES_KEYS
    assert body["reservation_id"] == created["reservation_id"]


def test_cancel_returns_seat_to_available(client):
    created = book(client, "A2", "u1")
    cancel(client, created["reservation_id"], "u1")
    assert seat_of(client, "A2") == available("A2")


def test_cancel_removes_entry_from_user_list(client):
    created = book(client, "A2", "u1")
    cancel(client, created["reservation_id"], "u1")
    assert reservations(client, "u1").json() == {"user_id": "u1", "reservations": []}


def test_cancel_keeps_order_of_remaining_entries(client):
    hold(client, "A1", "u1")
    confirm(client, "A1", "u1")
    middle = book(client, "A2", "u1")
    book(client, "A3", "u1")
    book(client, "A4", "u1")
    assert res_list(client, "u1") == [item("A1"), item("A2"), item("A3"), item("A4")]
    cancel(client, middle["reservation_id"], "u1")
    assert res_list(client, "u1") == [item("A1"), item("A3"), item("A4")]


def test_cancel_only_affects_that_reservation(client):
    a = book(client, "A1", "u1")
    b = book(client, "A2", "u1")
    cancel(client, a["reservation_id"], "u1")
    assert get_res(client, b["reservation_id"]).json() == b
    assert seat_of(client, "A2") == reserved("A2")


def test_cancel_does_not_touch_other_users_list(client):
    a = book(client, "A1", "u1")
    book(client, "A2", "u2")
    cancel(client, a["reservation_id"], "u1")
    assert res_list(client, "u2") == [item("A2")]


def test_cancelled_reservation_still_retrievable(client):
    created = book(client, "A2", "u1")
    cancel(client, created["reservation_id"], "u1")
    r = get_res(client, created["reservation_id"])
    assert r.status_code == 200
    assert r.json() == {**created, "status": "CANCELLED", "payment_status": "REFUNDED"}


def test_cancel_seat_can_be_held_again_after_cancel(client):
    created = book(client, "A2", "u1")
    cancel(client, created["reservation_id"], "u1")
    assert hold(client, "A2", "u2").status_code == 200
    assert seat_of(client, "A2") == held("A2", "u2")


def test_cancel_same_user_can_rebook_same_seat(client):
    first = book(client, "A2", "u1")
    cancel(client, first["reservation_id"], "u1")
    second = book(client, "A2", "u1")
    assert second["status"] == "CONFIRMED"
    assert res_list(client, "u1") == [item("A2")]
    assert get_res(client, first["reservation_id"]).json()["status"] == "CANCELLED"
    assert get_res(client, second["reservation_id"]).json()["status"] == "CONFIRMED"


def test_cancel_gate_rules_still_apply_to_regrab(gated):
    c, _ = gated
    for u in ("u1", "u2", "u3"):
        join(c, u)
    created = book(c, "A1", "u1")  # u1 퇴장, u3 승격
    cancel(c, created["reservation_id"], "u1")
    assert hold(c, "A1", "u1").status_code == 403  # 더는 대기열에 없음
    assert hold(c, "A1", "u3").status_code == 200


def test_cancel_does_not_rejoin_queue_or_promote(gated):
    c, _ = gated
    for u in ("u1", "u2", "u3", "u4", "u5"):
        join(c, u)
    created = book(c, "A1", "u1")  # u3 승격
    before = [status_of(c, u).json() for u in ("u2", "u3", "u4", "u5")]
    cancel(c, created["reservation_id"], "u1")
    assert status_of(c, "u1").status_code == 404
    assert [status_of(c, u).json() for u in ("u2", "u3", "u4", "u5")] == before
    assert status_of(c, "u5").json() == entry("u5", "WAITING", 2)


def test_cancel_unknown_reservation_404(client):
    r = cancel(client, "nope", "u1")
    assert r.status_code == 404
    assert r.json() == {"detail": "reservation not found"}


def test_cancel_wrong_user_403(client):
    created = book(client, "A2", "u1")
    r = cancel(client, created["reservation_id"], "u2")
    assert r.status_code == 403
    assert r.json() == {"detail": "not reservation owner"}


def test_cancel_403_changes_nothing(client):
    created = book(client, "A2", "u1")
    cancel(client, created["reservation_id"], "u2")
    assert get_res(client, created["reservation_id"]).json() == created
    assert seat_of(client, "A2") == reserved("A2")
    assert res_list(client, "u1") == [item("A2")]


def test_cancel_twice_409(client):
    created = book(client, "A2", "u1")
    assert cancel(client, created["reservation_id"], "u1").status_code == 200
    r = cancel(client, created["reservation_id"], "u1")
    assert r.status_code == 409
    assert r.json() == {"detail": "reservation already cancelled"}


def test_cancel_check_order_404_before_403(client):
    book(client, "A2", "u1")
    r = cancel(client, "nope", "u2")
    assert r.status_code == 404
    assert r.json() == {"detail": "reservation not found"}


def test_cancel_check_order_403_before_409(client):
    created = book(client, "A2", "u1")
    cancel(client, created["reservation_id"], "u1")
    r = cancel(client, created["reservation_id"], "u2")
    assert r.status_code == 403
    assert r.json() == {"detail": "not reservation owner"}


def test_cancel_second_attempt_does_not_free_a_rebooked_seat(client):
    first = book(client, "A2", "u1")
    cancel(client, first["reservation_id"], "u1")
    second = book(client, "A2", "u2")
    assert cancel(client, first["reservation_id"], "u1").status_code == 409
    assert seat_of(client, "A2") == reserved("A2")
    assert res_list(client, "u2") == [item("A2")]
    assert get_res(client, second["reservation_id"]).json()["status"] == "CONFIRMED"


def test_cancel_second_attempt_does_not_double_remove_list_entry(client):
    a = book(client, "A1", "u1")
    book(client, "A2", "u1")
    cancel(client, a["reservation_id"], "u1")
    cancel(client, a["reservation_id"], "u1")
    assert res_list(client, "u1") == [item("A2")]


def test_cancel_missing_body_422(client):
    created = book(client, "A2", "u1")
    r = client.post(f"/reservations/{created['reservation_id']}/cancel")
    assert r.status_code == 422


def test_cancel_missing_user_id_422(client):
    created = book(client, "A2", "u1")
    r = client.post(f"/reservations/{created['reservation_id']}/cancel", json={})
    assert r.status_code == 422


def test_cancel_empty_user_id_422(client):
    created = book(client, "A2", "u1")
    assert cancel(client, created["reservation_id"], "").status_code == 422


@pytest.mark.parametrize("bad", [123, None, ["a"], {"x": 1}])
def test_cancel_non_string_user_id_422(client, bad):
    created = book(client, "A2", "u1")
    r = client.post(f"/reservations/{created['reservation_id']}/cancel", json={"user_id": bad})
    assert r.status_code == 422


def test_cancel_422_changes_nothing(client):
    created = book(client, "A2", "u1")
    cancel(client, created["reservation_id"], "")
    assert get_res(client, created["reservation_id"]).json() == created
    assert seat_of(client, "A2") == reserved("A2")


def test_cancel_unaffected_by_clock_advance(plain):
    c, now = plain
    created = book(c, "A2", "u1")
    now[0] += TTL * 100
    assert cancel(c, created["reservation_id"], "u1").status_code == 200


# ---------- 기존 confirm 경로 유지 ----------

def test_confirm_still_works_without_payment(client):
    hold(client, "A1", "u1")
    r = confirm(client, "A1", "u1")
    assert r.status_code == 200
    assert r.json() == reserved("A1")
    assert res_list(client, "u1") == [item("A1")]


def test_confirm_creates_no_reservation_id_object(client):
    hold(client, "A1", "u1")
    r = confirm(client, "A1", "u1")
    assert "reservation_id" not in r.json()
    assert set(r.json()) == {"seat_id", "status", "held_by"}


def test_confirm_reserved_seat_cannot_be_paid_or_cancelled_via_payment_path(client):
    hold(client, "A1", "u1")
    confirm(client, "A1", "u1")
    assert pay(client, "A1", "u1").status_code == 409
    assert seat_of(client, "A1") == reserved("A1")
    assert res_list(client, "u1") == [item("A1")]


def test_reservations_list_shape_unchanged_with_payments(client):
    book(client, "A1", "u1")
    body = reservations(client, "u1").json()
    assert set(body) == {"user_id", "reservations"}


def test_apps_do_not_share_reservations():
    c1, _ = make_client()
    c2, _ = make_client()
    created = book(c1, "A1", "u1")
    assert get_res(c2, created["reservation_id"]).status_code == 404
    assert res_list(c2, "u1") == []


def test_create_app_signature_still_accepts_existing_kwargs():
    app = create_app(clock=lambda: 0.0, hold_ttl_seconds=TTL, admit_limit=3)
    c = TestClient(app)
    join(c, "u1")
    hold(c, "A1", "u1")
    assert pay(c, "A1", "u1").status_code == 201


# ---------- 동시성 ----------

def test_concurrent_payments_same_seat_exactly_one_succeeds():
    c, _ = make_client()
    assert hold(c, "A1", "u1").status_code == 200
    n = 20
    barrier = threading.Barrier(n)

    def attempt(_):
        barrier.wait()
        return pay(c, "A1", "u1")

    with ThreadPoolExecutor(max_workers=n) as ex:
        results = list(ex.map(attempt, range(n)))

    codes = [r.status_code for r in results]
    assert codes.count(201) == 1
    assert codes.count(409) == n - 1
    assert seat_of(c, "A1") == reserved("A1")
    assert res_list(c, "u1") == [item("A1")]


def test_concurrent_payments_repeated_rounds_single_success():
    for _ in range(5):
        c, _ = make_client()
        hold(c, "A1", "u1")
        n = 20
        barrier = threading.Barrier(n)

        def attempt(_):
            barrier.wait()
            return pay(c, "A1", "u1").status_code

        with ThreadPoolExecutor(max_workers=n) as ex:
            codes = list(ex.map(attempt, range(n)))
        assert codes.count(201) == 1
        assert codes.count(409) == n - 1
        assert res_list(c, "u1") == [item("A1")]


@pytest.mark.parametrize("other", ["release", "confirm"])
def test_concurrent_payment_and_release_or_confirm_exactly_one_wins(other):
    for _ in range(5):
        c, _ = make_client()
        hold(c, "A1", "u1")
        n = 20
        barrier = threading.Barrier(n)

        def attempt(i):
            barrier.wait()
            if i % 2 == 0:
                return "pay", pay(c, "A1", "u1").status_code
            fn = release if other == "release" else confirm
            return other, fn(c, "A1", "u1").status_code

        with ThreadPoolExecutor(max_workers=n) as ex:
            results = list(ex.map(attempt, range(n)))

        successes = [(k, code) for k, code in results if code in (200, 201)]
        assert len(successes) == 1, results
        kind, code = successes[0]
        assert all(code in (200, 201, 409) for _, code in results)
        if kind == "pay":
            assert code == 201
            assert seat_of(c, "A1") == reserved("A1")
            assert res_list(c, "u1") == [item("A1")]
        elif kind == "release":
            assert code == 200
            assert seat_of(c, "A1") == available("A1")
            assert res_list(c, "u1") == []
        else:
            assert code == 200
            assert seat_of(c, "A1") == reserved("A1")
            assert res_list(c, "u1") == [item("A1")]


def test_concurrent_cancels_exactly_one_succeeds():
    c, _ = make_client()
    hold(c, "A1", "u9")
    pay(c, "A1", "u9")
    other = book(c, "A2", "u9")
    created = book(c, "A3", "u1")
    n = 20
    barrier = threading.Barrier(n)

    def attempt(_):
        barrier.wait()
        return cancel(c, created["reservation_id"], "u1")

    with ThreadPoolExecutor(max_workers=n) as ex:
        results = list(ex.map(attempt, range(n)))

    codes = [r.status_code for r in results]
    assert codes.count(200) == 1
    assert codes.count(409) == n - 1
    assert seat_of(c, "A3") == available("A3")
    assert res_list(c, "u1") == []
    assert res_list(c, "u9") == [item("A1"), item("A2")]
    assert get_res(c, other["reservation_id"]).json() == other
    assert get_res(c, created["reservation_id"]).json()["status"] == "CANCELLED"


def test_concurrent_cancels_repeated_rounds_list_entry_removed_once():
    for _ in range(5):
        c, _ = make_client()
        a = book(c, "A1", "u1")
        book(c, "A2", "u1")
        n = 20
        barrier = threading.Barrier(n)

        def attempt(_):
            barrier.wait()
            return cancel(c, a["reservation_id"], "u1").status_code

        with ThreadPoolExecutor(max_workers=n) as ex:
            codes = list(ex.map(attempt, range(n)))
        assert codes.count(200) == 1
        assert codes.count(409) == n - 1
        assert res_list(c, "u1") == [item("A2")]


def test_concurrent_hold_after_cancel_exactly_one_wins():
    c, _ = make_client()
    created = book(c, "A1", "u0")
    assert cancel(c, created["reservation_id"], "u0").status_code == 200
    n = 20
    barrier = threading.Barrier(n)

    def attempt(i):
        barrier.wait()
        return hold(c, "A1", f"user{i}")

    with ThreadPoolExecutor(max_workers=n) as ex:
        results = list(ex.map(attempt, range(n)))

    codes = [r.status_code for r in results]
    assert codes.count(200) == 1
    assert codes.count(409) == n - 1
    winner = next(f"user{i}" for i, r in enumerate(results) if r.status_code == 200)
    assert seat_of(c, "A1") == held("A1", winner)


def test_concurrent_cancel_and_regrab_never_double_books():
    # 취소와 동시에 다른 사용자들이 선점을 시도: 좌석은 최대 한 명에게만 HELD
    c, _ = make_client()
    created = book(c, "A1", "u0")
    n = 20
    barrier = threading.Barrier(n)

    def attempt(i):
        barrier.wait()
        if i == 0:
            return "cancel", cancel(c, created["reservation_id"], "u0").status_code
        return "hold", hold(c, "A1", f"user{i}").status_code

    with ThreadPoolExecutor(max_workers=n) as ex:
        results = list(ex.map(attempt, range(n)))

    assert [code for k, code in results if k == "cancel"] == [200]
    holds = [code for k, code in results if k == "hold"]
    assert holds.count(200) <= 1
    assert all(code in (200, 409) for code in holds)
    if holds.count(200) == 1:
        assert seat_of(c, "A1")["status"] == "HELD"
    else:
        assert seat_of(c, "A1") == available("A1")

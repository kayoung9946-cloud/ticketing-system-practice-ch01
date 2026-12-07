"""슬라이스 5: 공연·회차별 좌석 등급·가격 정책, 주문 내역 (docs/slices/slice-05-grades-pricing-orders.md)."""
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from backend.app.main import create_app

TTL = 60
OK = "tok_ok"
DECLINED = "tok_declined"
START1 = "2027-01-15T19:00:00+09:00"
START2 = "2027-01-16T15:00:00+09:00"
ORDER_KEYS = {
    "reservation_id", "show_id", "title", "concert_id", "starts_at",
    "seat_id", "grade", "amount", "status", "payment_status",
}
RES_KEYS = {"reservation_id", "concert_id", "seat_id", "user_id", "status", "amount", "payment_status"}


def make_client(admit_limit=None, now=None):
    now = now if now is not None else [1000.0]
    app = create_app(clock=lambda: now[0], hold_ttl_seconds=TTL, admit_limit=admit_limit)
    return TestClient(app), now


@pytest.fixture
def plain():
    return make_client()


@pytest.fixture
def client(plain):
    return plain[0]


@pytest.fixture
def gated():
    return make_client(admit_limit=2)


def grade_obj(grade, price, seat_count, available_count):
    return {"grade": grade, "price": price, "seat_count": seat_count, "available_count": available_count}


def hold(c, seat_id, user_id, concert_id=2):
    return c.post(f"/concerts/{concert_id}/seats/{seat_id}/hold", json={"user_id": user_id})


def confirm(c, seat_id, user_id, concert_id=2):
    return c.post(f"/concerts/{concert_id}/seats/{seat_id}/confirm", json={"user_id": user_id})


def release(c, seat_id, user_id, concert_id=2):
    return c.post(f"/concerts/{concert_id}/seats/{seat_id}/release", json={"user_id": user_id})


def pay(c, seat_id, user_id, token=OK, concert_id=2):
    return c.post(
        f"/concerts/{concert_id}/seats/{seat_id}/payments",
        json={"user_id": user_id, "card_token": token},
    )


def cancel(c, rid, user_id):
    return c.post(f"/reservations/{rid}/cancel", json={"user_id": user_id})


def get_res(c, rid):
    return c.get(f"/reservations/{rid}")


def join(c, user_id, concert_id=2):
    return c.post(f"/concerts/{concert_id}/queue", json={"user_id": user_id})


def status_of(c, user_id, concert_id=2):
    return c.get(f"/concerts/{concert_id}/queue/{user_id}")


def put_price(c, grade, price, concert_id=2):
    return c.put(f"/concerts/{concert_id}/grades/{grade}/price", json={"price": price})


def concert_info(c, concert_id=2):
    return c.get(f"/concerts/{concert_id}")


def grades_of(c, concert_id=2):
    return concert_info(c, concert_id).json()["grades"]


def grade_by_name(c, name, concert_id=2):
    return next(g for g in grades_of(c, concert_id) if g["grade"] == name)


def seat_prices(c, concert_id=2):
    return c.get(f"/concerts/{concert_id}/seat-prices")


def price_of_seat(c, seat_id, concert_id=2):
    return next(s for s in seat_prices(c, concert_id).json()["seats"] if s["seat_id"] == seat_id)["price"]


def seat_of(c, seat_id, concert_id=2):
    seats = c.get(f"/concerts/{concert_id}/seats").json()["seats"]
    return next(s for s in seats if s["seat_id"] == seat_id)


def orders(c, user_id, status=None):
    params = {"status": status} if status is not None else None
    return c.get(f"/users/{user_id}/orders", params=params)


def order_list(c, user_id, status=None):
    return orders(c, user_id, status).json()["orders"]


def book(c, seat_id, user_id, concert_id=2):
    assert hold(c, seat_id, user_id, concert_id).status_code == 200
    r = pay(c, seat_id, user_id, concert_id=concert_id)
    assert r.status_code == 201, r.text
    return r.json()


# ---------- 시드: 공연 ----------

def test_show_1_seed(client):
    r = client.get("/shows/1")
    assert r.status_code == 200
    assert r.json() == {
        "show_id": 1,
        "title": "Winter Concert",
        "concerts": [
            {"concert_id": 1, "starts_at": START1},
            {"concert_id": 2, "starts_at": START2},
        ],
    }


def test_show_unknown_404(client):
    r = client.get("/shows/999")
    assert r.status_code == 404
    assert r.json() == {"detail": "show not found"}


# ---------- 시드: 회차·등급 ----------

def test_concert_1_seed(client):
    r = client.get("/concerts/1")
    assert r.status_code == 200
    assert r.json() == {
        "concert_id": 1,
        "show_id": 1,
        "title": "Winter Concert",
        "starts_at": START1,
        "grades": [grade_obj("R", 50000, 5, 4)],
    }


def test_concert_2_seed(client):
    r = client.get("/concerts/2")
    assert r.status_code == 200
    assert r.json() == {
        "concert_id": 2,
        "show_id": 1,
        "title": "Winter Concert",
        "starts_at": START2,
        "grades": [grade_obj("VIP", 150000, 2, 2), grade_obj("R", 70000, 3, 3)],
    }


def test_concert_unknown_404(client):
    r = client.get("/concerts/999")
    assert r.status_code == 404
    assert r.json() == {"detail": "concert not found"}


def test_grade_object_has_exact_keys(client):
    assert all(set(g) == {"grade", "price", "seat_count", "available_count"} for g in grades_of(client, 2))


# ---------- 시드: 좌석 가격 ----------

def test_seat_prices_concert_1_includes_reserved_seat(client):
    r = seat_prices(client, 1)
    assert r.status_code == 200
    assert r.json() == {
        "concert_id": 1,
        "seats": [
            {"seat_id": "A1", "grade": "R", "price": 50000},
            {"seat_id": "A2", "grade": "R", "price": 50000},
            {"seat_id": "A3", "grade": "R", "price": 50000},
            {"seat_id": "A4", "grade": "R", "price": 50000},
            {"seat_id": "A5", "grade": "R", "price": 50000},
        ],
    }


def test_seat_prices_concert_2(client):
    r = seat_prices(client, 2)
    assert r.status_code == 200
    assert r.json() == {
        "concert_id": 2,
        "seats": [
            {"seat_id": "V1", "grade": "VIP", "price": 150000},
            {"seat_id": "V2", "grade": "VIP", "price": 150000},
            {"seat_id": "R1", "grade": "R", "price": 70000},
            {"seat_id": "R2", "grade": "R", "price": 70000},
            {"seat_id": "R3", "grade": "R", "price": 70000},
        ],
    }


def test_seat_prices_order_matches_seat_list(client):
    ids = [s["seat_id"] for s in seat_prices(client, 2).json()["seats"]]
    listed = [s["seat_id"] for s in client.get("/concerts/2/seats").json()["seats"]]
    assert ids == listed


def test_seat_prices_independent_of_seat_status(client):
    hold(client, "V1", "u1")
    assert price_of_seat(client, "V1") == 150000
    assert len(seat_prices(client, 2).json()["seats"]) == 5


def test_seat_prices_unknown_concert_404(client):
    r = seat_prices(client, 999)
    assert r.status_code == 404
    assert r.json() == {"detail": "concert not found"}


# ---------- 회차 2 좌석 목록과 기존 API ----------

def test_concert_2_seat_list(client):
    r = client.get("/concerts/2/seats")
    assert r.status_code == 200
    assert r.json() == {
        "concert_id": 2,
        "seats": [
            {"seat_id": "V1", "status": "AVAILABLE", "held_by": None},
            {"seat_id": "V2", "status": "AVAILABLE", "held_by": None},
            {"seat_id": "R1", "status": "AVAILABLE", "held_by": None},
            {"seat_id": "R2", "status": "AVAILABLE", "held_by": None},
            {"seat_id": "R3", "status": "AVAILABLE", "held_by": None},
        ],
    }


def test_concert_1_seat_list_unchanged(client):
    seats = client.get("/concerts/1/seats").json()["seats"]
    assert [(s["seat_id"], s["status"]) for s in seats] == [
        ("A1", "AVAILABLE"), ("A2", "AVAILABLE"), ("A3", "AVAILABLE"),
        ("A4", "AVAILABLE"), ("A5", "RESERVED"),
    ]


def test_hold_on_concert_2(client):
    r = hold(client, "V1", "u1")
    assert r.status_code == 200
    assert r.json() == {"seat_id": "V1", "status": "HELD", "held_by": "u1"}
    assert seat_of(client, "V1") == {"seat_id": "V1", "status": "HELD", "held_by": "u1"}


def test_concert_1_seat_not_found_on_concert_2_and_vice_versa(client):
    r = hold(client, "A1", "u1", concert_id=2)
    assert r.status_code == 404
    assert r.json() == {"detail": "seat not found"}
    r = hold(client, "V1", "u1", concert_id=1)
    assert r.status_code == 404
    assert r.json() == {"detail": "seat not found"}


def test_hold_conflict_on_concert_2(client):
    hold(client, "V1", "u1")
    r = hold(client, "V1", "u2")
    assert r.status_code == 409


def test_same_seat_name_state_not_shared_between_concerts(client):
    # R-등급 좌석 이름은 달라도, 회차 간 좌석 상태가 섞이지 않는다
    hold(client, "A1", "u1", concert_id=1)
    assert seat_of(client, "V1", 2)["status"] == "AVAILABLE"
    assert [s["status"] for s in client.get("/concerts/2/seats").json()["seats"]] == ["AVAILABLE"] * 5


def test_confirm_and_release_on_concert_2(client):
    hold(client, "V1", "u1")
    assert confirm(client, "V1", "u1").json() == {"seat_id": "V1", "status": "RESERVED", "held_by": None}
    hold(client, "V2", "u1")
    assert release(client, "V2", "u1").json() == {"seat_id": "V2", "status": "AVAILABLE", "held_by": None}
    assert client.get("/users/u1/reservations").json()["reservations"] == [{"concert_id": 2, "seat_id": "V1"}]


def test_hold_expiry_on_concert_2(plain):
    c, now = plain
    hold(c, "V1", "u1")
    now[0] += TTL
    assert seat_of(c, "V1")["status"] == "AVAILABLE"
    assert hold(c, "V1", "u2").status_code == 200


def test_gate_applies_per_concert_on_concert_2(gated):
    c, _ = gated
    join(c, "u1", 2)
    join(c, "u2", 2)
    join(c, "u3", 2)
    assert status_of(c, "u3", 2).json()["status"] == "WAITING"
    assert hold(c, "V1", "u3").status_code == 403
    assert hold(c, "V1", "u1").status_code == 200
    # 회차 1 대기열과 독립
    assert status_of(c, "u1", 1).status_code == 404


def test_pay_on_concert_2_auto_leaves_that_queue_and_promotes(gated):
    c, _ = gated
    for u in ("u1", "u2", "u3"):
        join(c, u, 2)
    join(c, "u1", 1)
    hold(c, "V1", "u1")
    assert pay(c, "V1", "u1").status_code == 201
    assert status_of(c, "u1", 2).status_code == 404
    assert status_of(c, "u3", 2).json()["status"] == "ADMITTED"
    assert status_of(c, "u1", 1).status_code == 200  # 회차 1 대기열은 그대로


# ---------- available_count ----------

def test_available_count_decreases_on_hold(client):
    hold(client, "V1", "u1")
    assert grade_by_name(client, "VIP") == grade_obj("VIP", 150000, 2, 1)
    assert grade_by_name(client, "R") == grade_obj("R", 70000, 3, 3)


def test_available_count_hold_only_affects_its_grade(client):
    hold(client, "R1", "u1")
    hold(client, "R2", "u2")
    assert grade_by_name(client, "R")["available_count"] == 1
    assert grade_by_name(client, "VIP")["available_count"] == 2


def test_available_count_restored_on_release(client):
    hold(client, "V1", "u1")
    release(client, "V1", "u1")
    assert grade_by_name(client, "VIP")["available_count"] == 2


def test_available_count_expired_hold_counts_as_available(plain):
    c, now = plain
    hold(c, "V1", "u1")
    now[0] += TTL - 1
    assert grade_by_name(c, "VIP")["available_count"] == 1
    now[0] += 1
    assert grade_by_name(c, "VIP")["available_count"] == 2


def test_available_count_decreases_on_confirm_and_payment(client):
    hold(client, "V1", "u1")
    confirm(client, "V1", "u1")
    book(client, "V2", "u2")
    assert grade_by_name(client, "VIP") == grade_obj("VIP", 150000, 2, 0)


def test_available_count_restored_on_cancel(client):
    created = book(client, "V1", "u1")
    assert grade_by_name(client, "VIP")["available_count"] == 1
    cancel(client, created["reservation_id"], "u1")
    assert grade_by_name(client, "VIP")["available_count"] == 2


def test_available_count_restored_on_declined_payment(client):
    hold(client, "V1", "u1")
    assert grade_by_name(client, "VIP")["available_count"] == 1
    assert pay(client, "V1", "u1", token=DECLINED).status_code == 402
    assert grade_by_name(client, "VIP")["available_count"] == 2


def test_available_count_concert_1_counts_seed_reserved_as_unavailable(client):
    hold(client, "A1", "u1", concert_id=1)
    assert grade_by_name(client, "R", 1) == grade_obj("R", 50000, 5, 3)
    assert grade_by_name(client, "R", 2)["available_count"] == 3


def test_seat_count_never_changes(client):
    book(client, "V1", "u1")
    hold(client, "R1", "u2")
    assert [g["seat_count"] for g in grades_of(client, 2)] == [2, 3]


# ---------- 결제 금액 = 회차·등급 가격 ----------

def test_payment_amount_vip_concert_2(client):
    created = book(client, "V1", "u1")
    assert set(created) == RES_KEYS
    assert created["amount"] == 150000
    assert created["concert_id"] == 2


def test_payment_amount_r_concert_2(client):
    assert book(client, "R1", "u1")["amount"] == 70000


def test_payment_amount_concert_1_still_50000(client):
    assert book(client, "A1", "u1", concert_id=1)["amount"] == 50000


def test_cancel_response_keeps_grade_price_amount(client):
    created = book(client, "V1", "u1")
    r = cancel(client, created["reservation_id"], "u1")
    assert r.status_code == 200
    assert r.json()["amount"] == 150000
    assert r.json()["status"] == "CANCELLED"
    assert r.json()["payment_status"] == "REFUNDED"


def test_reservations_list_shape_unchanged_for_concert_2(client):
    book(client, "V1", "u1")
    body = client.get("/users/u1/reservations").json()
    assert body == {"user_id": "u1", "reservations": [{"concert_id": 2, "seat_id": "V1"}]}


# ---------- 가격 변경 ----------

def test_put_price_200_returns_updated_grade_object(client):
    r = put_price(client, "VIP", 200000)
    assert r.status_code == 200
    assert r.json() == grade_obj("VIP", 200000, 2, 2)


def test_put_price_reflected_in_concert_and_seat_prices(client):
    put_price(client, "R", 90000)
    assert grade_by_name(client, "R")["price"] == 90000
    assert [price_of_seat(client, s) for s in ("R1", "R2", "R3")] == [90000] * 3
    assert price_of_seat(client, "V1") == 150000


def test_put_price_response_reflects_available_count(client):
    hold(client, "V1", "u1")
    assert put_price(client, "VIP", 160000).json() == grade_obj("VIP", 160000, 2, 1)


def test_put_price_minimum_one_ok(client):
    r = put_price(client, "R", 1)
    assert r.status_code == 200
    assert r.json()["price"] == 1


def test_put_price_unknown_concert_404(client):
    r = put_price(client, "R", 1000, concert_id=999)
    assert r.status_code == 404
    assert r.json() == {"detail": "concert not found"}


def test_put_price_unknown_grade_404(client):
    r = put_price(client, "VIP", 1000, concert_id=1)  # 회차 1에는 VIP가 없다
    assert r.status_code == 404
    assert r.json() == {"detail": "grade not found"}


def test_put_price_unknown_grade_name_404(client):
    r = put_price(client, "S", 1000, concert_id=2)
    assert r.status_code == 404
    assert r.json() == {"detail": "grade not found"}


def test_put_price_404_concert_checked_before_grade(client):
    r = put_price(client, "NOPE", 1000, concert_id=999)
    assert r.status_code == 404
    assert r.json() == {"detail": "concert not found"}


def test_put_price_404_changes_nothing(client):
    put_price(client, "VIP", 1000, concert_id=1)
    assert grade_by_name(client, "R", 1)["price"] == 50000
    assert [g["price"] for g in grades_of(client, 2)] == [150000, 70000]


def test_put_price_missing_price_422(client):
    assert client.put("/concerts/2/grades/R/price", json={}).status_code == 422


def test_put_price_missing_body_422(client):
    assert client.put("/concerts/2/grades/R/price").status_code == 422


@pytest.mark.parametrize("bad", [0, -1, -50000, True, False, "100", 1.5, None, [1], {"x": 1}])
def test_put_price_invalid_price_422(client, bad):
    r = client.put("/concerts/2/grades/R/price", json={"price": bad})
    assert r.status_code == 422
    assert grade_by_name(client, "R")["price"] == 70000


def test_put_price_other_concert_same_grade_unaffected(client):
    put_price(client, "R", 90000, concert_id=2)
    assert grade_by_name(client, "R", 1)["price"] == 50000
    assert price_of_seat(client, "A1", 1) == 50000
    put_price(client, "R", 55000, concert_id=1)
    assert grade_by_name(client, "R", 2)["price"] == 90000


def test_put_price_other_grade_same_concert_unaffected(client):
    put_price(client, "R", 90000)
    assert grade_by_name(client, "VIP")["price"] == 150000


def test_put_price_applies_to_new_payments_on_that_grade_only(client):
    put_price(client, "R", 90000)
    assert book(client, "R1", "u1")["amount"] == 90000
    assert book(client, "V1", "u2")["amount"] == 150000
    assert book(client, "A1", "u3", concert_id=1)["amount"] == 50000


def test_put_price_after_hold_before_payment_uses_new_price(client):
    hold(client, "V1", "u1")
    put_price(client, "VIP", 200000)
    r = pay(client, "V1", "u1")
    assert r.status_code == 201
    assert r.json()["amount"] == 200000
    assert order_list(client, "u1")[0]["amount"] == 200000


def test_put_price_after_payment_does_not_change_reservation_or_order(client):
    created = book(client, "V1", "u1")
    put_price(client, "VIP", 200000)
    assert get_res(client, created["reservation_id"]).json()["amount"] == 150000
    assert order_list(client, "u1")[0]["amount"] == 150000
    assert grade_by_name(client, "VIP")["price"] == 200000


def test_put_price_after_payment_does_not_change_refund_amount(client):
    created = book(client, "V1", "u1")
    put_price(client, "VIP", 200000)
    r = cancel(client, created["reservation_id"], "u1")
    assert r.json()["amount"] == 150000
    assert order_list(client, "u1")[0]["amount"] == 150000
    assert get_res(client, created["reservation_id"]).json()["amount"] == 150000


def test_put_price_new_booking_of_cancelled_seat_uses_current_price(client):
    first = book(client, "V1", "u1")
    cancel(client, first["reservation_id"], "u1")
    put_price(client, "VIP", 200000)
    second = book(client, "V1", "u2")
    assert second["amount"] == 200000
    assert get_res(client, first["reservation_id"]).json()["amount"] == 150000


def test_put_price_same_value_is_ok(client):
    r = put_price(client, "R", 70000)
    assert r.status_code == 200
    assert r.json()["price"] == 70000


# ---------- 주문 내역 ----------

def test_orders_empty_for_unknown_user(client):
    r = orders(client, "ghost")
    assert r.status_code == 200
    assert r.json() == {"user_id": "ghost", "orders": []}


def test_order_object_fields_vip(client):
    created = book(client, "V1", "u1")
    r = orders(client, "u1")
    assert r.status_code == 200
    body = r.json()
    assert set(body) == {"user_id", "orders"}
    assert body["user_id"] == "u1"
    assert body["orders"] == [{
        "reservation_id": created["reservation_id"],
        "show_id": 1,
        "title": "Winter Concert",
        "concert_id": 2,
        "starts_at": START2,
        "seat_id": "V1",
        "grade": "VIP",
        "amount": 150000,
        "status": "CONFIRMED",
        "payment_status": "PAID",
    }]
    assert set(body["orders"][0]) == ORDER_KEYS


def test_order_object_fields_concert_1(client):
    created = book(client, "A2", "u1", concert_id=1)
    o = order_list(client, "u1")[0]
    assert o["reservation_id"] == created["reservation_id"]
    assert o["concert_id"] == 1
    assert o["starts_at"] == START1
    assert o["grade"] == "R"
    assert o["amount"] == 50000


def test_order_matches_reservation_object(client):
    created = book(client, "R1", "u1")
    o = order_list(client, "u1")[0]
    res = get_res(client, created["reservation_id"]).json()
    for key in ("reservation_id", "seat_id", "concert_id", "amount", "status", "payment_status"):
        assert o[key] == res[key]


def test_orders_newest_first(client):
    a = book(client, "V1", "u1")
    b = book(client, "R1", "u1")
    c3 = book(client, "A1", "u1", concert_id=1)
    ids = [o["reservation_id"] for o in order_list(client, "u1")]
    assert ids == [c3["reservation_id"], b["reservation_id"], a["reservation_id"]]


def test_orders_order_is_payment_order_not_seat_or_hold_order(client):
    hold(client, "R3", "u1")
    hold(client, "V1", "u1")
    hold(client, "R1", "u1")
    pay(client, "R1", "u1")
    pay(client, "R3", "u1")
    pay(client, "V1", "u1")
    assert [o["seat_id"] for o in order_list(client, "u1")] == ["V1", "R3", "R1"]


def test_orders_cancelled_keeps_position_and_changes_status(client):
    a = book(client, "V1", "u1")
    b = book(client, "R1", "u1")
    c3 = book(client, "R2", "u1")
    cancel(client, b["reservation_id"], "u1")
    lst = order_list(client, "u1")
    assert [o["reservation_id"] for o in lst] == [
        c3["reservation_id"], b["reservation_id"], a["reservation_id"],
    ]
    assert [o["status"] for o in lst] == ["CONFIRMED", "CANCELLED", "CONFIRMED"]
    assert lst[1]["payment_status"] == "REFUNDED"
    assert lst[1]["amount"] == 70000


def test_orders_rebooking_cancelled_seat_adds_new_order_at_top(client):
    first = book(client, "V1", "u1")
    cancel(client, first["reservation_id"], "u1")
    second = book(client, "V1", "u1")
    lst = order_list(client, "u1")
    assert [o["reservation_id"] for o in lst] == [second["reservation_id"], first["reservation_id"]]
    assert [o["status"] for o in lst] == ["CONFIRMED", "CANCELLED"]


def test_orders_are_per_user(client):
    a = book(client, "V1", "u1")
    b = book(client, "V2", "u2")
    assert [o["reservation_id"] for o in order_list(client, "u1")] == [a["reservation_id"]]
    assert [o["reservation_id"] for o in order_list(client, "u2")] == [b["reservation_id"]]


def test_orders_filter_confirmed(client):
    a = book(client, "V1", "u1")
    b = book(client, "R1", "u1")
    c3 = book(client, "R2", "u1")
    cancel(client, b["reservation_id"], "u1")
    r = orders(client, "u1", "CONFIRMED")
    assert r.status_code == 200
    assert [o["reservation_id"] for o in r.json()["orders"]] == [c3["reservation_id"], a["reservation_id"]]
    assert all(o["status"] == "CONFIRMED" for o in r.json()["orders"])


def test_orders_filter_cancelled(client):
    a = book(client, "V1", "u1")
    b = book(client, "R1", "u1")
    c3 = book(client, "R2", "u1")
    cancel(client, a["reservation_id"], "u1")
    cancel(client, c3["reservation_id"], "u1")
    r = orders(client, "u1", "CANCELLED")
    assert r.status_code == 200
    assert [o["reservation_id"] for o in r.json()["orders"]] == [c3["reservation_id"], a["reservation_id"]]
    assert b["reservation_id"] not in [o["reservation_id"] for o in r.json()["orders"]]


def test_orders_filter_with_no_match_is_empty_200(client):
    book(client, "V1", "u1")
    r = orders(client, "u1", "CANCELLED")
    assert r.status_code == 200
    assert r.json() == {"user_id": "u1", "orders": []}


@pytest.mark.parametrize("bad", ["BOGUS", "confirmed", "PAID", "REFUNDED", "CONFIRMED,CANCELLED"])
def test_orders_invalid_status_422(client, bad):
    book(client, "V1", "u1")
    assert orders(client, "u1", bad).status_code == 422


def test_orders_exclude_declined_payments(client):
    hold(client, "V1", "u1")
    assert pay(client, "V1", "u1", token=DECLINED).status_code == 402
    assert order_list(client, "u1") == []
    book(client, "V2", "u1")
    assert [o["seat_id"] for o in order_list(client, "u1")] == ["V2"]


def test_orders_exclude_confirm_only_reservations(client):
    hold(client, "V1", "u1")
    confirm(client, "V1", "u1")
    assert client.get("/users/u1/reservations").json()["reservations"] == [{"concert_id": 2, "seat_id": "V1"}]
    assert order_list(client, "u1") == []
    book(client, "V2", "u1")
    assert [o["seat_id"] for o in order_list(client, "u1")] == ["V2"]


def test_orders_differ_from_reservations_list_after_cancel(client):
    a = book(client, "V1", "u1")
    cancel(client, a["reservation_id"], "u1")
    assert client.get("/users/u1/reservations").json()["reservations"] == []
    assert len(order_list(client, "u1")) == 1


def test_orders_exclude_seed_reserved_seat(client):
    # A5는 시드로 RESERVED일 뿐 결제 주문이 아니다 — 누구의 주문에도 나타나지 않는다
    assert pay(client, "A5", "u1", concert_id=1).status_code == 409
    for u in ("u1", "u2"):
        assert all(o["seat_id"] != "A5" for o in order_list(client, u))
    book(client, "A1", "u1", concert_id=1)
    assert [o["seat_id"] for o in order_list(client, "u1")] == ["A1"]


def test_orders_not_created_by_failed_payment_409(client):
    assert pay(client, "V1", "u1").status_code == 409
    assert order_list(client, "u1") == []


def test_orders_unaffected_by_expired_hold(plain):
    c, now = plain
    hold(c, "V1", "u1")
    now[0] += TTL
    assert pay(c, "V1", "u1").status_code == 409
    assert order_list(c, "u1") == []


def test_orders_reflect_price_at_payment_time_per_order(client):
    a = book(client, "R1", "u1")
    put_price(client, "R", 90000)
    b = book(client, "R2", "u1")
    lst = order_list(client, "u1")
    assert [o["reservation_id"] for o in lst] == [b["reservation_id"], a["reservation_id"]]
    assert [o["amount"] for o in lst] == [90000, 70000]


def test_orders_apps_do_not_share_state():
    c1, _ = make_client()
    c2, _ = make_client()
    book(c1, "V1", "u1")
    assert order_list(c2, "u1") == []


# ---------- 하위 호환 ----------

def test_create_app_existing_kwargs_still_work():
    app = create_app(clock=lambda: 0.0, hold_ttl_seconds=TTL, admit_limit=3)
    c = TestClient(app)
    assert c.get("/concerts/2").status_code == 200
    assert pay(c, "V1", "u1").status_code == 409


def test_existing_seat_object_shape_on_both_concerts(client):
    for cid in (1, 2):
        seats = client.get(f"/concerts/{cid}/seats").json()["seats"]
        assert all(set(s) == {"seat_id", "status", "held_by"} for s in seats)
    assert client.get("/concerts/2/seats").status_code == 200


# ---------- 동시성 ----------

def test_concurrent_payments_and_price_change_amounts_consistent():
    for _ in range(5):
        c, _ = make_client()
        for seat, user in (("R1", "u1"), ("R2", "u2"), ("R3", "u3")):
            assert hold(c, seat, user).status_code == 200
        n = 4
        barrier = threading.Barrier(n)

        def attempt(i):
            barrier.wait()
            if i == 3:
                return "put", put_price(c, "R", 90000)
            seat, user = (("R1", "u1"), ("R2", "u2"), ("R3", "u3"))[i]
            return "pay", pay(c, seat, user)

        with ThreadPoolExecutor(max_workers=n) as ex:
            results = list(ex.map(attempt, range(n)))

        puts = [r for k, r in results if k == "put"]
        pays = [r for k, r in results if k == "pay"]
        assert [p.status_code for p in puts] == [200]
        assert [p.status_code for p in pays] == [201, 201, 201]
        for p in pays:
            body = p.json()
            assert body["amount"] in (70000, 90000)
            o = next(o for o in order_list(c, body["user_id"]) if o["reservation_id"] == body["reservation_id"])
            assert o["amount"] == body["amount"]
            assert get_res(c, body["reservation_id"]).json()["amount"] == body["amount"]
        assert grade_by_name(c, "R")["price"] == 90000
        assert price_of_seat(c, "R1") == 90000


def test_concurrent_price_puts_all_ok_and_final_price_consistent():
    c, _ = make_client()
    n = 20
    prices = [100000 + i for i in range(n)]
    barrier = threading.Barrier(n)

    def attempt(i):
        barrier.wait()
        return put_price(c, "VIP", prices[i])

    with ThreadPoolExecutor(max_workers=n) as ex:
        results = list(ex.map(attempt, range(n)))

    assert [r.status_code for r in results] == [200] * n
    final = grade_by_name(c, "VIP")["price"]
    assert final in prices
    assert price_of_seat(c, "V1") == final
    assert price_of_seat(c, "V2") == final
    assert grade_by_name(c, "R")["price"] == 70000


def test_concurrent_holds_on_vip_seat_decrease_available_count_once():
    c, _ = make_client()
    n = 20
    barrier = threading.Barrier(n)

    def attempt(i):
        barrier.wait()
        return hold(c, "V1", f"user{i}")

    with ThreadPoolExecutor(max_workers=n) as ex:
        results = list(ex.map(attempt, range(n)))

    codes = [r.status_code for r in results]
    assert codes.count(200) == 1
    assert codes.count(409) == n - 1
    assert grade_by_name(c, "VIP") == grade_obj("VIP", 150000, 2, 1)
    assert grade_by_name(c, "R")["available_count"] == 3

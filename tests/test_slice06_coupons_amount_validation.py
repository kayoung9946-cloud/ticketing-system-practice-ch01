"""슬라이스 6: 쿠폰·결제 금액 검증 (docs/slices/slice-06-coupons-amount-validation.md)."""
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from backend.app.main import create_app

TTL = 60
OK = "tok_ok"
DECLINED = "tok_declined"
RES_KEYS = {"reservation_id", "concert_id", "seat_id", "user_id", "status", "amount", "payment_status"}
QUOTE_KEYS = {"concert_id", "seat_id", "grade", "price", "coupon_code", "discount", "amount"}
PAYMENT_KEYS = QUOTE_KEYS | {"reservation_id"}
COUPON_KEYS = {"code", "type", "value", "min_amount", "grade", "usage_limit", "used_count"}

NOT_FOUND = {"detail": "coupon not found"}
NOT_APPLICABLE = {"detail": "coupon not applicable"}
ALREADY_USED = {"detail": "coupon already used"}
EXHAUSTED = {"detail": "coupon exhausted"}
MISMATCH = {"detail": "amount mismatch"}
NOT_HELD = {"detail": "seat not held by user"}


def make_client(admit_limit=None, now=None):
    now = now if now is not None else [1000.0]
    app = create_app(clock=lambda: now[0], hold_ttl_seconds=TTL, admit_limit=admit_limit)
    return TestClient(app), now


@pytest.fixture
def client():
    return make_client()[0]


def hold(c, seat_id, user_id, concert_id=2):
    return c.post(f"/concerts/{concert_id}/seats/{seat_id}/hold", json={"user_id": user_id})


def release(c, seat_id, user_id, concert_id=2):
    return c.post(f"/concerts/{concert_id}/seats/{seat_id}/release", json={"user_id": user_id})


def pay(c, seat_id, user_id, coupon=None, expected=None, token=OK, concert_id=2, **extra):
    body = {"user_id": user_id, "card_token": token}
    if coupon is not None:
        body["coupon_code"] = coupon
    if expected is not None:
        body["expected_amount"] = expected
    body.update(extra)
    return c.post(f"/concerts/{concert_id}/seats/{seat_id}/payments", json=body)


def quote(c, seat_id, user_id, coupon=None, concert_id=2, raw=None):
    body = raw if raw is not None else {"user_id": user_id}
    if raw is None and coupon is not None:
        body["coupon_code"] = coupon
    return c.post(f"/concerts/{concert_id}/seats/{seat_id}/quote", json=body)


def coupon(c, code):
    return c.get(f"/coupons/{code}")


def used(c, code):
    return coupon(c, code).json()["used_count"]


def cancel(c, rid, user_id):
    return c.post(f"/reservations/{rid}/cancel", json={"user_id": user_id})


def get_res(c, rid):
    return c.get(f"/reservations/{rid}")


def payment_info(c, rid):
    return c.get(f"/reservations/{rid}/payment")


def put_price(c, grade, price, concert_id=2):
    return c.put(f"/concerts/{concert_id}/grades/{grade}/price", json={"price": price})


def orders(c, user_id):
    return c.get(f"/users/{user_id}/orders").json()["orders"]


def seat_of(c, seat_id, concert_id=2):
    seats = c.get(f"/concerts/{concert_id}/seats").json()["seats"]
    return next(s for s in seats if s["seat_id"] == seat_id)


def held(seat_id, user_id):
    return {"seat_id": seat_id, "status": "HELD", "held_by": user_id}


def book(c, seat_id, user_id, coupon_code=None, concert_id=2):
    assert hold(c, seat_id, user_id, concert_id).status_code == 200
    r = pay(c, seat_id, user_id, coupon=coupon_code, concert_id=concert_id)
    assert r.status_code == 201, r.text
    return r.json()


def quote_obj(concert_id, seat_id, grade, price, code, discount, amount):
    return {
        "concert_id": concert_id, "seat_id": seat_id, "grade": grade, "price": price,
        "coupon_code": code, "discount": discount, "amount": amount,
    }


# ---------- 쿠폰 조회 ----------

@pytest.mark.parametrize("code,expected", [
    ("WELCOME10", {"code": "WELCOME10", "type": "PERCENT", "value": 10, "min_amount": 0,
                   "grade": None, "usage_limit": None, "used_count": 0}),
    ("FLAT20000", {"code": "FLAT20000", "type": "FIXED", "value": 20000, "min_amount": 100000,
                   "grade": None, "usage_limit": None, "used_count": 0}),
    ("VIP30", {"code": "VIP30", "type": "PERCENT", "value": 30, "min_amount": 0,
               "grade": "VIP", "usage_limit": None, "used_count": 0}),
    ("LIMITED3", {"code": "LIMITED3", "type": "FIXED", "value": 5000, "min_amount": 0,
                  "grade": None, "usage_limit": 3, "used_count": 0}),
])
def test_get_seed_coupons(client, code, expected):
    r = coupon(client, code)
    assert r.status_code == 200
    assert r.json() == expected
    assert set(r.json()) == COUPON_KEYS


def test_get_unknown_coupon_404(client):
    r = coupon(client, "NOPE")
    assert r.status_code == 404
    assert r.json() == NOT_FOUND


def test_coupon_code_is_case_sensitive(client):
    r = coupon(client, "welcome10")
    assert r.status_code == 404
    assert r.json() == NOT_FOUND


def test_used_count_increments_on_payment(client):
    book(client, "V1", "u1", "LIMITED3")
    assert used(client, "LIMITED3") == 1
    book(client, "V2", "u2", "LIMITED3")
    assert used(client, "LIMITED3") == 2
    assert used(client, "WELCOME10") == 0


def test_used_count_unchanged_by_payment_without_coupon(client):
    book(client, "V1", "u1")
    assert [used(client, c) for c in ("WELCOME10", "FLAT20000", "VIP30", "LIMITED3")] == [0, 0, 0, 0]


def test_used_count_decrements_on_cancel(client):
    created = book(client, "V1", "u1", "WELCOME10")
    assert used(client, "WELCOME10") == 1
    cancel(client, created["reservation_id"], "u1")
    assert used(client, "WELCOME10") == 0


# ---------- 견적 ----------

def test_quote_without_coupon_omitted(client):
    r = quote(client, "V1", "u1")
    assert r.status_code == 200
    assert r.json() == quote_obj(2, "V1", "VIP", 150000, None, 0, 150000)
    assert set(r.json()) == QUOTE_KEYS


def test_quote_with_null_coupon_same_as_omitted(client):
    r = client.post("/concerts/2/seats/V1/quote", json={"user_id": "u1", "coupon_code": None})
    assert r.status_code == 200
    assert r.json() == quote_obj(2, "V1", "VIP", 150000, None, 0, 150000)


def test_quote_percent_welcome10_vip(client):
    assert quote(client, "V1", "u1", "WELCOME10").json() == quote_obj(2, "V1", "VIP", 150000, "WELCOME10", 15000, 135000)


def test_quote_percent_welcome10_r(client):
    assert quote(client, "R1", "u1", "WELCOME10").json() == quote_obj(2, "R1", "R", 70000, "WELCOME10", 7000, 63000)


def test_quote_welcome10_on_concert_1(client):
    assert quote(client, "A1", "u1", "WELCOME10", concert_id=1).json() == quote_obj(1, "A1", "R", 50000, "WELCOME10", 5000, 45000)


def test_quote_percent_floors_discount(client):
    put_price(client, "R", 105)  # 10% = 10.5 -> 10
    assert quote(client, "R1", "u1", "WELCOME10").json() == quote_obj(2, "R1", "R", 105, "WELCOME10", 10, 95)


def test_quote_percent_floors_when_discount_below_one(client):
    put_price(client, "R", 9)  # 0.9 -> 0
    assert quote(client, "R1", "u1", "WELCOME10").json() == quote_obj(2, "R1", "R", 9, "WELCOME10", 0, 9)


def test_quote_percent_floor_vip30(client):
    put_price(client, "VIP", 101)  # 30.3 -> 30
    assert quote(client, "V1", "u1", "VIP30").json() == quote_obj(2, "V1", "VIP", 101, "VIP30", 30, 71)


def test_quote_vip30_on_vip(client):
    assert quote(client, "V1", "u1", "VIP30").json() == quote_obj(2, "V1", "VIP", 150000, "VIP30", 45000, 105000)


def test_quote_vip30_not_applicable_to_r_grade(client):
    r = quote(client, "R1", "u1", "VIP30")
    assert r.status_code == 409
    assert r.json() == NOT_APPLICABLE


def test_quote_vip30_not_applicable_on_concert_1(client):
    r = quote(client, "A1", "u1", "VIP30", concert_id=1)
    assert r.status_code == 409
    assert r.json() == NOT_APPLICABLE


def test_quote_fixed_flat20000_on_vip(client):
    assert quote(client, "V1", "u1", "FLAT20000").json() == quote_obj(2, "V1", "VIP", 150000, "FLAT20000", 20000, 130000)


def test_quote_flat20000_below_min_amount_409(client):
    r = quote(client, "R1", "u1", "FLAT20000")  # 70000 < 100000
    assert r.status_code == 409
    assert r.json() == NOT_APPLICABLE


def test_quote_flat20000_concert_1_below_min_409(client):
    r = quote(client, "A1", "u1", "FLAT20000", concert_id=1)
    assert r.status_code == 409
    assert r.json() == NOT_APPLICABLE


def test_quote_flat20000_min_amount_boundary(client):
    put_price(client, "R", 99999)
    r = quote(client, "R1", "u1", "FLAT20000")
    assert r.status_code == 409
    assert r.json() == NOT_APPLICABLE
    put_price(client, "R", 100000)
    r = quote(client, "R1", "u1", "FLAT20000")
    assert r.status_code == 200
    assert r.json() == quote_obj(2, "R1", "R", 100000, "FLAT20000", 20000, 80000)


def test_quote_fixed_discount_capped_at_price(client):
    put_price(client, "R", 3000)  # LIMITED3 5000 > 3000
    assert quote(client, "R1", "u1", "LIMITED3").json() == quote_obj(2, "R1", "R", 3000, "LIMITED3", 3000, 0)


def test_quote_fixed_discount_equal_to_price(client):
    put_price(client, "R", 5000)
    assert quote(client, "R1", "u1", "LIMITED3").json() == quote_obj(2, "R1", "R", 5000, "LIMITED3", 5000, 0)


def test_quote_limited3_normal(client):
    assert quote(client, "R1", "u1", "LIMITED3").json() == quote_obj(2, "R1", "R", 70000, "LIMITED3", 5000, 65000)


def test_quote_reflects_current_price_after_change(client):
    put_price(client, "VIP", 200000)
    assert quote(client, "V1", "u1", "WELCOME10").json() == quote_obj(2, "V1", "VIP", 200000, "WELCOME10", 20000, 180000)


def test_quote_unknown_coupon_404(client):
    r = quote(client, "V1", "u1", "NOPE")
    assert r.status_code == 404
    assert r.json() == NOT_FOUND


def test_quote_coupon_is_case_sensitive(client):
    r = quote(client, "V1", "u1", "welcome10")
    assert r.status_code == 404
    assert r.json() == NOT_FOUND


def test_quote_unknown_concert_404(client):
    r = quote(client, "V1", "u1", concert_id=999)
    assert r.status_code == 404
    assert r.json() == {"detail": "concert not found"}


def test_quote_unknown_seat_404(client):
    r = quote(client, "ZZ", "u1")
    assert r.status_code == 404
    assert r.json() == {"detail": "seat not found"}


def test_quote_404_concert_before_seat_before_coupon(client):
    assert quote(client, "ZZ", "u1", "NOPE", concert_id=999).json() == {"detail": "concert not found"}
    assert quote(client, "ZZ", "u1", "NOPE").json() == {"detail": "seat not found"}


def test_quote_works_for_any_seat_status(client):
    hold(client, "V1", "u2")                      # HELD by other
    assert quote(client, "V1", "u1", "WELCOME10").status_code == 200
    assert quote(client, "V2", "u1", "WELCOME10").status_code == 200  # AVAILABLE
    book(client, "R1", "u2")                      # RESERVED
    assert quote(client, "R1", "u1", "WELCOME10").status_code == 200
    assert quote(client, "A5", "u1", "WELCOME10", concert_id=1).json() == quote_obj(1, "A5", "R", 50000, "WELCOME10", 5000, 45000)


def test_quote_works_for_expired_hold(client):
    c, now = make_client()
    hold(c, "V1", "u2")
    now[0] += TTL
    assert quote(c, "V1", "u1").status_code == 200


def test_quote_has_no_side_effects(client):
    hold(client, "V1", "u1")
    before_seats = client.get("/concerts/2/seats").json()
    for code in ("WELCOME10", "FLAT20000", "VIP30", "LIMITED3"):
        assert quote(client, "V1", "u1", code).status_code == 200
    assert client.get("/concerts/2/seats").json() == before_seats
    assert seat_of(client, "V1") == held("V1", "u1")
    assert [used(client, c) for c in ("WELCOME10", "FLAT20000", "VIP30", "LIMITED3")] == [0, 0, 0, 0]
    assert client.get("/users/u1/reservations").json()["reservations"] == []
    assert orders(client, "u1") == []
    # 견적 후에도 같은 쿠폰으로 결제 가능
    assert pay(client, "V1", "u1", coupon="WELCOME10").status_code == 201


def test_quote_repeatable_does_not_consume_coupon_for_user(client):
    for _ in range(5):
        assert quote(client, "R1", "u1", "LIMITED3").status_code == 200
    assert used(client, "LIMITED3") == 0


def test_quote_already_used_409_after_payment(client):
    book(client, "V1", "u1", "WELCOME10")
    r = quote(client, "V2", "u1", "WELCOME10")
    assert r.status_code == 409
    assert r.json() == ALREADY_USED
    assert quote(client, "V2", "u2", "WELCOME10").status_code == 200  # 다른 사용자는 가능


def test_quote_exhausted_409(client):
    book(client, "V1", "u1", "LIMITED3")
    book(client, "V2", "u2", "LIMITED3")
    book(client, "R1", "u3", "LIMITED3")
    r = quote(client, "R2", "u4", "LIMITED3")
    assert r.status_code == 409
    assert r.json() == EXHAUSTED


def test_quote_check_order_not_applicable_before_already_used(client):
    book(client, "V1", "u1", "VIP30")
    r = quote(client, "R1", "u1", "VIP30")  # 등급 불일치 + 이미 사용
    assert r.status_code == 409
    assert r.json() == NOT_APPLICABLE


def test_quote_check_order_already_used_before_exhausted(client):
    book(client, "V1", "u1", "LIMITED3")
    book(client, "V2", "u2", "LIMITED3")
    book(client, "R1", "u3", "LIMITED3")
    r = quote(client, "R2", "u1", "LIMITED3")  # u1은 이미 사용 + 한도 도달
    assert r.status_code == 409
    assert r.json() == ALREADY_USED


def test_quote_missing_body_422(client):
    assert client.post("/concerts/2/seats/V1/quote").status_code == 422


def test_quote_missing_user_id_422(client):
    assert quote(client, "V1", "u1", raw={"coupon_code": "WELCOME10"}).status_code == 422


def test_quote_empty_user_id_422(client):
    assert quote(client, "V1", "", raw={"user_id": ""}).status_code == 422


@pytest.mark.parametrize("bad", [123, None, ["a"], {"x": 1}])
def test_quote_non_string_user_id_422(client, bad):
    assert quote(client, "V1", "u1", raw={"user_id": bad}).status_code == 422


@pytest.mark.parametrize("bad", ["", 123, True, ["a"], {"x": 1}])
def test_quote_invalid_coupon_code_422(client, bad):
    assert quote(client, "V1", "u1", raw={"user_id": "u1", "coupon_code": bad}).status_code == 422


# ---------- 결제: 쿠폰 적용 ----------

def test_pay_without_coupon_backward_compatible(client):
    hold(client, "V1", "u1")
    r = pay(client, "V1", "u1")
    assert r.status_code == 201
    body = r.json()
    assert set(body) == RES_KEYS
    assert body["amount"] == 150000
    assert body["status"] == "CONFIRMED"
    assert body["payment_status"] == "PAID"


def test_pay_with_null_coupon_and_null_expected_same_as_omitted(client):
    hold(client, "V1", "u1")
    r = client.post("/concerts/2/seats/V1/payments", json={
        "user_id": "u1", "card_token": OK, "coupon_code": None, "expected_amount": None,
    })
    assert r.status_code == 201
    assert r.json()["amount"] == 150000


@pytest.mark.parametrize("seat,code,amount", [
    ("V1", "WELCOME10", 135000),
    ("R1", "WELCOME10", 63000),
    ("V1", "VIP30", 105000),
    ("V1", "FLAT20000", 130000),
    ("R1", "LIMITED3", 65000),
])
def test_pay_applies_coupon_amount(client, seat, code, amount):
    created = book(client, seat, "u1", code)
    assert set(created) == RES_KEYS
    assert created["amount"] == amount
    assert coupon(client, code).json()["used_count"] == 1


def test_pay_coupon_on_concert_1(client):
    assert book(client, "A1", "u1", "WELCOME10", concert_id=1)["amount"] == 45000


def test_pay_amount_matches_quote(client):
    q = quote(client, "V1", "u1", "VIP30").json()
    created = book(client, "V1", "u1", "VIP30")
    assert created["amount"] == q["amount"]


def test_pay_percent_floors(client):
    put_price(client, "R", 105)
    assert book(client, "R1", "u1", "WELCOME10")["amount"] == 95


def test_pay_fixed_capped_amount_zero_ok(client):
    put_price(client, "R", 3000)
    created = book(client, "R1", "u1", "LIMITED3")
    assert created["amount"] == 0
    assert created["status"] == "CONFIRMED"
    assert seat_of(client, "R1") == {"seat_id": "R1", "status": "RESERVED", "held_by": None}


def test_pay_coupon_flat_boundary_uses_price_at_payment_time(client):
    hold(client, "R1", "u1")
    put_price(client, "R", 100000)  # 선점 후 가격 변경
    r = pay(client, "R1", "u1", coupon="FLAT20000")
    assert r.status_code == 201
    assert r.json()["amount"] == 80000


def test_pay_coupon_reflected_in_order_and_reservation(client):
    created = book(client, "V1", "u1", "WELCOME10")
    o = orders(client, "u1")[0]
    assert o["amount"] == 135000
    assert o["reservation_id"] == created["reservation_id"]
    assert get_res(client, created["reservation_id"]).json()["amount"] == 135000
    assert set(o) == {
        "reservation_id", "show_id", "title", "concert_id", "starts_at",
        "seat_id", "grade", "amount", "status", "payment_status",
    }


def test_pay_coupon_does_not_change_seat_or_reservation_list_shape(client):
    book(client, "V1", "u1", "WELCOME10")
    assert used(client, "WELCOME10") == 1
    assert seat_of(client, "V1") == {"seat_id": "V1", "status": "RESERVED", "held_by": None}
    assert client.get("/users/u1/reservations").json() == {
        "user_id": "u1", "reservations": [{"concert_id": 2, "seat_id": "V1"}],
    }


def test_pay_different_users_can_use_same_coupon(client):
    book(client, "V1", "u1", "WELCOME10")
    book(client, "V2", "u2", "WELCOME10")
    assert used(client, "WELCOME10") == 2


def test_pay_same_user_can_use_different_coupons(client):
    book(client, "V1", "u1", "WELCOME10")
    assert book(client, "V2", "u1", "VIP30")["amount"] == 105000
    assert used(client, "WELCOME10") == 1
    assert used(client, "VIP30") == 1


def test_pay_same_user_can_pay_again_without_coupon(client):
    book(client, "V1", "u1", "WELCOME10")
    assert book(client, "V2", "u1")["amount"] == 150000
    assert used(client, "WELCOME10") == 1


# ---------- 결제: 쿠폰 오류 4종 ----------

def test_pay_unknown_coupon_404_and_nothing_changes(client):
    hold(client, "V1", "u1")
    r = pay(client, "V1", "u1", coupon="NOPE")
    assert r.status_code == 404
    assert r.json() == NOT_FOUND
    assert seat_of(client, "V1") == held("V1", "u1")
    assert client.get("/users/u1/reservations").json()["reservations"] == []
    assert orders(client, "u1") == []


def test_pay_not_applicable_409_and_nothing_changes(client):
    hold(client, "R1", "u1")
    r = pay(client, "R1", "u1", coupon="VIP30")
    assert r.status_code == 409
    assert r.json() == NOT_APPLICABLE
    assert seat_of(client, "R1") == held("R1", "u1")
    assert used(client, "VIP30") == 0
    assert orders(client, "u1") == []


def test_pay_min_amount_not_applicable_409(client):
    hold(client, "R1", "u1")
    r = pay(client, "R1", "u1", coupon="FLAT20000")
    assert r.status_code == 409
    assert r.json() == NOT_APPLICABLE
    assert seat_of(client, "R1") == held("R1", "u1")


def test_pay_already_used_409_and_second_hold_kept(client):
    book(client, "V1", "u1", "WELCOME10")
    hold(client, "V2", "u1")
    r = pay(client, "V2", "u1", coupon="WELCOME10")
    assert r.status_code == 409
    assert r.json() == ALREADY_USED
    assert seat_of(client, "V2") == held("V2", "u1")
    assert used(client, "WELCOME10") == 1
    assert len(orders(client, "u1")) == 1


def test_pay_exhausted_409_and_hold_kept(client):
    book(client, "V1", "u1", "LIMITED3")
    book(client, "V2", "u2", "LIMITED3")
    book(client, "R1", "u3", "LIMITED3")
    hold(client, "R2", "u4")
    r = pay(client, "R2", "u4", coupon="LIMITED3")
    assert r.status_code == 409
    assert r.json() == EXHAUSTED
    assert seat_of(client, "R2") == held("R2", "u4")
    assert used(client, "LIMITED3") == 3
    assert orders(client, "u4") == []
    # 쿠폰 없이는 같은 선점으로 결제 가능
    assert pay(client, "R2", "u4").status_code == 201


def test_pay_coupon_error_leaves_hold_retryable_without_coupon(client):
    hold(client, "V1", "u1")
    assert pay(client, "V1", "u1", coupon="NOPE").status_code == 404
    r = pay(client, "V1", "u1")
    assert r.status_code == 201
    assert r.json()["amount"] == 150000


def test_pay_check_order_seat_not_held_before_coupon_errors(client):
    r = pay(client, "V1", "u1", coupon="NOPE")  # 선점 없음
    assert r.status_code == 409
    assert r.json() == NOT_HELD


def test_pay_check_order_404_before_coupon(client):
    assert pay(client, "V1", "u1", coupon="NOPE", concert_id=999).json() == {"detail": "concert not found"}
    assert pay(client, "ZZ", "u1", coupon="NOPE").json() == {"detail": "seat not found"}


def test_pay_check_order_not_applicable_before_already_used(client):
    book(client, "V1", "u1", "VIP30")
    hold(client, "R1", "u1")
    r = pay(client, "R1", "u1", coupon="VIP30")
    assert r.status_code == 409
    assert r.json() == NOT_APPLICABLE


def test_pay_check_order_already_used_before_exhausted(client):
    book(client, "V1", "u1", "LIMITED3")
    book(client, "V2", "u2", "LIMITED3")
    book(client, "R1", "u3", "LIMITED3")
    hold(client, "R2", "u1")
    r = pay(client, "R2", "u1", coupon="LIMITED3")
    assert r.status_code == 409
    assert r.json() == ALREADY_USED


def test_pay_check_order_coupon_error_before_amount_mismatch(client):
    hold(client, "V1", "u1")
    r = pay(client, "V1", "u1", coupon="NOPE", expected=1)
    assert r.status_code == 404
    assert r.json() == NOT_FOUND


def test_pay_check_order_coupon_error_before_declined(client):
    hold(client, "V1", "u1")
    r = pay(client, "V1", "u1", coupon="NOPE", token=DECLINED)
    assert r.status_code == 404
    assert r.json() == NOT_FOUND
    assert seat_of(client, "V1") == held("V1", "u1")  # 거절 경로(선점 해제)로 가지 않았다


def test_pay_check_order_mismatch_before_declined(client):
    hold(client, "V1", "u1")
    r = pay(client, "V1", "u1", expected=1, token=DECLINED)
    assert r.status_code == 409
    assert r.json() == MISMATCH
    assert seat_of(client, "V1") == held("V1", "u1")


# ---------- 결제: expected_amount ----------

def test_pay_expected_amount_matches_ok(client):
    hold(client, "V1", "u1")
    r = pay(client, "V1", "u1", expected=150000)
    assert r.status_code == 201
    assert r.json()["amount"] == 150000


def test_pay_expected_amount_with_coupon_matches_ok(client):
    hold(client, "V1", "u1")
    r = pay(client, "V1", "u1", coupon="WELCOME10", expected=135000)
    assert r.status_code == 201
    assert r.json()["amount"] == 135000


def test_pay_expected_amount_zero_ok_when_amount_zero(client):
    put_price(client, "R", 3000)
    hold(client, "R1", "u1")
    r = pay(client, "R1", "u1", coupon="LIMITED3", expected=0)
    assert r.status_code == 201
    assert r.json()["amount"] == 0


def test_pay_expected_amount_zero_mismatch_when_amount_positive(client):
    hold(client, "V1", "u1")
    r = pay(client, "V1", "u1", expected=0)
    assert r.status_code == 409
    assert r.json() == MISMATCH


def test_pay_expected_amount_mismatch_409_hold_kept_nothing_changes(client):
    hold(client, "V1", "u1")
    r = pay(client, "V1", "u1", coupon="WELCOME10", expected=150000)  # 할인 전 금액을 기대
    assert r.status_code == 409
    assert r.json() == MISMATCH
    assert seat_of(client, "V1") == held("V1", "u1")
    assert used(client, "WELCOME10") == 0
    assert orders(client, "u1") == []
    assert client.get("/users/u1/reservations").json()["reservations"] == []


def test_pay_expected_amount_mismatch_without_coupon(client):
    hold(client, "V1", "u1")
    r = pay(client, "V1", "u1", expected=149999)
    assert r.status_code == 409
    assert r.json() == MISMATCH


def test_pay_expected_amount_mismatch_then_retry_with_correct_amount(client):
    hold(client, "V1", "u1")
    assert pay(client, "V1", "u1", expected=1).status_code == 409
    assert pay(client, "V1", "u1", expected=150000).status_code == 201


def test_pay_expected_amount_detects_price_change_after_quote(client):
    hold(client, "V1", "u1")
    expected = quote(client, "V1", "u1").json()["amount"]
    put_price(client, "VIP", 200000)
    r = pay(client, "V1", "u1", expected=expected)
    assert r.status_code == 409
    assert r.json() == MISMATCH
    assert seat_of(client, "V1") == held("V1", "u1")
    new_expected = quote(client, "V1", "u1").json()["amount"]
    assert new_expected == 200000
    assert pay(client, "V1", "u1", expected=new_expected).status_code == 201


def test_pay_expected_amount_not_checked_when_seat_not_held(client):
    r = pay(client, "V1", "u1", expected=1)
    assert r.status_code == 409
    assert r.json() == NOT_HELD


@pytest.mark.parametrize("bad", [True, False, "100", 1.5, -1, -150000, [1], {"x": 1}])
def test_pay_invalid_expected_amount_422_and_hold_kept(client, bad):
    hold(client, "V1", "u1")
    r = pay(client, "V1", "u1", **{"expected_amount": bad})
    assert r.status_code == 422
    assert seat_of(client, "V1") == held("V1", "u1")


@pytest.mark.parametrize("bad", ["", 123, True, ["a"], {"x": 1}])
def test_pay_invalid_coupon_code_422_and_hold_kept(client, bad):
    hold(client, "V1", "u1")
    r = pay(client, "V1", "u1", **{"coupon_code": bad})
    assert r.status_code == 422
    assert seat_of(client, "V1") == held("V1", "u1")


def test_pay_existing_422_rules_still_apply(client):
    hold(client, "V1", "u1")
    assert pay(client, "V1", "u1", token="").status_code == 422
    assert pay(client, "V1", "").status_code == 422
    assert client.post("/concerts/2/seats/V1/payments", json={"user_id": "u1"}).status_code == 422


# ---------- 결제 거절 시 쿠폰 ----------

def test_pay_declined_with_coupon_402_and_coupon_not_used(client):
    hold(client, "V1", "u1")
    r = pay(client, "V1", "u1", coupon="WELCOME10", token=DECLINED)
    assert r.status_code == 402
    assert r.json() == {"detail": "payment declined"}
    assert used(client, "WELCOME10") == 0
    assert seat_of(client, "V1") == {"seat_id": "V1", "status": "AVAILABLE", "held_by": None}
    assert orders(client, "u1") == []


def test_pay_declined_does_not_consume_limited_slot_or_user_use(client):
    hold(client, "V1", "u1")
    pay(client, "V1", "u1", coupon="LIMITED3", token=DECLINED)
    assert used(client, "LIMITED3") == 0
    created = book(client, "V1", "u1", "LIMITED3")  # 같은 사용자가 같은 쿠폰으로 다시 성공
    assert created["amount"] == 145000
    assert used(client, "LIMITED3") == 1


def test_pay_declined_with_matching_expected_amount_is_402(client):
    hold(client, "V1", "u1")
    assert quote(client, "V1", "u1", "WELCOME10").json()["amount"] == 135000
    r = pay(client, "V1", "u1", coupon="WELCOME10", expected=135000, token=DECLINED)
    assert r.status_code == 402
    assert used(client, "WELCOME10") == 0


# ---------- 결제 내역 ----------

def test_payment_info_with_coupon(client):
    created = book(client, "V1", "u1", "VIP30")
    r = payment_info(client, created["reservation_id"])
    assert r.status_code == 200
    assert r.json() == {
        "reservation_id": created["reservation_id"],
        **quote_obj(2, "V1", "VIP", 150000, "VIP30", 45000, 105000),
    }
    assert set(r.json()) == PAYMENT_KEYS


def test_payment_info_without_coupon(client):
    created = book(client, "R1", "u1")
    r = payment_info(client, created["reservation_id"])
    assert r.status_code == 200
    assert r.json() == {
        "reservation_id": created["reservation_id"],
        **quote_obj(2, "R1", "R", 70000, None, 0, 70000),
    }


def test_payment_info_unknown_404(client):
    r = payment_info(client, "nope")
    assert r.status_code == 404
    assert r.json() == {"detail": "reservation not found"}


def test_payment_info_not_for_declined_payment(client):
    hold(client, "V1", "u1")
    assert pay(client, "V1", "u1", token=DECLINED).status_code == 402
    r = payment_info(client, "1")
    assert r.status_code == 404
    assert r.json() == {"detail": "reservation not found"}
    created = book(client, "V2", "u1", "WELCOME10")  # 비교: 성공한 결제는 조회된다
    assert payment_info(client, created["reservation_id"]).status_code == 200


def test_payment_info_unchanged_after_price_change(client):
    created = book(client, "V1", "u1", "WELCOME10")
    before = payment_info(client, created["reservation_id"]).json()
    put_price(client, "VIP", 300000)
    after = payment_info(client, created["reservation_id"]).json()
    assert after == before
    assert after["price"] == 150000
    assert after["amount"] == 135000


def test_payment_info_unchanged_after_cancel(client):
    created = book(client, "V1", "u1", "WELCOME10")
    first = payment_info(client, created["reservation_id"])
    assert first.status_code == 200
    before = first.json()
    assert before["coupon_code"] == "WELCOME10"
    cancel(client, created["reservation_id"], "u1")
    assert payment_info(client, created["reservation_id"]).json() == before


def test_payment_info_for_each_reservation_is_its_own(client):
    a = book(client, "V1", "u1", "WELCOME10")
    b = book(client, "V2", "u2")
    assert payment_info(client, a["reservation_id"]).json()["coupon_code"] == "WELCOME10"
    assert payment_info(client, b["reservation_id"]).json()["coupon_code"] is None
    assert payment_info(client, b["reservation_id"]).json()["reservation_id"] == b["reservation_id"]


def test_payment_info_not_for_confirm_only_reservation(client):
    hold(client, "V1", "u1")
    client.post("/concerts/2/seats/V1/confirm", json={"user_id": "u1"})
    r = payment_info(client, "1")
    assert r.status_code == 404
    assert r.json() == {"detail": "reservation not found"}
    created = book(client, "V2", "u1", "WELCOME10")
    assert payment_info(client, created["reservation_id"]).status_code == 200


# ---------- 취소 시 쿠폰 되돌리기·환불액 ----------

def test_cancel_refund_amount_is_discounted_amount(client):
    created = book(client, "V1", "u1", "WELCOME10")
    r = cancel(client, created["reservation_id"], "u1")
    assert r.status_code == 200
    assert r.json()["amount"] == 135000
    assert r.json()["status"] == "CANCELLED"
    assert r.json()["payment_status"] == "REFUNDED"
    assert orders(client, "u1")[0]["amount"] == 135000
    assert orders(client, "u1")[0]["status"] == "CANCELLED"


def test_cancel_refund_unaffected_by_later_price_change(client):
    created = book(client, "V1", "u1", "WELCOME10")
    put_price(client, "VIP", 300000)
    assert cancel(client, created["reservation_id"], "u1").json()["amount"] == 135000


def test_cancel_restores_coupon_use_for_same_user(client):
    created = book(client, "V1", "u1", "WELCOME10")
    cancel(client, created["reservation_id"], "u1")
    assert used(client, "WELCOME10") == 0
    again = book(client, "V1", "u1", "WELCOME10")
    assert again["amount"] == 135000
    assert used(client, "WELCOME10") == 1


def test_cancel_restores_limited_capacity(client):
    a = book(client, "V1", "u1", "LIMITED3")
    book(client, "V2", "u2", "LIMITED3")
    book(client, "R1", "u3", "LIMITED3")
    hold(client, "R2", "u4")
    assert pay(client, "R2", "u4", coupon="LIMITED3").json() == EXHAUSTED
    cancel(client, a["reservation_id"], "u1")
    assert used(client, "LIMITED3") == 2
    r = pay(client, "R2", "u4", coupon="LIMITED3")
    assert r.status_code == 201
    assert used(client, "LIMITED3") == 3


def test_cancel_of_no_coupon_payment_does_not_touch_coupons(client):
    book(client, "V1", "u9", "WELCOME10")
    plain = book(client, "V2", "u1")
    cancel(client, plain["reservation_id"], "u1")
    assert used(client, "WELCOME10") == 1


def test_cancel_only_restores_its_own_coupon(client):
    a = book(client, "V1", "u1", "WELCOME10")
    book(client, "V2", "u1", "VIP30")
    cancel(client, a["reservation_id"], "u1")
    assert used(client, "WELCOME10") == 0
    assert used(client, "VIP30") == 1


def test_second_cancel_409_does_not_restore_again(client):
    a = book(client, "V1", "u1", "LIMITED3")
    book(client, "V2", "u2", "LIMITED3")
    assert cancel(client, a["reservation_id"], "u1").status_code == 200
    assert cancel(client, a["reservation_id"], "u1").status_code == 409
    assert used(client, "LIMITED3") == 1


def test_cancel_403_does_not_restore_coupon(client):
    a = book(client, "V1", "u1", "WELCOME10")
    assert cancel(client, a["reservation_id"], "u2").status_code == 403
    assert used(client, "WELCOME10") == 1


def test_cancelled_coupon_use_can_be_reapplied_by_other_user_after_exhaust(client):
    a = book(client, "V1", "u1", "LIMITED3")
    book(client, "V2", "u2", "LIMITED3")
    book(client, "R1", "u3", "LIMITED3")
    cancel(client, a["reservation_id"], "u1")
    assert quote(client, "R2", "u4", "LIMITED3").status_code == 200


# ---------- 하위 호환 ----------

def test_slice5_price_amounts_without_coupon_unchanged(client):
    assert book(client, "V1", "u1")["amount"] == 150000
    assert book(client, "R1", "u2")["amount"] == 70000
    assert book(client, "A1", "u3", concert_id=1)["amount"] == 50000


def test_reservation_object_has_no_coupon_fields(client):
    created = book(client, "V1", "u1", "WELCOME10")
    assert used(client, "WELCOME10") == 1
    assert set(created) == RES_KEYS
    assert set(get_res(client, created["reservation_id"]).json()) == RES_KEYS


def test_apps_do_not_share_coupon_usage():
    c1, _ = make_client()
    c2, _ = make_client()
    book(c1, "V1", "u1", "LIMITED3")
    assert used(c2, "LIMITED3") == 0
    assert used(c1, "LIMITED3") == 1


# ---------- 동시성 ----------

SEATS_9 = [("A1", 1), ("A2", 1), ("A3", 1), ("A4", 1), ("V1", 2), ("V2", 2), ("R1", 2), ("R2", 2), ("R3", 2)]


def test_concurrent_limited_coupon_exactly_three_succeed():
    for _ in range(3):
        c, _ = make_client()
        users = [f"u{i}" for i in range(9)]
        for (seat, cid), user in zip(SEATS_9, users):
            assert hold(c, seat, user, cid).status_code == 200
        barrier = threading.Barrier(9)

        def attempt(i):
            seat, cid = SEATS_9[i]
            barrier.wait()
            return pay(c, seat, users[i], coupon="LIMITED3", concert_id=cid)

        with ThreadPoolExecutor(max_workers=9) as ex:
            results = list(ex.map(attempt, range(9)))

        codes = [r.status_code for r in results]
        assert codes.count(201) == 3
        assert codes.count(409) == 6
        for r in results:
            if r.status_code == 409:
                assert r.json() == EXHAUSTED
        assert used(c, "LIMITED3") == 3
        for i, r in enumerate(results):
            seat, cid = SEATS_9[i]
            if r.status_code == 409:
                assert seat_of(c, seat, cid) == held(seat, users[i])  # 실패한 선점은 유지
            else:
                assert seat_of(c, seat, cid)["status"] == "RESERVED"


def test_concurrent_same_user_same_coupon_two_seats_only_one_succeeds():
    for _ in range(10):
        c, _ = make_client()
        hold(c, "V1", "u1")
        hold(c, "V2", "u1")
        barrier = threading.Barrier(2)

        def attempt(seat):
            barrier.wait()
            return pay(c, seat, "u1", coupon="WELCOME10")

        with ThreadPoolExecutor(max_workers=2) as ex:
            results = list(ex.map(attempt, ["V1", "V2"]))

        codes = sorted(r.status_code for r in results)
        assert codes == [201, 409]
        loser = next(r for r in results if r.status_code == 409)
        assert loser.json() == ALREADY_USED
        assert used(c, "WELCOME10") == 1
        assert len(orders(c, "u1")) == 1


def test_concurrent_expected_amount_payment_and_price_change():
    seen = set()
    for _ in range(10):
        c, _ = make_client()
        hold(c, "R1", "u1")
        expected = quote(c, "R1", "u1", "WELCOME10").json()["amount"]
        assert expected == 63000
        barrier = threading.Barrier(2)

        def attempt(i):
            barrier.wait()
            if i == 0:
                return "pay", pay(c, "R1", "u1", coupon="WELCOME10", expected=expected)
            return "put", put_price(c, "R", 90000)

        with ThreadPoolExecutor(max_workers=2) as ex:
            results = dict(ex.map(attempt, range(2)))

        assert results["put"].status_code == 200
        p = results["pay"]
        if p.status_code == 201:
            seen.add(201)
            assert p.json()["amount"] == expected
            assert orders(c, "u1")[0]["amount"] == expected
            assert used(c, "WELCOME10") == 1
        else:
            seen.add(409)
            assert p.status_code == 409
            assert p.json() == MISMATCH
            assert seat_of(c, "R1") == held("R1", "u1")
            assert used(c, "WELCOME10") == 0
            assert orders(c, "u1") == []
    assert seen <= {201, 409}

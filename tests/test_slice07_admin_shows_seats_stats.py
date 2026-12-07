"""슬라이스 7: 관리자 공연·회차 생성, 좌석 오픈 제어, 통계 (docs/slices/slice-07-admin-shows-seats-stats.md)."""
import threading
from concurrent.futures import ThreadPoolExecutor

import pytest
from fastapi.testclient import TestClient

from backend.app.main import create_app

TTL = 60
OK = "tok_ok"
TOKEN = "admin-token"
AH = {"X-Admin-Token": TOKEN}
START1 = "2027-01-15T19:00:00+09:00"
START2 = "2027-01-16T15:00:00+09:00"
NEW_START = "2027-02-01T19:00:00+09:00"
NO_AUTH = {"detail": "admin token required"}


def make_client(admit_limit=None, now=None, **kwargs):
    now = now if now is not None else [1000.0]
    app = create_app(clock=lambda: now[0], hold_ttl_seconds=TTL, admit_limit=admit_limit, **kwargs)
    return TestClient(app), now


@pytest.fixture
def plain():
    return make_client()


@pytest.fixture
def client(plain):
    return plain[0]


def new_concert_body(starts_at=NEW_START, grades=None, seats=None):
    return {
        "starts_at": starts_at,
        "grades": grades if grades is not None else [{"grade": "S", "price": 90000}, {"grade": "A", "price": 60000}],
        "seats": seats if seats is not None else [
            {"seat_id": "S1", "grade": "S"}, {"seat_id": "S2", "grade": "S"}, {"seat_id": "A1", "grade": "A"},
        ],
    }


def admin_show(c, title="New Show", headers=AH):
    return c.post("/admin/shows", json={"title": title}, headers=headers)


def admin_concert(c, show_id=2, body=None, headers=AH):
    return c.post(f"/admin/shows/{show_id}/concerts", json=body if body is not None else new_concert_body(), headers=headers)


def set_sales(c, concert_id, status, headers=AH):
    return c.put(f"/admin/concerts/{concert_id}/sales", json={"status": status}, headers=headers)


def admin_seats(c, concert_id=2, headers=AH):
    return c.get(f"/admin/concerts/{concert_id}/seats", headers=headers)


def set_open(c, concert_id, seat_id, value, headers=AH):
    return c.put(f"/admin/concerts/{concert_id}/seats/{seat_id}/open", json={"open": value}, headers=headers)


def cstats(c, concert_id=2):
    r = c.get(f"/admin/concerts/{concert_id}/stats", headers=AH)
    assert r.status_code == 200, r.text
    return r.json()


def sstats(c, show_id=1):
    r = c.get(f"/admin/shows/{show_id}/stats", headers=AH)
    assert r.status_code == 200, r.text
    return r.json()


def hold(c, seat_id, user_id, concert_id=2):
    return c.post(f"/concerts/{concert_id}/seats/{seat_id}/hold", json={"user_id": user_id})


def confirm(c, seat_id, user_id, concert_id=2):
    return c.post(f"/concerts/{concert_id}/seats/{seat_id}/confirm", json={"user_id": user_id})


def release(c, seat_id, user_id, concert_id=2):
    return c.post(f"/concerts/{concert_id}/seats/{seat_id}/release", json={"user_id": user_id})


def pay(c, seat_id, user_id, coupon=None, token=OK, concert_id=2):
    body = {"user_id": user_id, "card_token": token}
    if coupon is not None:
        body["coupon_code"] = coupon
    return c.post(f"/concerts/{concert_id}/seats/{seat_id}/payments", json=body)


def cancel(c, rid, user_id):
    return c.post(f"/reservations/{rid}/cancel", json={"user_id": user_id})


def book(c, seat_id, user_id, coupon=None, concert_id=2):
    assert hold(c, seat_id, user_id, concert_id).status_code == 200
    r = pay(c, seat_id, user_id, coupon=coupon, concert_id=concert_id)
    assert r.status_code == 201, r.text
    return r.json()


def put_price(c, grade, price, concert_id=2):
    return c.put(f"/concerts/{concert_id}/grades/{grade}/price", json={"price": price})


def public_seat(c, seat_id, concert_id=2):
    seats = c.get(f"/concerts/{concert_id}/seats").json()["seats"]
    return next(s for s in seats if s["seat_id"] == seat_id)


def grade_obj(c, name, concert_id=2):
    return next(g for g in c.get(f"/concerts/{concert_id}").json()["grades"] if g["grade"] == name)


def orders(c, user_id):
    return c.get(f"/users/{user_id}/orders").json()["orders"]


def admin_seat(seat_id, grade, price, status="AVAILABLE", held_by=None, open_=True):
    return {"seat_id": seat_id, "grade": grade, "price": price, "status": status, "held_by": held_by, "open": open_}


def by_grade(grade, seat_count, reserved, paid, net):
    return {"grade": grade, "seat_count": seat_count, "reserved_count": reserved, "paid_count": paid, "net_sales": net}


ADMIN_REQUESTS = [
    ("POST", "/admin/shows", {"title": "X"}),
    ("POST", "/admin/shows/1/concerts", new_concert_body()),
    ("PUT", "/admin/concerts/2/sales", {"status": "CLOSED"}),
    ("GET", "/admin/concerts/2/seats", None),
    ("PUT", "/admin/concerts/2/seats/R1/open", {"open": False}),
    ("GET", "/admin/concerts/2/stats", None),
    ("GET", "/admin/shows/1/stats", None),
]
ADMIN_IDS = [f"{m} {p}" for m, p, _ in ADMIN_REQUESTS]


def call(c, method, path, body, headers=None):
    kwargs = {"headers": headers} if headers is not None else {}
    if body is not None:
        kwargs["json"] = body
    return c.request(method, path, **kwargs)


# ---------- 관리자 인증 ----------

@pytest.mark.parametrize("method,path,body", ADMIN_REQUESTS, ids=ADMIN_IDS)
def test_admin_without_header_401(client, method, path, body):
    r = call(client, method, path, body)
    assert r.status_code == 401
    assert r.json() == NO_AUTH


@pytest.mark.parametrize("method,path,body", ADMIN_REQUESTS, ids=ADMIN_IDS)
@pytest.mark.parametrize("token", ["wrong", "", "ADMIN-TOKEN", "admin-token "])
def test_admin_wrong_token_401(client, method, path, body, token):
    r = call(client, method, path, body, headers={"X-Admin-Token": token})
    assert r.status_code == 401
    assert r.json() == NO_AUTH


@pytest.mark.parametrize("method,path,body", ADMIN_REQUESTS, ids=ADMIN_IDS)
def test_admin_with_correct_token_not_401(client, method, path, body):
    r = call(client, method, path, body, headers=AH)
    assert r.status_code != 401
    assert r.status_code in (200, 201)


@pytest.mark.parametrize("method,path", [
    ("POST", "/admin/shows"),
    ("POST", "/admin/shows/999/concerts"),
    ("PUT", "/admin/concerts/999/sales"),
    ("PUT", "/admin/concerts/999/seats/ZZ/open"),
])
def test_admin_401_before_body_validation_and_404(client, method, path):
    r = client.request(method, path, json={"garbage": True})
    assert r.status_code == 401
    assert r.json() == NO_AUTH


@pytest.mark.parametrize("method,path", [
    ("GET", "/admin/concerts/999/seats"),
    ("GET", "/admin/concerts/999/stats"),
    ("GET", "/admin/shows/999/stats"),
])
def test_admin_401_before_404_on_reads(client, method, path):
    r = client.request(method, path)
    assert r.status_code == 401
    assert r.json() == NO_AUTH


def test_admin_unauthorized_request_has_no_effect(client):
    client.post("/admin/shows", json={"title": "Sneaky"})
    client.put("/admin/concerts/2/sales", json={"status": "CLOSED"})
    client.put("/admin/concerts/2/seats/R1/open", json={"open": False})
    assert client.get("/shows/2").status_code == 404
    assert hold(client, "R1", "u1").status_code == 200  # 판매·좌석 상태 그대로
    assert admin_show(client).json()["show_id"] == 2    # 실패한 요청이 id를 소비하지 않음


def test_admin_custom_token():
    c, _ = make_client(admin_token="s3cret")
    assert c.get("/admin/concerts/2/stats", headers=AH).status_code == 401
    assert c.get("/admin/concerts/2/stats").status_code == 401
    r = c.get("/admin/concerts/2/stats", headers={"X-Admin-Token": "s3cret"})
    assert r.status_code == 200
    assert r.json()["concert_id"] == 2


def test_admin_default_token_is_admin_token_when_not_given():
    app = create_app()
    c = TestClient(app)
    assert c.get("/admin/shows/1/stats", headers=AH).status_code == 200
    assert c.get("/admin/shows/1/stats").status_code == 401


def test_admin_token_does_not_protect_public_apis(client):
    assert client.get("/concerts/2/seats").status_code == 200
    assert hold(client, "R1", "u1").status_code == 200
    assert client.get("/concerts/2/seat-prices").status_code == 200
    assert put_price(client, "R", 71000).status_code == 200  # 슬라이스 5 PUT은 토큰 없이 그대로


# ---------- 공연 생성 ----------

def test_create_show_201(client):
    r = admin_show(client, "Spring Festival")
    assert r.status_code == 201
    assert r.json() == {"show_id": 2, "title": "Spring Festival", "concerts": []}


def test_create_show_ids_increment(client):
    ids = [admin_show(client, f"S{i}").json()["show_id"] for i in range(3)]
    assert ids == [2, 3, 4]


def test_create_show_visible_via_public_api(client):
    admin_show(client, "Spring Festival")
    r = client.get("/shows/2")
    assert r.status_code == 200
    assert r.json() == {"show_id": 2, "title": "Spring Festival", "concerts": []}


def test_create_show_matches_get_shape(client):
    created = admin_show(client, "T").json()
    assert client.get(f"/shows/{created['show_id']}").json() == created


def test_create_show_seed_show_unchanged(client):
    assert admin_show(client, "Other").status_code == 201
    assert client.get("/shows/1").json()["title"] == "Winter Concert"
    assert len(client.get("/shows/1").json()["concerts"]) == 2


@pytest.mark.parametrize("body", [{}, {"title": ""}, {"title": 123}, {"title": None}, {"title": ["a"]}, {"title": True}])
def test_create_show_422(client, body):
    r = client.post("/admin/shows", json=body, headers=AH)
    assert r.status_code == 422
    assert admin_show(client).json()["show_id"] == 2  # 실패는 id를 소비하지 않는다


def test_create_show_missing_body_422(client):
    assert client.post("/admin/shows", headers=AH).status_code == 422


# ---------- 회차 생성 ----------

def test_create_concert_201_matches_public_concert_object(client):
    admin_show(client, "New Show")
    r = admin_concert(client, 2)
    assert r.status_code == 201
    assert r.json() == {
        "concert_id": 3,
        "show_id": 2,
        "title": "New Show",
        "starts_at": NEW_START,
        "grades": [
            {"grade": "S", "price": 90000, "seat_count": 2, "available_count": 2},
            {"grade": "A", "price": 60000, "seat_count": 1, "available_count": 1},
        ],
    }
    assert client.get("/concerts/3").json() == r.json()


def test_create_concert_ids_start_at_3_and_increment_across_shows(client):
    admin_show(client, "A")
    admin_show(client, "B")
    ids = [
        admin_concert(client, 2).json()["concert_id"],
        admin_concert(client, 3).json()["concert_id"],
        admin_concert(client, 1).json()["concert_id"],
    ]
    assert ids == [3, 4, 5]


def test_create_concert_on_seed_show(client):
    r = admin_concert(client, 1)
    assert r.status_code == 201
    assert r.json()["show_id"] == 1
    assert r.json()["title"] == "Winter Concert"
    assert r.json()["concert_id"] == 3


def test_create_concert_starts_at_kept_verbatim(client):
    admin_show(client)
    for i, s in enumerate(["2027-02-01T10:00:00+00:00", "2027-03-01T19:00:00.500+09:00", "2027-04-01T19:00:00-05:00"]):
        r = admin_concert(client, 2, new_concert_body(starts_at=s))
        assert r.status_code == 201
        assert r.json()["starts_at"] == s
        assert client.get(f"/concerts/{3 + i}").json()["starts_at"] == s


def test_create_concert_seat_and_grade_order_follow_body(client):
    admin_show(client)
    body = new_concert_body(
        grades=[{"grade": "B", "price": 30000}, {"grade": "A", "price": 50000}],
        seats=[{"seat_id": "z9", "grade": "A"}, {"seat_id": "b1", "grade": "B"}, {"seat_id": "a2", "grade": "A"}],
    )
    admin_concert(client, 2, body)
    assert [g["grade"] for g in client.get("/concerts/3").json()["grades"]] == ["B", "A"]
    seats = client.get("/concerts/3/seats").json()["seats"]
    assert [s["seat_id"] for s in seats] == ["z9", "b1", "a2"]
    assert all(s == {"seat_id": s["seat_id"], "status": "AVAILABLE", "held_by": None} for s in seats)
    prices = client.get("/concerts/3/seat-prices").json()["seats"]
    assert prices == [
        {"seat_id": "z9", "grade": "A", "price": 50000},
        {"seat_id": "b1", "grade": "B", "price": 30000},
        {"seat_id": "a2", "grade": "A", "price": 50000},
    ]


def test_create_concert_grade_without_seats_has_zero_counts(client):
    admin_show(client)
    body = new_concert_body(
        grades=[{"grade": "S", "price": 90000}, {"grade": "A", "price": 60000}],
        seats=[{"seat_id": "S1", "grade": "S"}],
    )
    r = admin_concert(client, 2, body)
    assert r.status_code == 201
    assert r.json()["grades"][1] == {"grade": "A", "price": 60000, "seat_count": 0, "available_count": 0}


def test_create_concert_available_count_equals_seat_count_even_though_closed(client):
    admin_show(client)
    admin_concert(client, 2)
    assert all(g["available_count"] == g["seat_count"] for g in client.get("/concerts/3").json()["grades"])


def test_create_concert_listed_in_show_sorted_by_starts_at(client):
    admin_show(client)
    admin_concert(client, 2, new_concert_body(starts_at="2027-03-01T19:00:00+09:00"))   # id 3
    admin_concert(client, 2, new_concert_body(starts_at="2027-02-01T19:00:00+09:00"))   # id 4
    admin_concert(client, 2, new_concert_body(starts_at="2027-02-15T19:00:00+09:00"))   # id 5
    r = client.get("/shows/2")
    assert r.status_code == 200
    assert r.json()["concerts"] == [
        {"concert_id": 4, "starts_at": "2027-02-01T19:00:00+09:00"},
        {"concert_id": 5, "starts_at": "2027-02-15T19:00:00+09:00"},
        {"concert_id": 3, "starts_at": "2027-03-01T19:00:00+09:00"},
    ]


def test_create_concert_same_starts_at_ties_by_concert_id(client):
    admin_show(client)
    for _ in range(3):
        admin_concert(client, 2)
    assert [c["concert_id"] for c in client.get("/shows/2").json()["concerts"]] == [3, 4, 5]


def test_create_concert_on_seed_show_sorted_with_seeds(client):
    admin_concert(client, 1, new_concert_body(starts_at="2027-01-10T19:00:00+09:00"))  # 시드보다 앞
    admin_concert(client, 1, new_concert_body(starts_at="2027-01-20T19:00:00+09:00"))  # 시드보다 뒤
    assert [c["concert_id"] for c in client.get("/shows/1").json()["concerts"]] == [3, 1, 2, 4]


def test_create_concert_listed_even_while_sales_closed(client):
    admin_show(client)
    admin_concert(client, 2)
    assert [c["concert_id"] for c in client.get("/shows/2").json()["concerts"]] == [3]


def test_create_concert_unknown_show_404(client):
    r = admin_concert(client, 999)
    assert r.status_code == 404
    assert r.json() == {"detail": "show not found"}


def test_create_concert_404_before_422(client):
    r = client.post("/admin/shows/999/concerts", json={"garbage": 1}, headers=AH)
    assert r.status_code == 404
    assert r.json() == {"detail": "show not found"}


BAD_CONCERTS = {
    "missing starts_at": {"grades": [{"grade": "S", "price": 1}], "seats": [{"seat_id": "S1", "grade": "S"}]},
    "starts_at not string": new_concert_body(starts_at=20270201),
    "starts_at null": new_concert_body(starts_at=None),
    "starts_at garbage": new_concert_body(starts_at="not-a-date"),
    "starts_at no offset": new_concert_body(starts_at="2027-02-01T19:00:00"),
    "starts_at date only": new_concert_body(starts_at="2027-02-01"),
    "missing grades": {"starts_at": NEW_START, "seats": [{"seat_id": "S1", "grade": "S"}]},
    "missing seats": {"starts_at": NEW_START, "grades": [{"grade": "S", "price": 1}]},
    "empty grades": new_concert_body(grades=[]),
    "empty seats": new_concert_body(seats=[]),
    "grade name empty": new_concert_body(grades=[{"grade": "", "price": 1000}], seats=[{"seat_id": "S1", "grade": ""}]),
    "grade name not string": new_concert_body(grades=[{"grade": 1, "price": 1000}], seats=[{"seat_id": "S1", "grade": "1"}]),
    "duplicate grades": new_concert_body(grades=[{"grade": "S", "price": 1000}, {"grade": "S", "price": 2000}]),
    "price zero": new_concert_body(grades=[{"grade": "S", "price": 0}], seats=[{"seat_id": "S1", "grade": "S"}]),
    "price negative": new_concert_body(grades=[{"grade": "S", "price": -5}], seats=[{"seat_id": "S1", "grade": "S"}]),
    "price bool": new_concert_body(grades=[{"grade": "S", "price": True}], seats=[{"seat_id": "S1", "grade": "S"}]),
    "price string": new_concert_body(grades=[{"grade": "S", "price": "100"}], seats=[{"seat_id": "S1", "grade": "S"}]),
    "price float": new_concert_body(grades=[{"grade": "S", "price": 1.5}], seats=[{"seat_id": "S1", "grade": "S"}]),
    "price missing": new_concert_body(grades=[{"grade": "S"}], seats=[{"seat_id": "S1", "grade": "S"}]),
    "seat id empty": new_concert_body(seats=[{"seat_id": "", "grade": "S"}]),
    "seat id not string": new_concert_body(seats=[{"seat_id": 1, "grade": "S"}]),
    "duplicate seat ids": new_concert_body(seats=[{"seat_id": "S1", "grade": "S"}, {"seat_id": "S1", "grade": "A"}]),
    "seat grade unknown": new_concert_body(seats=[{"seat_id": "S1", "grade": "VIP"}]),
    "seat grade missing": new_concert_body(seats=[{"seat_id": "S1"}]),
}


@pytest.mark.parametrize("body", list(BAD_CONCERTS.values()), ids=list(BAD_CONCERTS))
def test_create_concert_422_and_nothing_created(client, body):
    admin_show(client)
    r = client.post("/admin/shows/2/concerts", json=body, headers=AH)
    assert r.status_code == 422
    assert client.get("/shows/2").json()["concerts"] == []
    assert client.get("/concerts/3").status_code == 404
    assert admin_concert(client, 2).json()["concert_id"] == 3  # 실패는 id를 소비하지 않는다


def test_create_concert_missing_body_422(client):
    admin_show(client)
    assert client.post("/admin/shows/2/concerts", headers=AH).status_code == 422


# ---------- 새 회차에서 공개 API ----------

def open_new_concert(c, **body_kwargs):
    admin_show(c, "New Show")
    r = admin_concert(c, 2, new_concert_body(**body_kwargs) if body_kwargs else None)
    assert r.status_code == 201
    assert set_sales(c, r.json()["concert_id"], "OPEN").status_code == 200
    return r.json()["concert_id"]


def test_new_concert_hold_confirm_release(client):
    cid = open_new_concert(client)
    assert hold(client, "S1", "u1", cid).json() == {"seat_id": "S1", "status": "HELD", "held_by": "u1"}
    assert confirm(client, "S1", "u1", cid).json() == {"seat_id": "S1", "status": "RESERVED", "held_by": None}
    hold(client, "S2", "u1", cid)
    assert release(client, "S2", "u1", cid).json()["status"] == "AVAILABLE"
    assert client.get("/users/u1/reservations").json()["reservations"] == [{"concert_id": cid, "seat_id": "S1"}]


def test_new_concert_payment_uses_its_grade_price(client):
    cid = open_new_concert(client)
    assert book(client, "S1", "u1", concert_id=cid)["amount"] == 90000
    assert book(client, "A1", "u2", concert_id=cid)["amount"] == 60000


def test_new_concert_hold_expiry_works(plain):
    c, now = plain
    cid = open_new_concert(c)
    hold(c, "S1", "u1", cid)
    now[0] += TTL
    assert public_seat(c, "S1", cid)["status"] == "AVAILABLE"
    assert hold(c, "S1", "u2", cid).status_code == 200


def test_new_concert_available_count_follows_holds(client):
    cid = open_new_concert(client)
    hold(client, "S1", "u1", cid)
    assert grade_obj(client, "S", cid)["available_count"] == 1
    assert grade_obj(client, "S", cid)["seat_count"] == 2


def test_new_concert_price_change_applies(client):
    cid = open_new_concert(client)
    r = put_price(client, "S", 100000, cid)
    assert r.status_code == 200
    assert r.json() == {"grade": "S", "price": 100000, "seat_count": 2, "available_count": 2}
    assert book(client, "S1", "u1", concert_id=cid)["amount"] == 100000
    assert put_price(client, "VIP", 1, cid).json() == {"detail": "grade not found"}


def test_new_concert_coupons_quote_and_pay(client):
    cid = open_new_concert(client)
    q = client.post(f"/concerts/{cid}/seats/S1/quote", json={"user_id": "u1", "coupon_code": "WELCOME10"})
    assert q.status_code == 200
    assert q.json() == {
        "concert_id": cid, "seat_id": "S1", "grade": "S", "price": 90000,
        "coupon_code": "WELCOME10", "discount": 9000, "amount": 81000,
    }
    assert book(client, "S1", "u1", coupon="WELCOME10", concert_id=cid)["amount"] == 81000
    assert client.get("/coupons/WELCOME10").json()["used_count"] == 1


def test_new_concert_orders_carry_show_id_and_title(client):
    cid = open_new_concert(client)
    created = book(client, "S1", "u1", concert_id=cid)
    o = orders(client, "u1")[0]
    assert o == {
        "reservation_id": created["reservation_id"],
        "show_id": 2,
        "title": "New Show",
        "concert_id": cid,
        "starts_at": NEW_START,
        "seat_id": "S1",
        "grade": "S",
        "amount": 90000,
        "status": "CONFIRMED",
        "payment_status": "PAID",
    }


def test_new_concert_queue_and_gate_are_per_concert():
    c, _ = make_client(admit_limit=1)
    cid = open_new_concert(c)
    assert c.post(f"/concerts/{cid}/queue", json={"user_id": "u1"}).json()["status"] == "ADMITTED"
    assert c.post(f"/concerts/{cid}/queue", json={"user_id": "u2"}).json()["status"] == "WAITING"
    assert hold(c, "S1", "u2", cid).status_code == 403
    assert hold(c, "S1", "u1", cid).status_code == 200
    assert c.get("/concerts/2/queue/u1").status_code == 404


def test_new_concert_unknown_seat_404(client):
    cid = open_new_concert(client)
    r = hold(client, "V1", "u1", cid)
    assert r.status_code == 404
    assert r.json() == {"detail": "seat not found"}


def test_existing_seed_behaviour_unchanged_after_creating_things(client):
    assert admin_show(client).status_code == 201
    assert admin_concert(client, 2).status_code == 201
    assert client.get("/concerts/1").json()["grades"] == [
        {"grade": "R", "price": 50000, "seat_count": 5, "available_count": 4},
    ]
    assert book(client, "R1", "u1")["amount"] == 70000


# ---------- 판매 상태 ----------

def test_new_concert_starts_closed_hold_403(client):
    admin_show(client)
    admin_concert(client, 2)
    r = hold(client, "S1", "u1", 3)
    assert r.status_code == 403
    assert r.json() == {"detail": "sales closed"}
    assert public_seat(client, "S1", 3)["status"] == "AVAILABLE"


def test_set_sales_open_200(client):
    admin_show(client)
    admin_concert(client, 2)
    r = set_sales(client, 3, "OPEN")
    assert r.status_code == 200
    assert r.json() == {"concert_id": 3, "sales_status": "OPEN"}
    assert hold(client, "S1", "u1", 3).status_code == 200


def test_set_sales_same_value_200(client):
    assert set_sales(client, 2, "OPEN").json() == {"concert_id": 2, "sales_status": "OPEN"}
    admin_show(client)
    admin_concert(client, 2)
    assert set_sales(client, 3, "CLOSED").json() == {"concert_id": 3, "sales_status": "CLOSED"}


def test_set_sales_unknown_concert_404(client):
    r = set_sales(client, 999, "OPEN")
    assert r.status_code == 404
    assert r.json() == {"detail": "concert not found"}


@pytest.mark.parametrize("bad", ["open", "PAUSED", "", 1, True, None, ["OPEN"]])
def test_set_sales_invalid_status_422(client, bad):
    r = client.put("/admin/concerts/2/sales", json={"status": bad}, headers=AH)
    assert r.status_code == 422
    assert hold(client, "R1", "u1").status_code == 200  # 상태 그대로 OPEN


def test_set_sales_missing_body_422(client):
    assert client.put("/admin/concerts/2/sales", headers=AH).status_code == 422
    assert client.put("/admin/concerts/2/sales", json={}, headers=AH).status_code == 422


def test_seed_concerts_start_open(client):
    assert admin_seats(client, 1).json()["sales_status"] == "OPEN"
    assert admin_seats(client, 2).json()["sales_status"] == "OPEN"


def test_close_seed_concert_blocks_new_holds(client):
    set_sales(client, 2, "CLOSED")
    r = hold(client, "R1", "u1")
    assert r.status_code == 403
    assert r.json() == {"detail": "sales closed"}
    assert hold(client, "A1", "u1", 1).status_code == 200  # 다른 회차는 영향 없음


def test_reopen_sales_allows_holds_again(client):
    assert set_sales(client, 2, "CLOSED").status_code == 200
    assert hold(client, "R1", "u1").status_code == 403
    assert set_sales(client, 2, "OPEN").status_code == 200
    assert hold(client, "R1", "u1").status_code == 200


def test_closing_sales_keeps_existing_holds_payable(client):
    hold(client, "V1", "u1")
    hold(client, "V2", "u2")
    hold(client, "R1", "u3")
    set_sales(client, 2, "CLOSED")
    assert pay(client, "V1", "u1").status_code == 201
    assert confirm(client, "V2", "u2").status_code == 200
    assert release(client, "R1", "u3").status_code == 200
    assert hold(client, "R1", "u3").status_code == 403  # 풀린 좌석도 새 선점은 막힌다


def test_closing_sales_keeps_cancel_and_lookups_working(client):
    created = book(client, "V1", "u1")
    assert set_sales(client, 2, "CLOSED").status_code == 200
    assert hold(client, "V2", "u2").status_code == 403
    assert cancel(client, created["reservation_id"], "u1").status_code == 200
    assert client.get(f"/reservations/{created['reservation_id']}").json()["status"] == "CANCELLED"
    assert client.get("/concerts/2/seats").status_code == 200
    assert client.get("/concerts/2/seat-prices").status_code == 200
    assert client.get("/concerts/2").status_code == 200
    assert client.post("/concerts/2/queue", json={"user_id": "u1"}).status_code == 200
    assert client.get("/shows/1").status_code == 200
    assert client.get("/users/u1/orders").status_code == 200


def test_closing_sales_keeps_declined_payment_releasing_hold(client):
    hold(client, "V1", "u1")
    assert set_sales(client, 2, "CLOSED").status_code == 200
    assert pay(client, "V1", "u1", token="tok_declined").status_code == 402
    assert public_seat(client, "V1")["status"] == "AVAILABLE"


def test_hold_check_order_404_before_sales_closed(client):
    assert set_sales(client, 2, "CLOSED").status_code == 200
    assert hold(client, "ZZ", "u1").json() == {"detail": "seat not found"}
    assert hold(client, "R1", "u1", 999).json() == {"detail": "concert not found"}


def test_hold_check_order_sales_closed_before_gate():
    c, _ = make_client(admit_limit=1)
    set_sales(c, 2, "CLOSED")
    r = hold(c, "R1", "ghost")  # 대기열에 없음 + 판매 종료
    assert r.status_code == 403
    assert r.json() == {"detail": "sales closed"}


def test_hold_check_order_gate_before_seat_not_open():
    c, _ = make_client(admit_limit=1)
    assert set_open(c, 2, "R1", False).status_code == 200
    r = hold(c, "R1", "ghost")  # 대기열에 없음 + 닫힌 좌석
    assert r.status_code == 403
    assert r.json() == {"detail": "user not admitted"}


def test_hold_check_order_sales_closed_before_seat_not_open(client):
    set_open(client, 2, "R1", False)
    set_sales(client, 2, "CLOSED")
    assert hold(client, "R1", "u1").json() == {"detail": "sales closed"}


def test_hold_check_order_seat_not_open_before_seat_not_available(client):
    set_open(client, 2, "R1", False)
    r = hold(client, "R1", "u1")
    assert r.status_code == 409
    assert r.json() == {"detail": "seat not open"}


def test_hold_seat_not_available_message_unchanged_for_open_seats(client):
    hold(client, "R1", "u1")
    r = hold(client, "R1", "u2")
    assert r.status_code == 409
    assert r.json() == {"detail": "seat not available"}


def test_closed_sales_unadmitted_user_gate_message_when_open():
    c, _ = make_client(admit_limit=1)
    r = hold(c, "R1", "ghost")
    assert r.status_code == 403
    assert r.json() == {"detail": "user not admitted"}


# ---------- 좌석 오픈 ----------

def test_close_seat_200_returns_admin_seat(client):
    r = set_open(client, 2, "V1", False)
    assert r.status_code == 200
    assert r.json() == admin_seat("V1", "VIP", 150000, open_=False)


def test_close_seat_blocks_hold_with_seat_not_open(client):
    set_open(client, 2, "V1", False)
    r = hold(client, "V1", "u1")
    assert r.status_code == 409
    assert r.json() == {"detail": "seat not open"}
    assert public_seat(client, "V1") == {"seat_id": "V1", "status": "AVAILABLE", "held_by": None}


def test_closed_seat_still_listed_publicly_with_same_shape(client):
    before = client.get("/concerts/2/seats").json()
    assert set_open(client, 2, "V1", False).status_code == 200
    assert client.get("/concerts/2/seats").json() == before
    assert all(set(s) == {"seat_id", "status", "held_by"} for s in before["seats"])
    assert any(s["seat_id"] == "V1" for s in client.get("/concerts/2/seat-prices").json()["seats"])


def test_closed_seat_excluded_from_available_count_but_not_seat_count(client):
    set_open(client, 2, "V1", False)
    assert grade_obj(client, "VIP") == {"grade": "VIP", "price": 150000, "seat_count": 2, "available_count": 1}
    assert grade_obj(client, "R")["available_count"] == 3


def test_reopen_seat_restores_hold_and_count(client):
    set_open(client, 2, "V1", False)
    r = set_open(client, 2, "V1", True)
    assert r.status_code == 200
    assert r.json() == admin_seat("V1", "VIP", 150000)
    assert grade_obj(client, "VIP")["available_count"] == 2
    assert hold(client, "V1", "u1").status_code == 200


def test_close_seat_twice_200(client):
    assert set_open(client, 2, "V1", False).status_code == 200
    r = set_open(client, 2, "V1", False)
    assert r.status_code == 200
    assert r.json()["open"] is False


def test_open_already_open_seat_200(client):
    r = set_open(client, 2, "V1", True)
    assert r.status_code == 200
    assert r.json()["open"] is True


def test_close_held_seat_409(client):
    hold(client, "V1", "u1")
    r = set_open(client, 2, "V1", False)
    assert r.status_code == 409
    assert r.json() == {"detail": "seat not available"}
    assert public_seat(client, "V1") == {"seat_id": "V1", "status": "HELD", "held_by": "u1"}
    assert pay(client, "V1", "u1").status_code == 201


def test_close_reserved_seat_409(client):
    book(client, "V1", "u1")
    r = set_open(client, 2, "V1", False)
    assert r.status_code == 409
    assert r.json() == {"detail": "seat not available"}


def test_close_seed_reserved_seat_409(client):
    r = set_open(client, 1, "A5", False)
    assert r.status_code == 409
    assert r.json() == {"detail": "seat not available"}


def test_close_seat_with_expired_hold_200(plain):
    c, now = plain
    hold(c, "V1", "u1")
    now[0] += TTL
    r = set_open(c, 2, "V1", False)
    assert r.status_code == 200
    assert r.json() == admin_seat("V1", "VIP", 150000, open_=False)


def test_open_can_always_reopen_even_for_held_seat(client):
    hold(client, "V1", "u1")
    r = set_open(client, 2, "V1", True)
    assert r.status_code == 200
    assert r.json() == admin_seat("V1", "VIP", 150000, status="HELD", held_by="u1")


def test_close_seat_in_other_concert_independent(client):
    set_open(client, 1, "A1", False)
    assert hold(client, "R1", "u1").status_code == 200
    assert hold(client, "A2", "u1", 1).status_code == 200
    assert hold(client, "A1", "u2", 1).json() == {"detail": "seat not open"}


def test_cancelled_seat_can_be_closed(client):
    created = book(client, "V1", "u1")
    cancel(client, created["reservation_id"], "u1")
    assert set_open(client, 2, "V1", False).status_code == 200


def test_closed_seat_can_still_be_quoted(client):
    assert set_open(client, 2, "V1", False).status_code == 200
    r = client.post("/concerts/2/seats/V1/quote", json={"user_id": "u1"})
    assert r.status_code == 200
    assert r.json()["amount"] == 150000


def test_set_open_unknown_concert_404(client):
    r = set_open(client, 999, "V1", False)
    assert r.status_code == 404
    assert r.json() == {"detail": "concert not found"}


def test_set_open_unknown_seat_404(client):
    r = set_open(client, 2, "ZZ", False)
    assert r.status_code == 404
    assert r.json() == {"detail": "seat not found"}


def test_set_open_404_concert_before_seat(client):
    assert set_open(client, 999, "ZZ", False).json() == {"detail": "concert not found"}


def test_set_open_404_before_422(client):
    r = client.put("/admin/concerts/2/seats/ZZ/open", json={"open": "x"}, headers=AH)
    assert r.status_code == 404
    assert r.json() == {"detail": "seat not found"}


@pytest.mark.parametrize("bad", [1, 0, "true", "false", "yes", None, [True], {"x": 1}])
def test_set_open_non_boolean_422(client, bad):
    r = client.put("/admin/concerts/2/seats/V1/open", json={"open": bad}, headers=AH)
    assert r.status_code == 422
    assert hold(client, "V1", "u1").status_code == 200  # 좌석 상태 그대로(열림)


def test_set_open_missing_field_or_body_422(client):
    assert client.put("/admin/concerts/2/seats/V1/open", json={}, headers=AH).status_code == 422
    assert client.put("/admin/concerts/2/seats/V1/open", headers=AH).status_code == 422


def test_set_open_422_before_409(client):
    hold(client, "V1", "u1")
    r = client.put("/admin/concerts/2/seats/V1/open", json={"open": "no"}, headers=AH)
    assert r.status_code == 422


def test_set_open_works_on_new_concert_while_closed(client):
    admin_show(client)
    admin_concert(client, 2)
    r = set_open(client, 3, "S1", False)
    assert r.status_code == 200
    assert r.json() == admin_seat("S1", "S", 90000, open_=False)


# ---------- 관리자 좌석 목록 ----------

def test_admin_seats_seed_concert_2(client):
    r = admin_seats(client, 2)
    assert r.status_code == 200
    assert r.json() == {
        "concert_id": 2,
        "sales_status": "OPEN",
        "seats": [
            admin_seat("V1", "VIP", 150000),
            admin_seat("V2", "VIP", 150000),
            admin_seat("R1", "R", 70000),
            admin_seat("R2", "R", 70000),
            admin_seat("R3", "R", 70000),
        ],
    }


def test_admin_seats_concert_1_includes_reserved_a5(client):
    seats = admin_seats(client, 1).json()["seats"]
    assert [s["seat_id"] for s in seats] == ["A1", "A2", "A3", "A4", "A5"]
    assert seats[4] == admin_seat("A5", "R", 50000, status="RESERVED")


def test_admin_seats_order_matches_public_list(client):
    admin = [s["seat_id"] for s in admin_seats(client, 2).json()["seats"]]
    public = [s["seat_id"] for s in client.get("/concerts/2/seats").json()["seats"]]
    assert admin == public


def test_admin_seats_reflect_hold_reserved_closed_and_price(client):
    hold(client, "V1", "u1")
    book(client, "V2", "u2")
    set_open(client, 2, "R1", False)
    put_price(client, "R", 80000)
    seats = {s["seat_id"]: s for s in admin_seats(client, 2).json()["seats"]}
    assert seats["V1"] == admin_seat("V1", "VIP", 150000, status="HELD", held_by="u1")
    assert seats["V2"] == admin_seat("V2", "VIP", 150000, status="RESERVED")
    assert seats["R1"] == admin_seat("R1", "R", 80000, open_=False)
    assert seats["R2"] == admin_seat("R2", "R", 80000)


def test_admin_seats_reflect_expiry(plain):
    c, now = plain
    hold(c, "V1", "u1")
    now[0] += TTL
    seat = admin_seats(c, 2).json()["seats"][0]
    assert seat == admin_seat("V1", "VIP", 150000)


def test_admin_seats_new_concert_closed_all_open(client):
    admin_show(client)
    admin_concert(client, 2)
    r = admin_seats(client, 3)
    assert r.json() == {
        "concert_id": 3,
        "sales_status": "CLOSED",
        "seats": [admin_seat("S1", "S", 90000), admin_seat("S2", "S", 90000), admin_seat("A1", "A", 60000)],
    }


def test_admin_seats_sales_status_follows_changes(client):
    set_sales(client, 2, "CLOSED")
    assert admin_seats(client, 2).json()["sales_status"] == "CLOSED"


def test_admin_seats_unknown_concert_404(client):
    r = admin_seats(client, 999)
    assert r.status_code == 404
    assert r.json() == {"detail": "concert not found"}


# ---------- 회차 통계 ----------

def zero_stats(concert_id, sales_status="OPEN", seat_count=5, open_count=5, available=5, reserved=0, grades=None):
    return {
        "concert_id": concert_id,
        "sales_status": sales_status,
        "seat_count": seat_count,
        "open_count": open_count,
        "available_count": available,
        "held_count": 0,
        "reserved_count": reserved,
        "paid_count": 0,
        "cancelled_count": 0,
        "gross_sales": 0,
        "refunded_amount": 0,
        "net_sales": 0,
        "discount_total": 0,
        "by_grade": grades,
    }


def test_stats_seed_concert_2_all_zero(client):
    r = client.get("/admin/concerts/2/stats", headers=AH)
    assert r.status_code == 200
    assert r.json() == zero_stats(2, grades=[by_grade("VIP", 2, 0, 0, 0), by_grade("R", 3, 0, 0, 0)])


def test_stats_seed_concert_1_counts_a5_as_reserved_without_sales(client):
    assert cstats(client, 1) == zero_stats(
        1, available=4, reserved=1, grades=[by_grade("R", 5, 1, 0, 0)],
    )


def test_stats_contract_example(client):
    book(client, "V1", "u1", coupon="VIP30")   # 150000 - 45000
    hold(client, "R1", "u2")
    assert cstats(client, 2) == {
        "concert_id": 2,
        "sales_status": "OPEN",
        "seat_count": 5,
        "open_count": 5,
        "available_count": 3,
        "held_count": 1,
        "reserved_count": 1,
        "paid_count": 1,
        "cancelled_count": 0,
        "gross_sales": 105000,
        "refunded_amount": 0,
        "net_sales": 105000,
        "discount_total": 45000,
        "by_grade": [by_grade("VIP", 2, 1, 1, 105000), by_grade("R", 3, 0, 0, 0)],
    }


def test_stats_keys_are_exact(client):
    s = cstats(client, 2)
    assert set(s) == set(zero_stats(2))
    assert all(set(g) == {"grade", "seat_count", "reserved_count", "paid_count", "net_sales"} for g in s["by_grade"])


def test_stats_all_amounts_are_integers(client):
    book(client, "R1", "u1", coupon="WELCOME10")
    s = cstats(client, 2)
    for key in ("gross_sales", "refunded_amount", "net_sales", "discount_total"):
        assert type(s[key]) is int


def test_stats_cancel_moves_payment_to_cancelled_and_refunds(client):
    created = book(client, "V1", "u1", coupon="VIP30")
    cancel(client, created["reservation_id"], "u1")
    s = cstats(client, 2)
    assert s["paid_count"] == 0
    assert s["cancelled_count"] == 1
    assert s["gross_sales"] == 105000
    assert s["refunded_amount"] == 105000
    assert s["net_sales"] == 0
    assert s["discount_total"] == 0          # 지금 CONFIRMED인 결제의 할인만
    assert s["reserved_count"] == 0
    assert s["available_count"] == 5
    assert s["by_grade"] == [by_grade("VIP", 2, 0, 0, 0), by_grade("R", 3, 0, 0, 0)]


def test_stats_discount_total_sums_confirmed_discounts_only(client):
    a = book(client, "R1", "u1", coupon="WELCOME10")   # 70000 - 7000
    book(client, "R2", "u2")                           # 70000
    book(client, "V1", "u3", coupon="FLAT20000")       # 150000 - 20000
    s = cstats(client, 2)
    assert s["discount_total"] == 27000
    assert s["gross_sales"] == 63000 + 70000 + 130000
    assert s["paid_count"] == 3
    cancel(client, a["reservation_id"], "u1")
    s = cstats(client, 2)
    assert s["discount_total"] == 20000
    assert s["refunded_amount"] == 63000
    assert s["net_sales"] == 200000
    assert s["cancelled_count"] == 1
    assert s["paid_count"] == 2


def test_stats_confirm_without_payment_has_no_sales_but_is_reserved(client):
    hold(client, "V1", "u1")
    confirm(client, "V1", "u1")
    s = cstats(client, 2)
    assert s["reserved_count"] == 1
    assert s["paid_count"] == 0
    assert s["gross_sales"] == 0
    assert s["net_sales"] == 0
    assert s["by_grade"][0] == by_grade("VIP", 2, 1, 0, 0)


def test_stats_declined_payment_has_no_sales(client):
    hold(client, "V1", "u1")
    pay(client, "V1", "u1", token="tok_declined")
    s = cstats(client, 2)
    assert s["gross_sales"] == 0
    assert s["paid_count"] == 0
    assert s["held_count"] == 0
    assert s["available_count"] == 5


def test_stats_sales_use_payment_time_price_after_price_change(client):
    book(client, "R1", "u1")                     # 70000
    put_price(client, "R", 90000)
    book(client, "R2", "u2")                     # 90000
    s = cstats(client, 2)
    assert s["gross_sales"] == 160000
    assert s["net_sales"] == 160000
    assert s["by_grade"][1] == by_grade("R", 3, 2, 2, 160000)
    put_price(client, "R", 1000)
    assert cstats(client, 2)["net_sales"] == 160000


def test_stats_refund_uses_payment_time_amount_after_price_change(client):
    created = book(client, "R1", "u1")
    put_price(client, "R", 90000)
    cancel(client, created["reservation_id"], "u1")
    s = cstats(client, 2)
    assert s["refunded_amount"] == 70000
    assert s["net_sales"] == 0


def test_stats_held_and_expiry(plain):
    c, now = plain
    hold(c, "R1", "u1")
    hold(c, "R2", "u2")
    s = cstats(c, 2)
    assert (s["held_count"], s["available_count"]) == (2, 3)
    now[0] += TTL
    s = cstats(c, 2)
    assert (s["held_count"], s["available_count"]) == (0, 5)


def test_stats_closed_seats_excluded_from_available_not_seat_count(client):
    set_open(client, 2, "R3", False)
    set_open(client, 2, "V2", False)
    s = cstats(client, 2)
    assert s["seat_count"] == 5
    assert s["open_count"] == 3
    assert s["available_count"] == 3
    assert s["held_count"] + s["reserved_count"] + s["available_count"] + (s["seat_count"] - s["open_count"]) == 5


def test_stats_sales_status_follows_changes(client):
    set_sales(client, 2, "CLOSED")
    assert cstats(client, 2)["sales_status"] == "CLOSED"
    set_sales(client, 2, "OPEN")
    assert cstats(client, 2)["sales_status"] == "OPEN"


def test_stats_new_concert_initial(client):
    admin_show(client)
    admin_concert(client, 2)
    assert cstats(client, 3) == zero_stats(
        3, sales_status="CLOSED", seat_count=3, open_count=3, available=3,
        grades=[by_grade("S", 2, 0, 0, 0), by_grade("A", 1, 0, 0, 0)],
    )


def test_stats_by_grade_follows_grade_order_and_split(client):
    book(client, "V1", "u1")
    book(client, "R1", "u2")
    book(client, "R2", "u3", coupon="WELCOME10")
    s = cstats(client, 2)
    assert s["by_grade"] == [by_grade("VIP", 2, 1, 1, 150000), by_grade("R", 3, 2, 2, 70000 + 63000)]
    assert sum(g["net_sales"] for g in s["by_grade"]) == s["net_sales"]


def test_stats_are_per_concert(client):
    book(client, "V1", "u1")
    book(client, "A1", "u2", concert_id=1)
    assert cstats(client, 2)["gross_sales"] == 150000
    assert cstats(client, 1)["gross_sales"] == 50000


def test_stats_has_no_side_effects(client):
    hold(client, "R1", "u1")
    before = (client.get("/concerts/2/seats").json(), cstats(client, 2))
    for _ in range(3):
        cstats(client, 2)
    assert (client.get("/concerts/2/seats").json(), cstats(client, 2)) == before


def test_stats_unknown_concert_404(client):
    r = client.get("/admin/concerts/999/stats", headers=AH)
    assert r.status_code == 404
    assert r.json() == {"detail": "concert not found"}


# ---------- 공연 통계 ----------

def test_show_stats_seed(client):
    assert sstats(client, 1) == {
        "show_id": 1,
        "title": "Winter Concert",
        "paid_count": 0,
        "cancelled_count": 0,
        "net_sales": 0,
        "concerts": [
            {"concert_id": 1, "starts_at": START1, "paid_count": 0, "net_sales": 0},
            {"concert_id": 2, "starts_at": START2, "paid_count": 0, "net_sales": 0},
        ],
    }


def test_show_stats_contract_example_totals(client):
    book(client, "A1", "u1", concert_id=1)                    # 50000
    book(client, "A2", "u2", coupon="WELCOME10", concert_id=1)  # 45000
    book(client, "R1", "u3")                                  # 70000
    gone = book(client, "V1", "u4")                           # 150000, 취소
    cancel(client, gone["reservation_id"], "u4")
    s = sstats(client, 1)
    assert s["paid_count"] == 3
    assert s["cancelled_count"] == 1
    assert s["net_sales"] == 165000
    assert s["concerts"] == [
        {"concert_id": 1, "starts_at": START1, "paid_count": 2, "net_sales": 95000},
        {"concert_id": 2, "starts_at": START2, "paid_count": 1, "net_sales": 70000},
    ]
    assert set(s) == {"show_id", "title", "paid_count", "cancelled_count", "net_sales", "concerts"}
    assert all(set(c) == {"concert_id", "starts_at", "paid_count", "net_sales"} for c in s["concerts"])


def test_show_stats_totals_equal_sum_of_concerts(client):
    book(client, "A1", "u1", concert_id=1)
    book(client, "V1", "u2")
    book(client, "R1", "u3", coupon="WELCOME10")
    s = sstats(client, 1)
    assert s["paid_count"] == sum(c["paid_count"] for c in s["concerts"])
    assert s["net_sales"] == sum(c["net_sales"] for c in s["concerts"])


def test_show_stats_excludes_confirm_and_a5(client):
    hold(client, "A1", "u1", 1)
    confirm(client, "A1", "u1", 1)
    s = sstats(client, 1)
    assert s["net_sales"] == 0
    assert s["paid_count"] == 0


def test_show_stats_new_show_empty(client):
    admin_show(client, "Fresh")
    assert sstats(client, 2) == {
        "show_id": 2, "title": "Fresh", "paid_count": 0, "cancelled_count": 0, "net_sales": 0, "concerts": [],
    }


def test_show_stats_new_show_concerts_sorted_and_summed(client):
    admin_show(client, "Tour")
    admin_concert(client, 2, new_concert_body(starts_at="2027-03-01T19:00:00+09:00"))   # id 3
    admin_concert(client, 2, new_concert_body(starts_at="2027-02-01T19:00:00+09:00"))   # id 4
    set_sales(client, 3, "OPEN")
    set_sales(client, 4, "OPEN")
    book(client, "S1", "u1", concert_id=3)                    # 90000
    gone = book(client, "A1", "u2", concert_id=4)             # 60000 취소
    book(client, "S1", "u3", concert_id=4)                    # 90000
    cancel(client, gone["reservation_id"], "u2")
    s = sstats(client, 2)
    assert s["title"] == "Tour"
    assert s["concerts"] == [
        {"concert_id": 4, "starts_at": "2027-02-01T19:00:00+09:00", "paid_count": 1, "net_sales": 90000},
        {"concert_id": 3, "starts_at": "2027-03-01T19:00:00+09:00", "paid_count": 1, "net_sales": 90000},
    ]
    assert s["paid_count"] == 2
    assert s["cancelled_count"] == 1
    assert s["net_sales"] == 180000


def test_show_stats_includes_new_concert_on_seed_show(client):
    admin_concert(client, 1, new_concert_body(starts_at="2027-01-10T19:00:00+09:00"))
    s = sstats(client, 1)
    assert [c["concert_id"] for c in s["concerts"]] == [3, 1, 2]


def test_show_stats_unknown_show_404(client):
    r = client.get("/admin/shows/999/stats", headers=AH)
    assert r.status_code == 404
    assert r.json() == {"detail": "show not found"}


# ---------- 동시성 ----------

def test_concurrent_close_seat_and_holds_are_consistent():
    for _ in range(5):
        c, _ = make_client()
        n = 21
        barrier = threading.Barrier(n)

        def attempt(i):
            barrier.wait()
            if i == 0:
                return "close", set_open(c, 2, "R1", False)
            return "hold", hold(c, "R1", f"user{i}")

        with ThreadPoolExecutor(max_workers=n) as ex:
            results = list(ex.map(attempt, range(n)))

        close = next(r for k, r in results if k == "close")
        holds = [r for k, r in results if k == "hold"]
        won = [r for r in holds if r.status_code == 200]
        seat = next(s for s in admin_seats(c, 2).json()["seats"] if s["seat_id"] == "R1")
        if close.status_code == 200:
            assert won == []
            assert all(r.status_code == 409 and r.json() == {"detail": "seat not open"} for r in holds)
            assert seat["open"] is False
            assert seat["status"] == "AVAILABLE"
        else:
            assert close.status_code == 409
            assert close.json() == {"detail": "seat not available"}
            assert len(won) == 1
            assert all(r.status_code == 409 for r in holds if r not in won)
            assert seat["open"] is True
            assert seat["status"] == "HELD"
            assert seat["held_by"] == won[0].json()["held_by"]


def test_concurrent_concert_creation_unique_consecutive_ids():
    c, _ = make_client()
    n = 20
    barrier = threading.Barrier(n)

    def attempt(i):
        barrier.wait()
        return admin_concert(c, 1, new_concert_body())

    with ThreadPoolExecutor(max_workers=n) as ex:
        results = list(ex.map(attempt, range(n)))

    assert [r.status_code for r in results] == [201] * n
    ids = sorted(r.json()["concert_id"] for r in results)
    assert ids == list(range(3, 3 + n))
    listed = [x["concert_id"] for x in c.get("/shows/1").json()["concerts"]]
    assert sorted(listed) == [1, 2] + ids
    for cid in ids:
        assert c.get(f"/concerts/{cid}").status_code == 200


def test_concurrent_show_creation_unique_consecutive_ids():
    c, _ = make_client()
    n = 20
    barrier = threading.Barrier(n)

    def attempt(i):
        barrier.wait()
        return admin_show(c, f"Show {i}")

    with ThreadPoolExecutor(max_workers=n) as ex:
        results = list(ex.map(attempt, range(n)))

    assert [r.status_code for r in results] == [201] * n
    assert sorted(r.json()["show_id"] for r in results) == list(range(2, 2 + n))


def test_concurrent_payments_cancels_and_stats_stay_consistent():
    for _ in range(3):
        c, _ = make_client()
        admin_show(c, "Big")
        seats = [{"seat_id": f"S{i}", "grade": "G"} for i in range(1, 15)]
        body = new_concert_body(grades=[{"grade": "G", "price": 10000}], seats=seats)
        cid = admin_concert(c, 2, body).json()["concert_id"]
        set_sales(c, cid, "OPEN")
        set_open(c, cid, "S13", False)
        set_open(c, cid, "S14", False)

        users = [f"u{i}" for i in range(10)]
        for i, u in enumerate(users):
            assert hold(c, f"S{i + 1}", u, cid).status_code == 200
        reservations = {}
        for i in range(5):  # u0..u4는 먼저 결제해 둔다 → 이후 동시에 취소
            r = pay(c, f"S{i + 1}", users[i], concert_id=cid)
            assert r.status_code == 201
            reservations[users[i]] = r.json()["reservation_id"]

        n = 12
        barrier = threading.Barrier(n)
        violations = []

        def attempt(i):
            barrier.wait()
            if i < 5:
                return cancel(c, reservations[users[i]], users[i]).status_code
            if i < 10:
                return pay(c, f"S{i + 1}", users[i], concert_id=cid).status_code
            for _ in range(15):
                s = cstats(c, cid)
                total = s["available_count"] + s["held_count"] + s["reserved_count"] + (s["seat_count"] - s["open_count"])
                if total != s["seat_count"]:
                    violations.append(s)
                if s["net_sales"] != s["gross_sales"] - s["refunded_amount"]:
                    violations.append(s)
            return 0

        with ThreadPoolExecutor(max_workers=n) as ex:
            codes = list(ex.map(attempt, range(n)))

        assert codes[:10] == [200] * 5 + [201] * 5
        assert violations == []
        s = cstats(c, cid)
        confirmed = sum(o["amount"] for u in users for o in orders(c, u) if o["status"] == "CONFIRMED")
        assert s["net_sales"] == confirmed == 50000
        assert s["paid_count"] + s["cancelled_count"] == 10
        assert s["paid_count"] == 5
        assert s["cancelled_count"] == 5
        assert s["reserved_count"] == 5
        assert s["held_count"] == 0
        assert s["available_count"] + s["held_count"] + s["reserved_count"] + (s["seat_count"] - s["open_count"]) == s["seat_count"]
        assert s["open_count"] == 12

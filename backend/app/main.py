import threading
import time
from typing import Callable, Literal

from fastapi import FastAPI, HTTPException, Query
from pydantic import BaseModel, Field, StrictInt, StrictStr


class HoldRequest(BaseModel):
    user_id: StrictStr = Field(min_length=1)


class PaymentRequest(BaseModel):
    user_id: StrictStr = Field(min_length=1)
    card_token: StrictStr = Field(min_length=1)
    coupon_code: StrictStr | None = Field(default=None, min_length=1)
    expected_amount: StrictInt | None = Field(default=None, ge=0)


class QuoteRequest(BaseModel):
    user_id: StrictStr = Field(min_length=1)
    coupon_code: StrictStr | None = Field(default=None, min_length=1)


# code -> (type, value, min_amount, grade, usage_limit)
SEED_COUPONS = {
    "WELCOME10": ("PERCENT", 10, 0, None, None),
    "FLAT20000": ("FIXED", 20000, 100000, None, None),
    "VIP30": ("PERCENT", 30, 0, "VIP", None),
    "LIMITED3": ("FIXED", 5000, 0, None, 3),
}


class PriceRequest(BaseModel):
    price: StrictInt = Field(ge=1)


SHOW_ID = 1
SHOW_TITLE = "Winter Concert"
# concert_id -> (starts_at, [(grade, price)], [(seat_id, grade, status)])
SEED_CONCERTS = {
    1: (
        "2027-01-15T19:00:00+09:00",
        [("R", 50000)],
        [
            ("A1", "R", "AVAILABLE"),
            ("A2", "R", "AVAILABLE"),
            ("A3", "R", "AVAILABLE"),
            ("A4", "R", "AVAILABLE"),
            ("A5", "R", "RESERVED"),
        ],
    ),
    2: (
        "2027-01-16T15:00:00+09:00",
        [("VIP", 150000), ("R", 70000)],
        [
            ("V1", "VIP", "AVAILABLE"),
            ("V2", "VIP", "AVAILABLE"),
            ("R1", "R", "AVAILABLE"),
            ("R2", "R", "AVAILABLE"),
            ("R3", "R", "AVAILABLE"),
        ],
    ),
}
DECLINED_TOKEN = "tok_declined"


class SeatStore:
    """시드된 메모리 저장소. 선점의 확인 후 변경은 하나의 락 안에서 수행한다."""

    def __init__(
        self,
        clock: Callable[[], float],
        hold_ttl_seconds: float,
        admit_limit: int | None = None,
    ) -> None:
        self._lock = threading.Lock()
        self._admit_limit = admit_limit
        # 공연별 FIFO 대기열. 앞의 admit_limit명이 ADMITTED(None이면 전원).
        self._queues: dict[int, list[str]] = {}
        # user_id -> confirm 성공 순서의 예약 목록
        # 항목: {"concert_id", "seat_id"} + 결제 예약이면 내부 키 "_rid"
        self._reservations: dict[str, list[dict]] = {}
        # reservation_id -> 예약 객체(결제로 만든 예약만)
        self._by_id: dict[str, dict] = {}
        self._next_rid = 1
        self._clock = clock
        self._ttl = hold_ttl_seconds
        # (concert_id, seat_id) -> 만료 시각. 좌석 객체에는 필드를 추가하지 않는다.
        self._expires_at: dict[tuple[int, str], float] = {}
        self._concerts: dict[int, dict[str, dict]] = {}
        self._starts_at: dict[int, str] = {}
        # concert_id -> {grade: price}(등급 순서 유지)
        self._prices: dict[int, dict[str, int]] = {}
        # (concert_id, seat_id) -> grade
        self._grade: dict[tuple[int, str], str] = {}
        # user_id -> 결제 승인 순서의 주문 기록(오래된 것 먼저)
        self._orders: dict[str, list[dict]] = {}
        # reservation_id -> 결제 내역(결제 시점 값, 불변)
        self._payments: dict[str, dict] = {}
        for cid, (starts_at, grades, seats) in SEED_CONCERTS.items():
            self._starts_at[cid] = starts_at
            self._prices[cid] = dict(grades)
            self._concerts[cid] = {
                sid: {"seat_id": sid, "status": status, "held_by": None}
                for sid, _, status in seats
            }
            for sid, grade, _ in seats:
                self._grade[(cid, sid)] = grade

    def _expire(self, concert_id: int, seat: dict) -> None:
        """락을 쥔 상태에서 호출. 만료된 선점을 AVAILABLE로 되돌린다(지연 처리)."""
        key = (concert_id, seat["seat_id"])
        if seat["status"] == "HELD":
            if self._clock() >= self._expires_at.get(key, float("inf")):
                seat["status"] = "AVAILABLE"
                seat["held_by"] = None
                self._expires_at.pop(key, None)

    def _find(self, concert_id: int, seat_id: str) -> dict:
        seats = self._concerts.get(concert_id)
        if seats is None:
            raise HTTPException(404, "concert not found")
        seat = seats.get(seat_id)
        if seat is None:
            raise HTTPException(404, "seat not found")
        self._expire(concert_id, seat)
        return seat

    def list_seats(self, concert_id: int) -> list[dict] | None:
        with self._lock:
            seats = self._concerts.get(concert_id)
            if seats is None:
                return None
            for seat in seats.values():
                self._expire(concert_id, seat)
            return [dict(s) for s in seats.values()]

    def _entry(self, concert_id: int, user_id: str) -> dict:
        """락을 쥔 상태에서 호출. 대기열에 있는 사용자의 항목 객체."""
        queue = self._queues.get(concert_id, [])
        idx = queue.index(user_id)
        limit = self._admit_limit
        if limit is None or idx < limit:
            status, position = "ADMITTED", None
        else:
            status, position = "WAITING", idx - limit + 1
        return {
            "concert_id": concert_id,
            "user_id": user_id,
            "status": status,
            "position": position,
        }

    def _entry_status(self, concert_id: int, user_id: str) -> str | None:
        if user_id not in self._queues.get(concert_id, []):
            return None
        return self._entry(concert_id, user_id)["status"]

    def _check_concert(self, concert_id: int) -> None:
        if concert_id not in self._concerts:
            raise HTTPException(404, "concert not found")

    def join_queue(self, concert_id: int, user_id: str) -> dict:
        with self._lock:
            self._check_concert(concert_id)
            queue = self._queues.setdefault(concert_id, [])
            if user_id not in queue:
                queue.append(user_id)
            return self._entry(concert_id, user_id)

    def get_queue_entry(self, concert_id: int, user_id: str) -> dict:
        with self._lock:
            self._check_concert(concert_id)
            if user_id not in self._queues.get(concert_id, []):
                raise HTTPException(404, "not in queue")
            return self._entry(concert_id, user_id)

    def leave_queue(self, concert_id: int, user_id: str) -> None:
        with self._lock:
            self._check_concert(concert_id)
            queue = self._queues.get(concert_id, [])
            if user_id not in queue:
                raise HTTPException(404, "not in queue")
            queue.remove(user_id)  # 뒤 사람이 앞당겨져 승격이 암묵적으로 일어난다

    def reservations(self, user_id: str) -> list[dict]:
        with self._lock:
            return [
                {"concert_id": r["concert_id"], "seat_id": r["seat_id"]}
                for r in self._reservations.get(user_id, [])
            ]

    def hold(self, concert_id: int, seat_id: str, user_id: str) -> dict:
        with self._lock:
            seat = self._find(concert_id, seat_id)
            if (
                self._admit_limit is not None
                and self._entry_status(concert_id, user_id) != "ADMITTED"
            ):
                raise HTTPException(403, "user not admitted")
            if seat["status"] != "AVAILABLE":
                raise HTTPException(409, "seat not available")
            seat["status"] = "HELD"
            seat["held_by"] = user_id
            self._expires_at[(concert_id, seat_id)] = self._clock() + self._ttl
            return dict(seat)

    def _finish(self, concert_id: int, seat_id: str, user_id: str, status: str) -> dict:
        with self._lock:
            seat = self._find(concert_id, seat_id)
            if seat["status"] != "HELD" or seat["held_by"] != user_id:
                raise HTTPException(409, "seat not held by user")
            seat["status"] = status
            seat["held_by"] = None
            self._expires_at.pop((concert_id, seat_id), None)
            if status == "RESERVED":
                self._reservations.setdefault(user_id, []).append(
                    {"concert_id": concert_id, "seat_id": seat_id}
                )
                queue = self._queues.get(concert_id, [])
                if user_id in queue:
                    queue.remove(user_id)
            return dict(seat)

    def confirm(self, concert_id: int, seat_id: str, user_id: str) -> dict:
        return self._finish(concert_id, seat_id, user_id, "RESERVED")

    def release(self, concert_id: int, seat_id: str, user_id: str) -> dict:
        return self._finish(concert_id, seat_id, user_id, "AVAILABLE")

    def _coupon_object(self, code: str) -> dict:
        ctype, value, min_amount, grade, limit = SEED_COUPONS[code]
        return {
            "code": code,
            "type": ctype,
            "value": value,
            "min_amount": min_amount,
            "grade": grade,
            "usage_limit": limit,
            "used_count": self._used_count(code),
        }

    def _active_uses(self, code: str):
        for rid, p in self._payments.items():
            if p["coupon_code"] == code and self._by_id[rid]["status"] != "CANCELLED":
                yield rid, self._by_id[rid]

    def _used_count(self, code: str) -> int:
        return sum(1 for _ in self._active_uses(code))

    def _price_quote(
        self, concert_id: int, seat_id: str, user_id: str, code: str | None
    ) -> dict:
        """락을 쥔 상태에서 호출. 쿠폰 검사 1–4를 하고 견적 객체를 만든다."""
        grade = self._grade[(concert_id, seat_id)]
        price = self._prices[concert_id][grade]
        discount = 0
        if code is not None:
            if code not in SEED_COUPONS:
                raise HTTPException(404, "coupon not found")
            ctype, value, min_amount, c_grade, limit = SEED_COUPONS[code]
            if (c_grade is not None and c_grade != grade) or price < min_amount:
                raise HTTPException(409, "coupon not applicable")
            uses = list(self._active_uses(code))
            if any(r["user_id"] == user_id for _, r in uses):
                raise HTTPException(409, "coupon already used")
            if limit is not None and len(uses) >= limit:
                raise HTTPException(409, "coupon exhausted")
            discount = price * value // 100 if ctype == "PERCENT" else min(value, price)
        return {
            "concert_id": concert_id,
            "seat_id": seat_id,
            "grade": grade,
            "price": price,
            "coupon_code": code,
            "discount": discount,
            "amount": price - discount,
        }

    def get_coupon(self, code: str) -> dict:
        with self._lock:
            if code not in SEED_COUPONS:
                raise HTTPException(404, "coupon not found")
            return self._coupon_object(code)

    def quote(self, concert_id: int, seat_id: str, user_id: str, code: str | None) -> dict:
        with self._lock:
            self._find(concert_id, seat_id)
            return self._price_quote(concert_id, seat_id, user_id, code)

    def get_payment(self, reservation_id: str) -> dict:
        with self._lock:
            p = self._payments.get(reservation_id)
            if p is None:
                raise HTTPException(404, "reservation not found")
            return dict(p)

    def pay(
        self,
        concert_id: int,
        seat_id: str,
        user_id: str,
        card_token: str,
        coupon_code: str | None = None,
        expected_amount: int | None = None,
    ) -> dict:
        with self._lock:
            seat = self._find(concert_id, seat_id)
            if seat["status"] != "HELD" or seat["held_by"] != user_id:
                raise HTTPException(409, "seat not held by user")
            q = self._price_quote(concert_id, seat_id, user_id, coupon_code)
            if expected_amount is not None and expected_amount != q["amount"]:
                raise HTTPException(409, "amount mismatch")
            seat["held_by"] = None
            self._expires_at.pop((concert_id, seat_id), None)
            if card_token == DECLINED_TOKEN:
                seat["status"] = "AVAILABLE"
                raise HTTPException(402, "payment declined")
            seat["status"] = "RESERVED"
            rid = f"res-{self._next_rid}"
            self._next_rid += 1
            reservation = {
                "reservation_id": rid,
                "concert_id": concert_id,
                "seat_id": seat_id,
                "user_id": user_id,
                "status": "CONFIRMED",
                "amount": q["amount"],
                "payment_status": "PAID",
            }
            self._by_id[rid] = reservation
            self._payments[rid] = {**q, "reservation_id": rid}
            self._orders.setdefault(user_id, []).append(
                {"reservation": reservation, "grade": q["grade"]}
            )
            self._reservations.setdefault(user_id, []).append(
                {"concert_id": concert_id, "seat_id": seat_id, "_rid": rid}
            )
            queue = self._queues.get(concert_id, [])
            if user_id in queue:
                queue.remove(user_id)
            return dict(reservation)

    def _grade_object(self, concert_id: int, grade: str) -> dict:
        """락을 쥔 상태에서 호출."""
        seats = self._concerts[concert_id]
        count = available = 0
        for sid, seat in seats.items():
            if self._grade[(concert_id, sid)] != grade:
                continue
            self._expire(concert_id, seat)
            count += 1
            available += seat["status"] == "AVAILABLE"
        return {
            "grade": grade,
            "price": self._prices[concert_id][grade],
            "seat_count": count,
            "available_count": available,
        }

    def get_show(self, show_id: int) -> dict:
        if show_id != SHOW_ID:
            raise HTTPException(404, "show not found")
        concerts = sorted(self._starts_at.items(), key=lambda kv: kv[1])
        return {
            "show_id": SHOW_ID,
            "title": SHOW_TITLE,
            "concerts": [
                {"concert_id": cid, "starts_at": at} for cid, at in concerts
            ],
        }

    def get_concert(self, concert_id: int) -> dict:
        with self._lock:
            self._check_concert(concert_id)
            return {
                "concert_id": concert_id,
                "show_id": SHOW_ID,
                "title": SHOW_TITLE,
                "starts_at": self._starts_at[concert_id],
                "grades": [
                    self._grade_object(concert_id, g) for g in self._prices[concert_id]
                ],
            }

    def seat_prices(self, concert_id: int) -> dict:
        with self._lock:
            self._check_concert(concert_id)
            seats = []
            for sid in self._concerts[concert_id]:
                grade = self._grade[(concert_id, sid)]
                seats.append(
                    {
                        "seat_id": sid,
                        "grade": grade,
                        "price": self._prices[concert_id][grade],
                    }
                )
            return {"concert_id": concert_id, "seats": seats}

    def set_price(self, concert_id: int, grade: str, price: int) -> dict:
        with self._lock:
            self._check_concert(concert_id)
            if grade not in self._prices[concert_id]:
                raise HTTPException(404, "grade not found")
            self._prices[concert_id][grade] = price
            return self._grade_object(concert_id, grade)

    def orders(self, user_id: str, status: str | None) -> list[dict]:
        with self._lock:
            result = []
            for o in reversed(self._orders.get(user_id, [])):
                r = o["reservation"]
                if status is not None and r["status"] != status:
                    continue
                cid = r["concert_id"]
                result.append(
                    {
                        "reservation_id": r["reservation_id"],
                        "show_id": SHOW_ID,
                        "title": SHOW_TITLE,
                        "concert_id": cid,
                        "starts_at": self._starts_at[cid],
                        "seat_id": r["seat_id"],
                        "grade": o["grade"],
                        "amount": r["amount"],
                        "status": r["status"],
                        "payment_status": r["payment_status"],
                    }
                )
            return result

    def get_reservation(self, reservation_id: str) -> dict:
        with self._lock:
            r = self._by_id.get(reservation_id)
            if r is None:
                raise HTTPException(404, "reservation not found")
            return dict(r)

    def cancel(self, reservation_id: str, user_id: str) -> dict:
        with self._lock:
            r = self._by_id.get(reservation_id)
            if r is None:
                raise HTTPException(404, "reservation not found")
            if r["user_id"] != user_id:
                raise HTTPException(403, "not reservation owner")
            if r["status"] == "CANCELLED":
                raise HTTPException(409, "reservation already cancelled")
            r["status"] = "CANCELLED"
            r["payment_status"] = "REFUNDED"
            seat = self._concerts[r["concert_id"]][r["seat_id"]]
            seat["status"] = "AVAILABLE"
            seat["held_by"] = None
            self._expires_at.pop((r["concert_id"], r["seat_id"]), None)
            items = self._reservations.get(user_id, [])
            self._reservations[user_id] = [
                i for i in items if i.get("_rid") != reservation_id
            ]
            return dict(r)


def create_app(
    clock: Callable[[], float] | None = None,
    hold_ttl_seconds: float = 300,
    admit_limit: int | None = None,
) -> FastAPI:
    app = FastAPI()
    store = SeatStore(clock or time.monotonic, hold_ttl_seconds, admit_limit)

    @app.get("/concerts/{concert_id}/seats")
    def list_seats(concert_id: int):
        seats = store.list_seats(concert_id)
        if seats is None:
            raise HTTPException(404, "concert not found")
        return {"concert_id": concert_id, "seats": seats}

    @app.post("/concerts/{concert_id}/seats/{seat_id}/hold")
    def hold_seat(concert_id: int, seat_id: str, body: HoldRequest):
        return store.hold(concert_id, seat_id, body.user_id)

    @app.post("/concerts/{concert_id}/seats/{seat_id}/confirm")
    def confirm_seat(concert_id: int, seat_id: str, body: HoldRequest):
        return store.confirm(concert_id, seat_id, body.user_id)

    @app.post("/concerts/{concert_id}/seats/{seat_id}/release")
    def release_seat(concert_id: int, seat_id: str, body: HoldRequest):
        return store.release(concert_id, seat_id, body.user_id)

    @app.post("/concerts/{concert_id}/seats/{seat_id}/payments", status_code=201)
    def pay_seat(concert_id: int, seat_id: str, body: PaymentRequest):
        return store.pay(
            concert_id,
            seat_id,
            body.user_id,
            body.card_token,
            body.coupon_code,
            body.expected_amount,
        )

    @app.post("/concerts/{concert_id}/seats/{seat_id}/quote")
    def quote_seat(concert_id: int, seat_id: str, body: QuoteRequest):
        return store.quote(concert_id, seat_id, body.user_id, body.coupon_code)

    @app.get("/coupons/{code}")
    def get_coupon(code: str):
        return store.get_coupon(code)

    @app.get("/reservations/{reservation_id}/payment")
    def get_payment(reservation_id: str):
        return store.get_payment(reservation_id)

    @app.get("/reservations/{reservation_id}")
    def get_reservation(reservation_id: str):
        return store.get_reservation(reservation_id)

    @app.post("/reservations/{reservation_id}/cancel")
    def cancel_reservation(reservation_id: str, body: HoldRequest):
        return store.cancel(reservation_id, body.user_id)

    @app.get("/shows/{show_id}")
    def get_show(show_id: int):
        return store.get_show(show_id)

    @app.get("/concerts/{concert_id}")
    def get_concert(concert_id: int):
        return store.get_concert(concert_id)

    @app.get("/concerts/{concert_id}/seat-prices")
    def seat_prices(concert_id: int):
        return store.seat_prices(concert_id)

    @app.put("/concerts/{concert_id}/grades/{grade}/price")
    def set_price(concert_id: int, grade: str, body: PriceRequest):
        return store.set_price(concert_id, grade, body.price)

    @app.get("/users/{user_id}/orders")
    def orders(user_id: str, status: Literal["CONFIRMED", "CANCELLED"] | None = Query(None)):
        return {"user_id": user_id, "orders": store.orders(user_id, status)}

    @app.post("/concerts/{concert_id}/queue")
    def join_queue(concert_id: int, body: HoldRequest):
        return store.join_queue(concert_id, body.user_id)

    @app.get("/concerts/{concert_id}/queue/{user_id}")
    def get_queue_entry(concert_id: int, user_id: str):
        return store.get_queue_entry(concert_id, user_id)

    @app.delete("/concerts/{concert_id}/queue/{user_id}", status_code=204)
    def leave_queue(concert_id: int, user_id: str):
        store.leave_queue(concert_id, user_id)

    @app.get("/users/{user_id}/reservations")
    def reservations(user_id: str):
        return {"user_id": user_id, "reservations": store.reservations(user_id)}

    return app

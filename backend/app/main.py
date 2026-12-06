import threading
import time
from typing import Callable

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field, StrictStr


class HoldRequest(BaseModel):
    user_id: StrictStr = Field(min_length=1)


class PaymentRequest(BaseModel):
    user_id: StrictStr = Field(min_length=1)
    card_token: StrictStr = Field(min_length=1)


SEAT_PRICE = 50000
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
        self._concerts: dict[int, dict[str, dict]] = {
            1: {
                seat_id: {"seat_id": seat_id, "status": status, "held_by": None}
                for seat_id, status in [
                    ("A1", "AVAILABLE"),
                    ("A2", "AVAILABLE"),
                    ("A3", "AVAILABLE"),
                    ("A4", "AVAILABLE"),
                    ("A5", "RESERVED"),
                ]
            }
        }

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

    def pay(self, concert_id: int, seat_id: str, user_id: str, card_token: str) -> dict:
        with self._lock:
            seat = self._find(concert_id, seat_id)
            if seat["status"] != "HELD" or seat["held_by"] != user_id:
                raise HTTPException(409, "seat not held by user")
            seat["status"] = "AVAILABLE" if card_token == DECLINED_TOKEN else "RESERVED"
            seat["held_by"] = None
            self._expires_at.pop((concert_id, seat_id), None)
            if card_token == DECLINED_TOKEN:
                raise HTTPException(402, "payment declined")
            rid = f"res-{self._next_rid}"
            self._next_rid += 1
            reservation = {
                "reservation_id": rid,
                "concert_id": concert_id,
                "seat_id": seat_id,
                "user_id": user_id,
                "status": "CONFIRMED",
                "amount": SEAT_PRICE,
                "payment_status": "PAID",
            }
            self._by_id[rid] = reservation
            self._reservations.setdefault(user_id, []).append(
                {"concert_id": concert_id, "seat_id": seat_id, "_rid": rid}
            )
            queue = self._queues.get(concert_id, [])
            if user_id in queue:
                queue.remove(user_id)
            return dict(reservation)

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
        return store.pay(concert_id, seat_id, body.user_id, body.card_token)

    @app.get("/reservations/{reservation_id}")
    def get_reservation(reservation_id: str):
        return store.get_reservation(reservation_id)

    @app.post("/reservations/{reservation_id}/cancel")
    def cancel_reservation(reservation_id: str, body: HoldRequest):
        return store.cancel(reservation_id, body.user_id)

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

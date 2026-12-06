import threading

from fastapi import FastAPI, HTTPException
from pydantic import BaseModel, Field, StrictStr


class HoldRequest(BaseModel):
    user_id: StrictStr = Field(min_length=1)


class SeatStore:
    """시드된 메모리 저장소. 선점의 확인 후 변경은 하나의 락 안에서 수행한다."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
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

    def list_seats(self, concert_id: int) -> list[dict] | None:
        with self._lock:
            seats = self._concerts.get(concert_id)
            return None if seats is None else [dict(s) for s in seats.values()]

    def hold(self, concert_id: int, seat_id: str, user_id: str) -> dict:
        with self._lock:
            seats = self._concerts.get(concert_id)
            if seats is None:
                raise HTTPException(404, "concert not found")
            seat = seats.get(seat_id)
            if seat is None:
                raise HTTPException(404, "seat not found")
            if seat["status"] != "AVAILABLE":
                raise HTTPException(409, "seat not available")
            seat["status"] = "HELD"
            seat["held_by"] = user_id
            return dict(seat)


def create_app() -> FastAPI:
    app = FastAPI()
    store = SeatStore()

    @app.get("/concerts/{concert_id}/seats")
    def list_seats(concert_id: int):
        seats = store.list_seats(concert_id)
        if seats is None:
            raise HTTPException(404, "concert not found")
        return {"concert_id": concert_id, "seats": seats}

    @app.post("/concerts/{concert_id}/seats/{seat_id}/hold")
    def hold_seat(concert_id: int, seat_id: str, body: HoldRequest):
        return store.hold(concert_id, seat_id, body.user_id)

    return app

# 슬라이스 1: 좌석 조회·선점 (API 계약)

목표: 같은 좌석을 두 사람이 동시에 선점하지 못하게 한다. 이번 슬라이스는 FastAPI + 메모리 저장소만 쓴다.
PostgreSQL·Redis, 선점 만료(TTL), 결제·예약 확정은 **범위 밖**이다(다음 슬라이스).

## 실행 환경
- 저장소 루트의 `.venv` (의존성: 루트 `requirements.txt` — lead 소유)
- 테스트 실행: 저장소 루트에서 `.venv/bin/python -m pytest -q tests`
  (`-m pytest`라서 루트가 `sys.path`에 들어가 `import backend...`가 된다)

## 모듈 계약
- `backend/app/main.py`에 `create_app() -> fastapi.FastAPI`가 있다.
- `create_app()`을 호출할 때마다 **새 메모리 저장소**를 가진 앱을 만든다(테스트 간 상태 공유 없음).
- 저장소는 아래 시드 데이터로 시작한다.
- 테스트는 `fastapi.testclient.TestClient(create_app())`로 호출한다.

## 시드 데이터
- 공연 `concert_id = 1`, 좌석 5개: `A1, A2, A3, A4, A5` (이 순서)
- `A1`–`A4`는 `AVAILABLE`, `A5`는 `RESERVED`(`held_by: null`)
- 그 외 concert_id는 존재하지 않는다.

## 좌석 객체
```json
{"seat_id": "A1", "status": "AVAILABLE", "held_by": null}
```
- `status`: `"AVAILABLE" | "HELD" | "RESERVED"`
- `held_by`: HELD일 때 선점한 `user_id`, 그 외 `null`

## API
### `GET /concerts/{concert_id}/seats`
- 200: `{"concert_id": 1, "seats": [좌석 객체...]}` — 시드 순서 유지
- 404: 공연이 없음. 본문 `{"detail": "concert not found"}`

### `POST /concerts/{concert_id}/seats/{seat_id}/hold`
- 요청 본문: `{"user_id": "<비어 있지 않은 문자열>"}`
- 200: 선점 성공. 본문은 갱신된 좌석 객체 (`status: "HELD"`, `held_by: user_id`)
- 404: 공연 또는 좌석이 없음. `{"detail": "concert not found"}` / `{"detail": "seat not found"}`
- 409: 좌석이 `HELD` 또는 `RESERVED` (같은 사용자의 재선점도 409). `{"detail": "seat not available"}`
- 422: `user_id` 누락·빈 문자열·문자열 아님 (FastAPI 기본 검증 응답 형식이면 된다)

## 동시성 요구사항 (핵심)
- 같은 좌석에 동시에 들어온 N개의 선점 요청 중 **정확히 1개만 200**, 나머지는 409.
- 메모리 저장소의 "확인 후 변경"은 원자적이어야 한다(예: `threading.Lock`).
- 검증 예: `ThreadPoolExecutor`로 같은 앱(TestClient)에 서로 다른 user_id 20개로 동시에 hold → 200은 1개, 이후 GET에서 해당 좌석 `held_by`가 그 성공 user_id.

## 완료 기준
- `tests/` 아래 슬라이스 1 테스트가 위 계약 전부를 다룬다(정상·404·409·422·동시성).
- RED: 구현 없이 실행하면 실패 이유가 '미구현'(예: `ModuleNotFoundError: backend` 또는 404/501)이다.
- GREEN: server가 `backend/`만 바꿔 전부 통과, `python3 scripts/verify_tests.py check` OK.
- review 지적 사항 해결 후 통합.

## 결과 (2026-12-07 완료)
- RED: test `tests/test_slice01_seat_hold.py`, 실패 이유 `ModuleNotFoundError: backend` 확인 → 해시 기록
- GREEN: server `backend/app/main.py` (SeatStore, 단일 `threading.Lock` 안에서 확인→변경), pytest 21 passed, verify_tests check OK
- review: 지적 없음 (락 원자성은 코드로 확인함)
- 다음 슬라이스 후보: 선점 만료(TTL), PostgreSQL·Redis 저장소, 예약 확정

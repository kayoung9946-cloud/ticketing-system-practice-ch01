# 슬라이스 2: 선점 만료(TTL)·예약 확정·선점 해제 (API 계약)

목표: 선점(HELD)이 영원히 좌석을 잡아두지 않게 하고, 선점한 사용자만 좌석을 확정(RESERVED)하거나 놓아줄(AVAILABLE) 수 있게 한다.
여전히 FastAPI + 메모리 저장소만 쓴다. PostgreSQL·Redis, 결제는 **범위 밖**이다.

## 실행 환경
슬라이스 1과 같다. 저장소 루트에서 `.venv/bin/python -m pytest -q tests`.

## 하위 호환 (필수)
- 슬라이스 1 테스트(`tests/test_slice01_seat_hold.py`)는 **수정 없이** 계속 통과해야 한다.
- 좌석 객체 모양은 그대로다: `{"seat_id", "status", "held_by"}` — 필드를 추가하지 않는다.
- `create_app()` 무인자 호출은 그대로 동작한다.

## 모듈 계약
- `create_app(clock=None, hold_ttl_seconds=300) -> FastAPI` (키워드 인자)
  - `clock`: 인자 없는 호출 가능 객체, 초 단위 `float`를 돌려준다. `None`이면 `time.monotonic`.
  - `hold_ttl_seconds`: 선점 유지 시간(초). 기본 300.
- 테스트는 가짜 시계를 주입한다. 예:
  ```python
  now = [1000.0]
  client = TestClient(create_app(clock=lambda: now[0], hold_ttl_seconds=60))
  now[0] += 60  # 만료 시점
  ```

## 만료 규칙
- 시각 `t0`에 성공한 선점은 `clock() >= t0 + hold_ttl_seconds`가 되는 순간 만료된다(경계값 포함: 정확히 TTL이 지나면 만료).
- 만료된 선점은 모든 API에서 `AVAILABLE`, `held_by: null`로 보인다/취급된다(조회 시 계산하든, 백그라운드 없이 지연 처리하든 구현 자유. 백그라운드 스레드는 쓰지 않는다).
- 만료된 좌석은 누구나(원래 선점자 포함) 다시 선점할 수 있다 → 200, 새 `t0`부터 다시 TTL.
- `RESERVED`는 만료되지 않는다.

## API (슬라이스 1 엔드포인트는 위 만료 규칙만 추가로 따른다)

### `POST /concerts/{concert_id}/seats/{seat_id}/confirm`
- 요청 본문: `{"user_id": "<비어 있지 않은 문자열>"}`
- 200: 좌석이 아직 만료되지 않은 상태로 **이 user_id에 의해** `HELD`. 본문은 갱신된 좌석 객체 `{"seat_id", "status": "RESERVED", "held_by": null}`
- 404: `{"detail": "concert not found"}` / `{"detail": "seat not found"}`
- 409: 그 외 전부 — `AVAILABLE`, 만료된 선점, 다른 사용자의 선점, 이미 `RESERVED`. `{"detail": "seat not held by user"}`
- 422: `user_id` 누락·빈 문자열·문자열 아님

### `POST /concerts/{concert_id}/seats/{seat_id}/release`
- 요청 본문·404·409·422는 confirm과 같다(409 detail도 `"seat not held by user"`).
- 200: 본문은 갱신된 좌석 객체 `{"seat_id", "status": "AVAILABLE", "held_by": null}`. 해제 직후 다른 사용자가 선점할 수 있다.

### 검사 순서
404(공연 → 좌석) → 422는 FastAPI가 먼저 낼 수 있으므로 순서를 테스트하지 않는다. 404와 409가 겹칠 일은 없다.

## 동시성 요구사항
- 상태 확인(만료 판정 포함) 후 변경은 하나의 락 안에서 원자적이어야 한다.
- 검증 예 1: 같은 사용자가 같은 좌석에 confirm 20개를 동시에 → 200은 정확히 1개, 나머지 409, 최종 `RESERVED`.
- 검증 예 2: 만료된 좌석에 서로 다른 user_id 20개로 동시에 hold → 200은 정확히 1개, GET의 `held_by`가 그 사용자.
- 검증 예 3: 선점자의 confirm과 release가 동시에 → 둘 중 정확히 하나만 200, 최종 상태가 그 성공한 쪽과 일치.

## 완료 기준
- `tests/test_slice02_hold_expiry_confirm.py`(새 파일)가 위 계약 전부를 다룬다: 만료 경계(TTL-ε 유지 / TTL 정각 만료), 만료 후 재선점, confirm·release 정상·404·409(각 사유)·422, 동시성 3종, 기본 인자 `create_app()` 동작.
- 슬라이스 1 테스트 파일은 건드리지 않는다.
- RED: 구현 없이 실행하면 실패 이유가 '미구현'(예: `create_app()`이 `clock` 인자를 모름 → `TypeError`, confirm/release 404/405)이어야 한다. 슬라이스 1 테스트는 RED 단계에서도 통과 상태여야 한다.
- GREEN: server가 `backend/`만 바꿔 전부 통과, `python3 scripts/verify_tests.py check` OK.
- review 지적 사항 해결 후 통합.

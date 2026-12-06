# 슬라이스 4: 결제 처리·예약 확정 상태 전이·취소/환불 (API 계약)

목표: 선점한 좌석을 **결제로 확정**하고(결제 실패 시 선점 해제), 확정된 예약을 사용자가 **취소해 전액 환불**받을 수 있게 한다.
예약은 고유 ID와 상태(`CONFIRMED → CANCELLED`)를 가진다. 여전히 FastAPI + 메모리 저장소만 쓴다.
실제 PG 연동, 부분 환불·취소 수수료, 결제 멱등 키, PostgreSQL·Redis, 입장 후 시간 제한은 **범위 밖**이다.

## 실행 환경
슬라이스 1–3과 같다. 저장소 루트에서 `.venv/bin/python -m pytest -q tests`.

## 하위 호환 (필수)
- 슬라이스 1–3 테스트는 **수정 없이** 계속 통과해야 한다(현재 152개).
- 좌석 객체 모양은 그대로 `{"seat_id", "status", "held_by"}`.
- `create_app()`과 기존 키워드 인자(`clock`, `hold_ttl_seconds`, `admit_limit`)는 지금처럼 동작한다. **새 인자는 추가하지 않는다.**
- 기존 `POST .../confirm`(결제 없는 확정)은 그대로 둔다. confirm으로 생긴 예약은 예약 ID가 없고 이 슬라이스의 취소 대상이 아니다.
- `GET /users/{user_id}/reservations`의 응답 모양은 그대로 `{"user_id", "reservations": [{"concert_id", "seat_id"}, ...]}`다(필드 추가 없음).

## 가격과 가짜 결제 수단
- 좌석 가격은 모든 좌석 **50000**(정수, 원)으로 고정.
- 외부 PG 대신 앱 안의 결정적 가짜 결제를 쓴다:
  - `card_token == "tok_declined"` → 결제 거절
  - 그 외 비어 있지 않은 문자열 → 승인
  - 환불은 항상 성공한다.

## 예약 객체
```json
{
  "reservation_id": "<불투명한 비어 있지 않은 문자열>",
  "concert_id": 1,
  "seat_id": "A2",
  "user_id": "u1",
  "status": "CONFIRMED",
  "amount": 50000,
  "payment_status": "PAID"
}
```
- `reservation_id`: 앱 인스턴스 안에서 유일. 형식은 정하지 않는다(테스트는 형식을 단언하지 않는다).
- 상태 전이는 두 가지뿐이다(정해진 쌍으로만 바뀜):
  - 결제 성공 → `status: "CONFIRMED"`, `payment_status: "PAID"`
  - 취소 → `status: "CANCELLED"`, `payment_status: "REFUNDED"`
  - `CANCELLED`는 최종 상태다(되돌릴 수 없음).
- `amount`는 결제 금액(50000). 취소해도 값은 그대로다(전액 환불).

## API

### `POST /concerts/{concert_id}/seats/{seat_id}/payments`
결제하고 예약을 확정한다.
- 요청 본문: `{"user_id": "<비어 있지 않은 문자열>", "card_token": "<비어 있지 않은 문자열>"}`
- 검사 순서: 404(공연 → 좌석) → 409(좌석이 만료되지 않은 상태로 이 user_id에 의해 HELD가 아님) → 402(결제 거절).
  - 404: `{"detail": "concert not found"}` / `{"detail": "seat not found"}`
  - 409: `{"detail": "seat not held by user"}` — AVAILABLE, 만료된 선점, 다른 사용자의 선점, 이미 RESERVED 전부. 이때 결제는 시도하지 않는다.
  - 422: `user_id`·`card_token` 누락·빈 문자열·문자열 아님(FastAPI 검증이라 다른 오류와의 순서는 테스트하지 않음).
- **201**(결제 승인): 본문은 새 예약 객체(`CONFIRMED`/`PAID`/`amount` 50000).
  - 좌석은 `RESERVED`, `held_by: null`이 된다(만료 시각도 지움).
  - `GET /users/{user_id}/reservations` 목록 끝에 `{"concert_id", "seat_id"}`가 붙는다(confirm과 같은 목록·같은 순서 규칙).
  - 그 사용자가 그 공연 대기열에 있으면 **자동으로 나간다**(confirm과 같음) → 다음 WAITING 승격.
- **402**(결제 거절): `{"detail": "payment declined"}`
  - 선점이 **해제**된다: 좌석 `AVAILABLE`, `held_by: null`. 곧바로 누구나(게이트 규칙 안에서) 다시 선점할 수 있다.
  - 예약은 만들어지지 않고 예약 목록도 그대로다.
  - 대기열 상태는 바뀌지 않는다(ADMITTED는 계속 ADMITTED라 다른 좌석을 다시 선점할 수 있다).
- 게이트(`admit_limit`)는 적용하지 않는다(confirm과 같음, 선점자 본인 검사로 충분).

### `GET /reservations/{reservation_id}`
- 200: 예약 객체(현재 상태).
- 404: `{"detail": "reservation not found"}`

### `POST /reservations/{reservation_id}/cancel`
예약을 취소하고 전액 환불한다.
- 요청 본문: `{"user_id": "<비어 있지 않은 문자열>"}`
- 검사 순서: 404 → 403 → 409.
  - 404: `{"detail": "reservation not found"}`
  - 403: `{"detail": "not reservation owner"}` — user_id가 예약자와 다름.
  - 409: `{"detail": "reservation already cancelled"}`
  - 422: `user_id` 누락·빈 문자열·문자열 아님
- **200**: 본문은 갱신된 예약 객체(`CANCELLED`/`REFUNDED`, `amount` 50000 유지).
  - 좌석은 `AVAILABLE`, `held_by: null`로 돌아가 다시 선점할 수 있다(게이트 규칙은 그대로 적용).
  - 그 항목 `{"concert_id", "seat_id"}`가 `GET /users/{user_id}/reservations`에서 **빠진다**(나머지 순서는 유지).
  - 대기열에는 영향이 없다(재참가시키지 않음).
  - 취소된 예약도 `GET /reservations/{id}`로 계속 조회된다.

## 동시성 요구사항
- 결제의 선점자 검사 → 결제 → 좌석·예약·대기열 변경, 취소의 상태 검사 → 환불 → 좌석·예약 변경은 각각 하나의 락 안에서 원자적이어야 한다(슬라이스 1–3과 같은 저장소 락 권장).
- 검증 예 1: 선점자가 같은 좌석에 결제 20개를 동시에 → 201은 정확히 1개, 나머지 409. 예약 목록에 그 좌석 1건.
- 검증 예 2: 선점자의 결제와 release(또는 confirm)가 동시에 → 정확히 하나만 성공(201 또는 200), 최종 좌석 상태와 예약 목록이 성공한 쪽과 일치.
- 검증 예 3: 같은 예약에 취소 20개를 동시에 → 200은 정확히 1개, 나머지 409. 좌석 `AVAILABLE`, 예약 목록에서 정확히 한 번 빠짐.
- 검증 예 4: 취소 직후 풀린 좌석에 서로 다른 user_id 20개로 동시에 hold → 200은 정확히 1개.

## 완료 기준
- `tests/test_slice04_payment_cancel_refund.py`(새 파일)가 위 계약 전부를 다룬다: 결제 승인(201·예약 객체·좌석 RESERVED·예약 목록·대기열 자동 퇴장과 승격), 결제 거절(402·선점 해제·예약 없음·대기열 유지·재선점 가능), 결제 404·409(각 사유, 만료 경계 포함)·422, 예약 조회(200·404), 취소(200·상태 전이·좌석 복귀·목록에서 제거·순서 유지·취소 후 재선점), 취소 404·403·409·422와 검사 순서, 기존 confirm 경로 유지, 동시성 4종.
- 슬라이스 1–3 테스트 파일은 건드리지 않는다.
- RED: 구현 없이 실행하면 새 테스트의 실패 이유가 '미구현'(payments·reservations 엔드포인트 404/405)이어야 하고, 슬라이스 1–3(152개)은 통과 상태여야 한다.
- GREEN: server가 `backend/`만 바꿔 전부 통과, `python3 scripts/verify_tests.py check` OK.
- review 지적 사항 해결 후 결과를 이 문서에 기록하고 통합.

## 계약 보충 (RED 단계에서 확정한 해석)
test가 문서에 명시되지 않은 부분을 아래처럼 해석했고 lead가 계약과 일치한다고 승인했다. 테스트가 이를 단언한다.
1. 거절 토큰이라도 좌석이 AVAILABLE·만료·다른 사용자 선점이면 409(결제 시도 안 함)이고, 다른 사용자의 선점은 해제되지 않는다.
2. 결제 거절 후 같은 사용자가 다시 결제하면 409(선점이 이미 해제됨).
3. 취소 후 같은 좌석을 다시 결제하면 새 `reservation_id`가 생긴다. 옛 ID를 다시 취소하면 409이고 새 예약·좌석 상태에는 영향이 없다.
4. 대기열에 없는(이미 나간) 선점자도 결제할 수 있고, 이때 승격은 없다.
5. 취소 후 원래 예약자가 게이트가 켜진 상태에서 다시 선점하려면 대기열에서 ADMITTED여야 한다(아니면 403).
6. 결제로 만든 예약과 confirm 예약은 `GET /users/{user_id}/reservations` 한 목록에서 완료 순서대로 섞인다.
7. 취소는 시계와 무관하다(TTL이 지난 뒤에도 200).

## 결과 (2026-12-07 완료)

| 단계 | 커밋 | 내용 |
|---|---|---|
| 설계 | `a1278b0` | 이 문서(API 계약) |
| RED | `59b5019` | test `tests/test_slice04_payment_cancel_refund.py` 107개. 105개가 payments·reservations 엔드포인트 404(`Not Found`)로 실패 → 미구현 확인. 통과 2개는 의도된 가드(`test_confirm_still_works_without_payment`, `test_confirm_creates_no_reservation_id_object`). 슬라이스 1–3은 152 passed 유지. 해시 기록 |
| GREEN | `a25c0bb` | server `backend/app/main.py`: `PaymentRequest`, 가격 50000·거절 토큰 상수, `pay`(검사 404→409→402, 거절 시 선점 해제, 승인 시 예약 생성·목록 추가·대기열 퇴장), `get_reservation`, `cancel`(404→403→409, 좌석 복귀·목록 제거). 예약 ID별 저장소 `_by_id`, 목록 항목의 내부 키 `_rid`는 응답에서 제외. 전부 기존 store 락 하나 |
| 리뷰·최종 검증 | (이 커밋) | 아래 |

- review(dev-review): 지적 없음(must-fix·nit 0). 결제·취소의 검사와 변경이 같은 락 안인지, 결제 404→409→402·취소 404→403→409 순서, 실패 경로의 상태 보존, 예약 목록 응답에서 `_rid` 제외, 기존 confirm·`create_app` 인자 호환, 동시성 테스트가 barrier로 실제 경합을 만드는지 확인함. 리뷰로 바뀐 파일 없음.
- lead 최종 검증: `.venv/bin/python -m pytest -q tests` → 259 passed (슬라이스 1–3 152 + 슬라이스 4 107), `python3 scripts/verify_tests.py check` → OK (보호 파일 5개 일치).
- 알려진 한계(이번 범위에서 수용): 결제가 앱 안의 가짜 결제라 락 안에서 즉시 끝난다. 실제 PG를 붙이면 외부 호출을 락 밖으로 빼고 결제 대기 상태(`PENDING`)·멱등 키·타임아웃 처리가 필요하다. confirm으로 만든 예약은 ID가 없어 취소할 수 없다. 부분 환불·취소 수수료는 없다.
- 알려진 경고: starlette TestClient의 httpx 관련 폐기 경고 1건(기능 무관).
- 다음 슬라이스 후보: 실제 결제 연동 대비(결제 대기 상태·멱등 키), PostgreSQL 저장소 전환, Redis 기반 대기열·선점 TTL, 입장 후 시간 제한.

## 커밋 단위 (필수, 4개)
1. 설계: 이 문서 — `docs: add slice 4 payment, confirmation and cancel/refund API contract`
2. RED: 테스트 파일 + `scripts/test-hashes.json` — `test: ... (RED)`
3. GREEN: `backend/`만 — `feat: ... (GREEN)`
4. 리뷰·최종 검증: 이 문서의 결과 절 — `docs: record slice 4 review result and final verification`

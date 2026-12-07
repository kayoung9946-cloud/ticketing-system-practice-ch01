# 슬라이스 6: 할인 쿠폰·프로모션 코드 적용, 결제 금액 검증 (API 계약)

목표: 결제할 때 쿠폰(프로모션 코드)으로 할인받고, 결제 전에 최종 금액을 미리 계산(견적)해 볼 수 있으며,
클라이언트가 본 금액과 실제 청구 금액이 다르면 결제를 막는다(결제 금액 검증). 여전히 FastAPI + 메모리 저장소만 쓴다.
쿠폰 생성·수정(관리자), 쿠폰 유효 기간, 중복 할인(쿠폰 2개 이상), 부분 환불, PostgreSQL·Redis는 **범위 밖**이다.

## 실행 환경
슬라이스 1–5와 같다. 저장소 루트에서 `.venv/bin/python -m pytest -q tests`.

## 하위 호환 (필수)
- 슬라이스 1–5 테스트는 **수정 없이** 계속 통과해야 한다.
- 좌석 객체, 예약 객체(키 7개), 주문 객체, 등급 객체, `GET /users/{user_id}/reservations` 모양은 그대로다. **필드를 추가하지 않는다.**
- 쿠폰 없이 하는 결제 요청(`{"user_id", "card_token"}`)은 슬라이스 4·5와 똑같이 동작한다(금액 = 결제 시점 등급 가격).
- `create_app()`과 기존 키워드 인자는 그대로. 새 인자 없음.

## 시드 쿠폰
| code | type | value | min_amount | grade | usage_limit | 설명 |
|---|---|---|---|---|---|---|
| `WELCOME10` | `PERCENT` | 10 | 0 | `null` | `null` | 10% 할인 |
| `FLAT20000` | `FIXED` | 20000 | 100000 | `null` | `null` | 정가 100000 이상일 때 20000원 할인 |
| `VIP30` | `PERCENT` | 30 | 0 | `"VIP"` | `null` | VIP 등급만 30% 할인 |
| `LIMITED3` | `FIXED` | 5000 | 0 | `null` | 3 | 전체 3회만 사용 가능 |

- 코드는 대소문자를 구분한다(`welcome10`은 없는 쿠폰).
- 모든 쿠폰은 **사용자당 1회**다(성공한 결제 기준).
- `usage_limit`은 전체 사용자 합계 사용 한도(`null`이면 무제한).

## 할인 계산
- `price` = 그 순간의 (회차, 등급) 가격(슬라이스 5).
- `PERCENT`: `discount = floor(price * value / 100)`.
- `FIXED`: `discount = min(value, price)`.
- `amount = price - discount` (정수, ≥ 0). 쿠폰이 없으면 `discount = 0`, `amount = price`.
- 예약 객체·주문 객체의 `amount`는 이 **할인 후 금액**이고 환불액도 이 금액이다.

## 쿠폰 적용 가능 여부 (순서대로 검사, 첫 실패가 응답)
1. 코드가 없음 → 404 `{"detail": "coupon not found"}`
2. `grade`가 있고 좌석 등급과 다름, 또는 `price < min_amount` → 409 `{"detail": "coupon not applicable"}`
3. 이 user_id가 이미 이 쿠폰으로 결제 성공(취소되지 않음) → 409 `{"detail": "coupon already used"}`
4. `usage_limit`이 있고 사용 수(취소되지 않은 성공 결제 수)가 한도에 도달 → 409 `{"detail": "coupon exhausted"}`

## 객체

### 쿠폰 객체
```json
{"code": "LIMITED3", "type": "FIXED", "value": 5000, "min_amount": 0, "grade": null, "usage_limit": 3, "used_count": 1}
```
- `used_count`: 이 쿠폰을 쓴, 취소되지 않은 성공 결제 수.

### 견적 객체 / 결제 내역 객체
```json
{"concert_id": 2, "seat_id": "V1", "grade": "VIP", "price": 150000, "coupon_code": "VIP30", "discount": 45000, "amount": 105000}
```
- 쿠폰 없으면 `coupon_code: null`, `discount: 0`.
- 결제 내역 객체는 위 키에 `"reservation_id"`를 더한다(결제 시점 값, 이후 가격 변경·취소와 무관하게 그대로).

## API

### `GET /coupons/{code}`
- 200: 쿠폰 객체. 404: `{"detail": "coupon not found"}`

### `POST /concerts/{concert_id}/seats/{seat_id}/quote`
결제 없이 지금 결제하면 얼마인지 계산한다. 아무것도 바꾸지 않는다(쿠폰 사용 수·좌석 상태 불변).
- 요청 본문: `{"user_id": "<비어 있지 않은 문자열>", "coupon_code": "<비어 있지 않은 문자열>" | null | 생략}`
- 좌석 상태와 무관하다(AVAILABLE·HELD·RESERVED 모두 견적 가능).
- 검사 순서: 404(공연 → 좌석) → 쿠폰 검사 1–4.
- 200: 견적 객체. 422: `user_id` 규칙 위반, `coupon_code`가 빈 문자열·문자열 아님.

### `POST /concerts/{concert_id}/seats/{seat_id}/payments` (확장)
- 요청 본문: `{"user_id", "card_token", "coupon_code"?, "expected_amount"?}`
  - `coupon_code`: 선택. 비어 있지 않은 문자열 또는 `null`(= 생략).
  - `expected_amount`: 선택. 정수 ≥ 0(`true`, `"100"`, `1.5`, 음수는 422) 또는 `null`(= 생략).
- 검사 순서(첫 실패가 응답):
  1. 404(공연 → 좌석)
  2. 409 `seat not held by user`(슬라이스 4)
  3. 쿠폰 검사 1–4(쿠폰을 줬을 때만)
  4. `expected_amount`를 줬고 계산한 `amount`와 다름 → 409 `{"detail": "amount mismatch"}`
  5. 402 `payment declined`(슬라이스 4)
- 1–4 실패: 아무것도 바뀌지 않는다(선점 유지, 쿠폰 사용 수 불변, 예약·주문 없음).
- 5(거절): 슬라이스 4와 같이 선점 해제. 쿠폰은 사용되지 않는다.
- 201: 예약 객체(`amount` = 할인 후 금액). 쿠폰 사용이 기록되고 주문의 `amount`도 같다.

### `GET /reservations/{reservation_id}/payment`
- 200: 결제 내역 객체(쿠폰 없는 결제도 있음: `coupon_code: null`, `discount: 0`).
- 404: `{"detail": "reservation not found"}`

### 취소 (슬라이스 4 확장)
- 취소하면 그 결제가 쓴 쿠폰 사용이 **되돌아간다**: `used_count`가 1 줄고, 그 사용자는 같은 쿠폰을 다시 쓸 수 있다.
- 환불액은 그 예약의 `amount`(할인 후 금액) 그대로다.

## 동시성 요구사항
- 쿠폰 검사·사용 기록·좌석·예약 변경, 취소 시 사용 되돌리기는 기존 store 락 하나 안에서 원자적이어야 한다.
- 검증 예 1: 서로 다른 사용자 9명이 9개 좌석(회차 1 `A1`–`A4`, 회차 2 전 좌석)을 선점한 뒤 모두 `LIMITED3`으로 동시에 결제 → 201 정확히 3개, 나머지 409 `coupon exhausted`, `used_count` 3. 실패한 6명의 선점은 유지된다.
- 검증 예 2: 한 사용자가 두 좌석을 선점하고 `WELCOME10`으로 동시에 결제 → 201 정확히 1개, 다른 하나는 409 `coupon already used`.
- 검증 예 3: 견적으로 받은 `amount`를 `expected_amount`로 보내는 결제와 그 등급 가격 변경을 동시에 → 결과는 (201이고 `amount` == expected) 또는 (409 `amount mismatch`이고 선점 유지) 둘 중 하나. 반복 라운드로 확인.

## 완료 기준
- `tests/test_slice06_coupons_amount_validation.py`(새 파일)가 위 계약 전부를 다룬다: 쿠폰 조회(200·404·used_count 변화), 견적(쿠폰 종류별 계산·PERCENT 내림(floor)·FLAT20000의 min_amount 경계(정가 100000 미만 409)·VIP30의 등급 제한·검사 순서·좌석 상태 무관·아무것도 안 바뀜·422), 결제 확장(쿠폰별 금액, 쿠폰 오류 4종과 순서, 오류 시 불변, expected_amount 일치·불일치·422, 거절 시 쿠폰 미사용), 결제 내역(200·404·가격 변경 후 불변), 취소 시 쿠폰 되돌리기·환불액, 쿠폰 없는 결제 하위 호환, 동시성 3종.
- 슬라이스 1–5 테스트 파일은 건드리지 않는다.
- RED: 새 테스트의 실패 이유가 '미구현'(새 엔드포인트 404/405, 쿠폰이 무시되어 금액 불일치 등)이어야 하고, 슬라이스 1–5는 통과 상태여야 한다.
- GREEN: server가 `backend/`만 바꿔 전부 통과, `python3 scripts/verify_tests.py check` OK.
- review 지적 사항 해결 후 결과를 이 문서에 기록하고 통합.

## 커밋 단위 (필수, 4개)
1. 설계: 이 문서 — `docs: add slice 6 coupon, promo code and payment amount validation API contract`
2. RED: 테스트 파일 + `scripts/test-hashes.json` — `test: ... (RED)`
3. GREEN: `backend/`만 — `feat: ... (GREEN)`
4. 리뷰·최종 검증: 이 문서의 결과 절 — `docs: record slice 6 review result and final verification`

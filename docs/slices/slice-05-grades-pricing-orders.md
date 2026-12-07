# 슬라이스 5: 공연·회차별 좌석 등급·가격 정책, 주문 내역 조회 (API 계약)

목표: 한 공연(show)에 여러 회차(concert)를 두고, 회차마다 좌석 등급(grade)과 등급별 가격을 따로 정한다.
결제 금액은 **결제 시점의** 그 회차·등급 가격이 되고, 사용자는 결제로 만든 주문 내역(확정·취소 포함)을 조회할 수 있다.
여전히 FastAPI + 메모리 저장소만 쓴다. 가격 변경 권한(인증·관리자), 좌석 등급 변경, 할인·쿠폰, 부분 환불, PostgreSQL·Redis는 **범위 밖**이다.

## 용어
- **공연(show)**: 같은 작품. `show_id`로 식별.
- **회차(concert)**: 공연의 한 번의 상연. 기존 API의 `concert_id`가 곧 회차다(경로·필드 이름은 바꾸지 않는다).

## 실행 환경
슬라이스 1–4와 같다. 저장소 루트에서 `.venv/bin/python -m pytest -q tests`.

## 하위 호환 (필수)
- 슬라이스 1–4 테스트는 **수정 없이** 계속 통과해야 한다(현재 259개).
- 좌석 객체 `{"seat_id", "status", "held_by"}`, 슬라이스 4 예약 객체(키 7개), `GET /users/{user_id}/reservations` 응답 모양은 그대로다. **필드를 추가하지 않는다.**
- `create_app()`과 기존 키워드 인자는 지금처럼 동작한다. 새 인자는 추가하지 않는다.
- 회차 1의 좌석·상태는 그대로이고 가격도 50000 그대로다(아래 시드). 그래서 슬라이스 4의 "모든 좌석 50000 고정"은 이 슬라이스의 가격 정책으로 대체되지만 결과는 같다.
- 존재하지 않는 공연·회차 예로 999를 쓴다(테스트도 999를 쓴다).

## 시드 데이터
- 공연 `show_id = 1`, `title = "Winter Concert"`, 회차 2개:

| concert_id | starts_at | 등급(가격) | 좌석(등급, 초기 상태) |
|---|---|---|---|
| 1 | `"2027-01-15T19:00:00+09:00"` | `R`(50000) | `A1`–`A4` R AVAILABLE, `A5` R RESERVED (기존 그대로) |
| 2 | `"2027-01-16T15:00:00+09:00"` | `VIP`(150000), `R`(70000) | `V1`, `V2` VIP AVAILABLE, `R1`, `R2`, `R3` R AVAILABLE |

- 좌석 순서는 표의 순서다(`GET /concerts/2/seats`도 `V1, V2, R1, R2, R3`). 등급 순서는 표의 괄호 순서다.
- 회차 2도 회차 1과 똑같이 기존 API 전부(hold·confirm·release·payments·queue·게이트)를 따른다.
- 그 외 show_id·concert_id는 존재하지 않는다.

## 객체

### 등급 객체
```json
{"grade": "R", "price": 70000, "seat_count": 3, "available_count": 2}
```
- `seat_count`: 그 회차에서 그 등급인 좌석 수.
- `available_count`: 조회 시점에 `AVAILABLE`인 좌석 수(만료된 선점은 AVAILABLE로 센다, 슬라이스 2 규칙).

### 좌석 가격 항목
```json
{"seat_id": "V1", "grade": "VIP", "price": 150000}
```

### 주문 객체
```json
{
  "reservation_id": "<결제로 만든 예약 ID>",
  "show_id": 1,
  "title": "Winter Concert",
  "concert_id": 2,
  "starts_at": "2027-01-16T15:00:00+09:00",
  "seat_id": "V1",
  "grade": "VIP",
  "amount": 150000,
  "status": "CONFIRMED",
  "payment_status": "PAID"
}
```
- 슬라이스 4 결제(`POST .../payments` 201)로 만든 예약 하나가 주문 하나다. `reservation_id`·`amount`·`status`·`payment_status`는 그 예약과 항상 같다.
- `grade`·`amount`는 **결제 시점 값**이다. 결제 뒤 가격이 바뀌어도 주문·예약의 `amount`와 환불액은 바뀌지 않는다.

## 가격 정책
- 결제 금액 = 결제가 승인되는 순간의 (회차, 그 좌석 등급) 가격. 예약 객체의 `amount`와 주문의 `amount`가 이 값이다.
- 취소 환불액 = 그 예약의 `amount`(전액, 슬라이스 4와 같음).
- 가격 변경은 아직 결제하지 않은 좌석에만 영향을 준다(선점 중인 좌석 포함: 선점 후 가격이 바뀌면 결제 시 새 가격).

## API

### `GET /shows/{show_id}`
- 200: `{"show_id": 1, "title": "Winter Concert", "concerts": [{"concert_id": 1, "starts_at": "..."}, {"concert_id": 2, "starts_at": "..."}]}` — `starts_at` 오름차순.
- 404: `{"detail": "show not found"}`

### `GET /concerts/{concert_id}`
- 200: `{"concert_id": 2, "show_id": 1, "title": "Winter Concert", "starts_at": "...", "grades": [등급 객체, ...]}` — 등급은 시드 순서.
- 404: `{"detail": "concert not found"}`

### `GET /concerts/{concert_id}/seat-prices`
- 200: `{"concert_id": 2, "seats": [좌석 가격 항목, ...]}` — 좌석 순서는 `GET .../seats`와 같다. 상태와 무관하게 전 좌석(`A5` 포함).
- 404: `{"detail": "concert not found"}`

### `PUT /concerts/{concert_id}/grades/{grade}/price`
- 요청 본문: `{"price": <정수 ≥ 1>}`
- 200: 갱신된 등급 객체.
- 검사 순서: 404 `{"detail": "concert not found"}` → 404 `{"detail": "grade not found"}`(그 회차에 없는 등급, 예: 회차 1의 `VIP`). 422: `price` 누락·0 이하·정수 아님(`true`, `"100"`, `1.5` 포함). 422와 404의 순서는 테스트하지 않는다.
- 다른 회차의 같은 이름 등급 가격에는 영향이 없다(회차 2의 R을 바꿔도 회차 1의 R은 그대로).

### `GET /users/{user_id}/orders`
- 쿼리: `status` 선택. `CONFIRMED` 또는 `CANCELLED`면 그 상태만, 없으면 전부. 그 외 값은 422.
- 200: `{"user_id": "u1", "orders": [주문 객체, ...]}` — **결제 승인 순서의 역순(최신 먼저)**. 취소해도 주문의 위치는 바뀌지 않는다(상태만 바뀜).
- 포함하지 않는 것: 결제 거절(402), 결제 없는 `confirm` 예약, 시드 `A5`. 그래서 `GET /users/{user_id}/reservations`(confirm 포함, 취소 제외)와 내용이 다를 수 있다.
- 처음 보는 user_id도 200 + 빈 목록.

## 동시성 요구사항
- 가격 변경, 결제(가격 읽기 포함), 등급 객체의 `available_count` 계산은 기존 store 락 하나 안에서 원자적이어야 한다.
- 검증 예 1: 회차 2에서 세 사용자가 `R1`·`R2`·`R3`을 선점한 뒤, 세 결제와 R 가격 변경(70000 → 90000)을 동시에 → 각 결제 `amount`는 70000 또는 90000 중 하나, 각 주문 `amount`가 그 예약과 일치, 끝난 뒤 R 가격 90000. 반복 라운드로 확인.
- 검증 예 2: 같은 등급에 서로 다른 가격으로 PUT 20개를 동시에 → 전부 200, 최종 가격은 보낸 값 중 하나이고 `GET /concerts/{id}`와 `seat-prices`가 같은 값을 보인다.
- 검증 예 3: 회차 2의 `V1`에 서로 다른 user_id 20개로 동시에 hold → 200은 정확히 1개, VIP `available_count`는 정확히 1 줄어든다.

## 완료 기준
- `tests/test_slice05_grades_pricing_orders.py`(새 파일)가 위 계약 전부를 다룬다: 시드(공연·회차·등급·좌석 가격, 회차 2 좌석 목록), 회차 2에서 기존 API 동작, `available_count`(선점·만료·확정·취소 반영), 결제 금액이 회차·등급 가격을 따름, 가격 변경(200·404 두 사유·422·회차 간 독립·결제 전 선점 좌석은 새 가격·결제 후 금액·환불액 불변), 주문 내역(필드, 최신 먼저, 취소 후 위치 유지, status 필터·422, 거절·confirm·A5 제외, 빈 목록), 동시성 3종.
- 슬라이스 1–4 테스트 파일은 건드리지 않는다.
- RED: 구현 없이 실행하면 새 테스트의 실패 이유가 '미구현'(새 엔드포인트 404/405, 회차 2 `concert not found`)이어야 하고, 슬라이스 1–4(259개)는 통과 상태여야 한다.
- GREEN: server가 `backend/`만 바꿔 전부 통과, `python3 scripts/verify_tests.py check` OK.
- review 지적 사항 해결 후 결과를 이 문서에 기록하고 통합.

## 계약 보충 (RED 단계에서 확정한 해석)
test가 문서에 명시되지 않은 부분을 아래처럼 해석했고 lead가 계약과 일치한다고 승인했다. 테스트가 이를 단언한다.
1. `status` 쿼리는 대소문자를 구분한다: `confirmed`, `PAID`, `REFUNDED`, `CONFIRMED,CANCELLED`는 422.
2. 필터 결과가 비면 200 + 빈 목록.
3. 가격 변경 422 대상: 0·음수·`true`/`false`·`"100"`·`1.5`·`null`·배열·객체·누락·본문 없음. 404(두 사유)일 때는 어떤 가격도 바뀌지 않는다.
4. 같은 값으로 가격을 바꿔도 200이고, 응답 등급 객체의 `available_count`는 그 시점 값이다.
5. 취소 후 같은 좌석을 다시 결제하면 새 주문이 맨 위에 추가되고 옛 주문(`CANCELLED`)은 그대로 남는다(가격이 바뀌었으면 새 가격).
6. 회차별 대기열·게이트는 독립이다(회차 2 결제가 회차 1 대기열에 영향 없음).
7. 회차 2에서 `A1`, 회차 1에서 `V1`을 hold하면 404 `seat not found`.
8. 만료된 선점으로 결제 시도(409)하면 주문이 생기지 않는다.

## 결과 (2026-12-07 완료)

| 단계 | 커밋 | 내용 |
|---|---|---|
| 설계 | `c857241` | 이 문서(API 계약) |
| RED | `e6815b4` | test `tests/test_slice05_grades_pricing_orders.py` 94개. 92개가 새 엔드포인트 404/405, 회차 2 `concert not found`로 실패 → 미구현 확인. 통과 2개는 의도된 회차 1 하위 호환 가드(`test_concert_1_seat_list_unchanged`, `test_payment_amount_concert_1_still_50000`). 슬라이스 1–4는 259 passed 유지. 해시 기록 |
| GREEN | `54016ee` | server `backend/app/main.py`: 시드를 `SEED_CONCERTS`(회차별 시작 시각·등급 가격·좌석 등급)로 일반화, 결제 금액 = 승인 순간의 (회차, 등급) 가격, 주문 기록 `_orders`(예약 객체 참조 + 결제 시점 등급), 공연·회차 상세·좌석 가격·가격 변경·주문 내역(최신 먼저, `status` 필터) 엔드포인트. 전부 기존 store 락 하나 |
| 리뷰·최종 검증 | (이 커밋) | 아래 |

- review(dev-review): 지적 없음(must-fix·nit 0). 결제 시 금액·등급 스냅샷, 가격 변경·결제·`available_count`가 같은 락 안인지, 하위 호환 형태, 주문 정렬·필터·제외 규칙, 동시성 테스트의 barrier 경합을 확인함. `get_show`가 락 없이 읽는 것은 회차 목록이 시드 이후 바뀌지 않아 현재 문제없음으로 판단 — **회차를 만드는 API가 생기면(슬라이스 7) 락 안으로 옮겨야 한다.** 리뷰로 바뀐 파일 없음.
- lead 최종 검증: `.venv/bin/python -m pytest -q tests` → 353 passed (슬라이스 1–4 259 + 슬라이스 5 94), `python3 scripts/verify_tests.py check` → OK (보호 파일 6개 일치).
- 알려진 한계(이번 범위에서 수용): 가격 변경에 권한 검사가 없다. 공연은 하나(`show_id` 1)로 고정이다. 할인은 없다.
- 알려진 경고: starlette TestClient의 httpx 관련 폐기 경고 1건(기능 무관).
- 다음: 슬라이스 6(할인 쿠폰·프로모션 코드, 결제 금액 검증), 슬라이스 7(관리자 공연·회차 생성, 좌석 오픈 제어, 매출·예매 통계).

## 커밋 단위 (필수, 4개)
1. 설계: 이 문서 — `docs: add slice 5 seat grades, pricing policy and order history API contract`
2. RED: 테스트 파일 + `scripts/test-hashes.json` — `test: ... (RED)`
3. GREEN: `backend/`만 — `feat: ... (GREEN)`
4. 리뷰·최종 검증: 이 문서의 결과 절 — `docs: record slice 5 review result and final verification`

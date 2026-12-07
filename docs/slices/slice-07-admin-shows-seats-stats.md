# 슬라이스 7: 관리자용 공연·회차 생성, 좌석 오픈 상태 제어, 매출·예매 통계 (API 계약)

목표: 관리자가 새 공연과 회차(등급·가격·좌석 배치 포함)를 만들고, 회차 판매와 개별 좌석의 오픈 여부를 제어하며,
회차·공연 단위로 예매 현황과 매출(할인·환불 반영)을 조회할 수 있게 한다. 여전히 FastAPI + 메모리 저장소만 쓴다.
사용자 계정·역할 관리(관리자는 고정 토큰 하나), 공연·회차 수정·삭제, 좌석 등급 변경, 기간별(일자별) 통계, PostgreSQL·Redis는 **범위 밖**이다.

## 실행 환경
슬라이스 1–6과 같다. 저장소 루트에서 `.venv/bin/python -m pytest -q tests`.

## 하위 호환 (필수)
- 슬라이스 1–6 테스트는 **수정 없이** 계속 통과해야 한다.
- 기존 응답 모양(좌석·예약·주문·등급·쿠폰·견적·결제 내역 객체, `GET /shows/{id}`, `GET /concerts/{id}`)은 그대로다. **필드를 추가하지 않는다.** 판매 상태·좌석 오픈 여부는 아래 관리자 API로만 보인다.
- 시드 회차 1·2는 판매 `OPEN`, 모든 좌석 오픈 상태로 시작한다 → 기존 동작 그대로.
- 슬라이스 5의 `PUT /concerts/{id}/grades/{grade}/price`는 지금처럼 토큰 없이 동작한다(하위 호환. 관리자 전용으로 옮기는 것은 범위 밖).

## 모듈 계약
- `create_app(clock=None, hold_ttl_seconds=300, admit_limit=None, admin_token="admin-token") -> FastAPI`
  - `admin_token`: 관리자 API가 요구하는 토큰(키워드 인자, 기본값 `"admin-token"`).

## 관리자 인증
- 모든 `/admin/...` 요청은 헤더 `X-Admin-Token: <admin_token>`이 필요하다.
- 헤더가 없거나 값이 다르면 **401** `{"detail": "admin token required"}`. 이 검사가 **가장 먼저**다(404·422보다 앞, 본문이 잘못돼도 401).
  - 구현 노트: FastAPI 본문 검증(422)보다 먼저 401이 나와야 하므로 의존성·미들웨어 등으로 처리한다.

## 판매 상태와 좌석 오픈 (공개 API에 미치는 영향)
- 회차 `sales_status`: `"OPEN" | "CLOSED"`. 시드 회차는 `OPEN`, 관리자가 새로 만든 회차는 **`CLOSED`로 시작**한다.
- 좌석 `open`: `true | false`. 모든 좌석은 `true`로 시작한다.
- `POST .../seats/{seat_id}/hold` 검사 순서(확장): 404(공연 → 좌석) → **403 `{"detail": "sales closed"}`**(회차가 CLOSED) → 403 `user not admitted`(게이트, 슬라이스 3) → **409 `{"detail": "seat not open"}`**(좌석 `open: false`) → 409 `seat not available`.
- 판매를 닫아도 이미 HELD인 좌석의 confirm·release·payments, 확정 예약의 취소, 대기열·조회 API는 그대로 동작한다(새 선점만 막는다).
- 닫힌 좌석은 `GET .../seats`·`seat-prices`에 그대로 나온다(`status`는 `AVAILABLE`). 등급 객체의 `available_count`에서는 **빠지고**(`AVAILABLE`이면서 `open`인 좌석만 셈) `seat_count`에는 포함된다.
- 공연 상세(`GET /shows/{id}`)는 판매 상태와 무관하게 모든 회차를 보인다.

## 객체

### 관리자 좌석 객체
```json
{"seat_id": "R1", "grade": "R", "price": 70000, "status": "AVAILABLE", "held_by": null, "open": true}
```
- `status`·`held_by`는 공개 좌석 객체와 같은 규칙(만료 반영).

### 회차 통계 객체
```json
{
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
  "by_grade": [
    {"grade": "VIP", "seat_count": 2, "reserved_count": 1, "paid_count": 1, "net_sales": 105000},
    {"grade": "R", "seat_count": 3, "reserved_count": 0, "paid_count": 0, "net_sales": 0}
  ]
}
```
- 좌석 수(조회 시점, 만료 반영):
  - `seat_count` 전체, `open_count` 오픈 좌석 수.
  - `available_count`: `AVAILABLE`이면서 오픈. `held_count`: `HELD`. `reserved_count`: `RESERVED`(결제·confirm·시드 `A5` 모두 포함).
  - 닫힌 `AVAILABLE` 좌석은 `available_count`에 들어가지 않는다.
- 결제(슬라이스 4 `payments` 201로 만든 예약만. confirm·시드 `A5`는 매출 없음):
  - `paid_count`: 지금 `CONFIRMED`인 결제 예약 수. `cancelled_count`: `CANCELLED`인 결제 예약 수.
  - `gross_sales`: 모든 성공 결제 `amount` 합(나중에 취소된 것 포함). `refunded_amount`: 취소된 결제 `amount` 합. `net_sales = gross_sales - refunded_amount`.
  - `discount_total`: 지금 `CONFIRMED`인 결제의 할인액(슬라이스 6 결제 내역의 `discount`) 합.
- `by_grade`: 회차의 등급 순서. 좌석 수는 좌석의 등급, 결제 수·매출은 **결제 시점 등급** 기준. `net_sales`는 그 등급 결제의 (`CONFIRMED` 금액 합).
- 금액은 모두 정수(원).

### 공연 통계 객체
```json
{"show_id": 1, "title": "Winter Concert", "paid_count": 3, "cancelled_count": 1, "net_sales": 165000,
 "concerts": [{"concert_id": 1, "starts_at": "...", "paid_count": 2, "net_sales": 95000}, ...]}
```
- `concerts`는 `starts_at` 오름차순, 합계는 회차 값의 합.

## API (모두 `X-Admin-Token` 필요)

### `POST /admin/shows`
- 본문: `{"title": "<비어 있지 않은 문자열>"}`
- 201: `{"show_id": <새 정수>, "title": "...", "concerts": []}` — `GET /shows/{show_id}`와 같은 모양. `show_id`는 2부터 1씩 증가.
- 422: `title` 규칙 위반.

### `POST /admin/shows/{show_id}/concerts`
- 본문:
  ```json
  {"starts_at": "2027-02-01T19:00:00+09:00",
   "grades": [{"grade": "S", "price": 90000}, {"grade": "A", "price": 60000}],
   "seats": [{"seat_id": "S1", "grade": "S"}, {"seat_id": "A1", "grade": "A"}]}
  ```
  - `starts_at`: 시간대 오프셋이 있는 ISO 8601 문자열(`datetime.fromisoformat`이 읽고 `tzinfo`가 있어야 함). 응답에는 **받은 문자열 그대로** 쓴다.
  - `grades`: 1개 이상, `grade`는 비어 있지 않은 문자열·중복 없음, `price`는 정수 ≥ 1.
  - `seats`: 1개 이상, `seat_id`는 비어 있지 않은 문자열·중복 없음, `grade`는 `grades`에 있는 등급.
- 검사 순서: 401 → 404 `{"detail": "show not found"}` → 422.
- 201: 새 회차의 `GET /concerts/{concert_id}` 응답과 같은 객체. 좌석이 모두 `AVAILABLE`·오픈이므로 각 등급의 `available_count`는 `seat_count`와 같다(**판매 상태는 `available_count`에 영향이 없다**).
  - `concert_id`는 3부터 1씩 증가(시드 1·2 다음).
  - 좌석 순서·등급 순서는 본문 순서. 모든 좌석 `AVAILABLE`, `open: true`. 판매는 `CLOSED`.
- 만든 뒤에는 기존 공개 API 전부(좌석 목록·가격·가격 변경·대기열·hold·결제·쿠폰·주문)가 이 회차에서도 동작한다. 주문 객체의 `show_id`·`title`은 그 회차가 속한 공연 값이다. `GET /shows/{show_id}`에 `starts_at` 오름차순으로 나온다(같으면 `concert_id` 오름차순).

### `PUT /admin/concerts/{concert_id}/sales`
- 본문: `{"status": "OPEN" | "CLOSED"}`(그 외 422)
- 200: `{"concert_id": 3, "sales_status": "OPEN"}`. 같은 값으로 바꿔도 200.
- 404: `{"detail": "concert not found"}`

### `GET /admin/concerts/{concert_id}/seats`
- 200: `{"concert_id": 2, "sales_status": "OPEN", "seats": [관리자 좌석 객체, ...]}` — 좌석 순서는 공개 목록과 같다.
- 404: `concert not found`

### `PUT /admin/concerts/{concert_id}/seats/{seat_id}/open`
- 본문: `{"open": true | false}`(엄격한 불리언. `1`, `"true"`는 422)
- 검사 순서: 401 → 404(공연 → 좌석) → 422 → 409.
- 닫기(`false`)는 좌석이 (만료 반영 후) `AVAILABLE`일 때만 → 아니면 409 `{"detail": "seat not available"}`. 이미 닫힌 좌석을 다시 닫으면 200.
- 열기(`true`)는 항상 200.
- 200: 갱신된 관리자 좌석 객체.

### `GET /admin/concerts/{concert_id}/stats`
- 200: 회차 통계 객체. 404: `concert not found`.

### `GET /admin/shows/{show_id}/stats`
- 200: 공연 통계 객체. 404: `show not found`.

## 동시성 요구사항
- 회차·공연 생성, 판매 상태·좌석 오픈 변경, 통계 계산은 기존 store 락 하나 안에서 원자적이어야 한다. 공연·회차 목록 읽기(`GET /shows/{id}`)도 락 안에서 한다(슬라이스 5 리뷰 메모).
- 검증 예 1: 회차 2 `R1`에 대해 좌석 닫기와 서로 다른 사용자 20명의 hold를 동시에 → (닫기 200, hold 전부 409 `seat not open`) 또는 (hold 정확히 1개 200, 닫기 409 `seat not available`, 나머지 hold 409) 둘 중 하나. 반복 라운드.
- 검증 예 2: 같은 공연에 회차 생성 20개를 동시에 → 전부 201, `concert_id`가 서로 다르고 연속, `GET /shows/{id}`에 20개 모두.
- 검증 예 3: 여러 사용자의 결제·취소가 동시에 진행되는 동안/후 통계가 일관된다: 끝난 뒤 `net_sales` == 사용자들 `orders` 중 `CONFIRMED` `amount` 합, `paid_count + cancelled_count` == 성공 결제 수, `available_count + held_count + reserved_count + 닫힌 AVAILABLE 수` == `seat_count`.

## 완료 기준
- `tests/test_slice07_admin_shows_seats_stats.py`(새 파일)가 위 계약 전부를 다룬다: 인증(헤더 없음·틀림 → 401, 본문이 잘못돼도 401 먼저, 모든 관리자 엔드포인트), 공연 생성(201·id 증가·422), 회차 생성(201·검사 순서·422 사유별·starts_at 원문 유지·정렬·새 회차에서 공개 API 동작·주문의 show_id/title), 판매 상태(CLOSED면 hold 403·검사 순서·닫아도 기존 선점 결제/취소 가능·다시 열기), 좌석 오픈(닫기·열기·409·422·hold 409 `seat not open`·available_count 반영·공개 좌석 목록 불변), 관리자 좌석 목록, 회차 통계(좌석 수·결제·취소·할인·등급별·confirm/A5 매출 제외·가격 변경 후에도 결제 시점 금액), 공연 통계(합계·정렬·404), 기존 `admin_token` 기본값 동작, 동시성 3종.
- 슬라이스 1–6 테스트 파일은 건드리지 않는다.
- RED: 새 테스트의 실패 이유가 '미구현'(`/admin` 엔드포인트 404/405, `create_app`이 `admin_token`을 모름 → `TypeError` 등)이어야 하고, 슬라이스 1–6은 통과 상태여야 한다.
- GREEN: server가 `backend/`만 바꿔 전부 통과, `python3 scripts/verify_tests.py check` OK.
- review 지적 사항 해결 후 결과를 이 문서에 기록하고 통합.

## 계약 보충 (RED 단계에서 확정한 해석)
test가 문서에 명시되지 않은 부분을 아래처럼 해석했고 lead가 계약과 일치한다고 승인했다. 테스트가 이를 단언한다.
1. 실패한 생성 요청(401·404·422)은 `show_id`·`concert_id`를 소비하지 않는다(다음 성공 생성이 2/3).
2. 422 사유: 공연 `title` 누락·`""`·숫자·`null`·배열·`true`. 회차 `starts_at` 누락·숫자·`null`·잘못된 문자열·오프셋 없음·날짜만, `grades`·`seats` 누락·빈 배열, 등급명 빈 문자열·비문자열·중복, `price` 0·음수·`true`·`"100"`·`1.5`·누락, `seat_id` 빈 문자열·비문자열·중복, 좌석 `grade` 미등록·누락.
3. `starts_at` 정렬은 같은 오프셋 문자열끼리만 단언한다(오프셋이 다른 문자열의 정렬은 단언하지 않음). 동률은 `concert_id` 오름차순.
4. 좌석이 없는 등급도 허용한다: `seat_count` 0, `available_count` 0.
5. 열기(`open: true`)는 HELD 좌석에도 200이고 좌석 상태는 그대로다.
6. 취소로 `AVAILABLE`이 된 좌석도 닫을 수 있다.
7. 견적(quote)은 닫힌 좌석에도 된다(좌석 상태 무관 규칙 유지).
8. 판매를 닫으면 release로 풀린 좌석의 재선점도 403 `sales closed`. 결제 거절(402)의 선점 해제는 판매가 닫혀도 동작한다.
9. 닫힌 좌석이 있는 회차의 불변식: `available + held + reserved + (seat_count − open_count) = seat_count`(닫힌 좌석은 `AVAILABLE`뿐).
10. `by_grade.net_sales`·`discount_total`은 `CONFIRMED` 결제만, `gross_sales`·`refunded_amount`는 모든 성공 결제 기준(계약 그대로).

## 결과 (2026-12-07 완료)

| 단계 | 커밋 | 내용 |
|---|---|---|
| 설계 | `da25f0c` | 이 문서(API 계약) |
| RED | `6b24415` | test `tests/test_slice07_admin_shows_seats_stats.py` 207개. 204개가 `/admin` 엔드포인트 404, `create_app(admin_token=...)` `TypeError`, 새 회차 공개 API 404로 실패 → 미구현 확인. 통과 3개는 의도된 가드(공개 API·슬라이스 5 가격 PUT은 토큰 불필요, 열린 좌석 hold 충돌 메시지 유지, 판매 중 게이트 403 메시지 유지). 슬라이스 1–6은 485 passed 유지. 해시 기록 |
| GREEN | `babd2f4` | server `backend/app/main.py`: `create_app(admin_token="admin-token")`, `/admin` 경로에서 라우팅·본문 검증 전에 401을 내는 HTTP 미들웨어, 하드코딩된 공연을 공연 저장소로 일반화(`_shows`·`_concert_show`, 주문·회차 상세가 소속 공연 값), 공연·회차 생성(새 회차 `CLOSED`), 판매 상태·좌석 오픈(`_closed_seats`)을 hold에 반영(403 `sales closed`, 409 `seat not open`), 관리자 좌석 목록, 결제 스냅샷 기반 회차·공연 통계. `get_show`를 락 안으로(슬라이스 5 메모 해소) |
| 리뷰 반영·최종 검증 | (이 커밋) | 아래 |

- review(dev-review): must-fix 0, nit 1.
  - nit: `show_stats`가 회차마다 `_concert_stats`를 두 번 계산(회차당 O(좌석+결제) 스캔 중복). **처리: server가 첫 계산 결과를 재사용하도록 수정(이 커밋에 포함, `backend/app/main.py` `show_stats`). 응답 모양·값 불변, 692 passed.**
  - 그 외 확인: 7개 관리자 엔드포인트의 인증이 라우팅·본문 검증보다 먼저인지. 무인증 경로 변형(`/%61dmin/shows`, `/admin%2Fshows`, `/admin%2fshows`, `//admin/shows`, `/admin//shows`, `/ADMIN/shows`, `/admin/shows/`)을 직접 시도해 모두 401 또는 404이고 생성이 일어나지 않음(다음 `show_id`는 여전히 2). hold 검사 순서, 판매 닫힘이 새 선점만 막음, 좌석 오픈 검사·집계, 락 안의 생성, 통계 계산, barrier 기반 동시성 테스트. 관리자 본문 422의 `detail`이 `"invalid request"`인 것은 계약이 본문을 정하지 않아 수용.
- lead 최종 검증: `.venv/bin/python -m pytest -q tests` → 692 passed (슬라이스 1–6 485 + 슬라이스 7 207), `python3 scripts/verify_tests.py check` → OK (보호 파일 8개 일치).
- 알려진 한계(이번 범위에서 수용): 관리자는 고정 토큰 하나(계정·역할 없음). 슬라이스 5의 가격 변경은 하위 호환 때문에 여전히 토큰 없이 열려 있다. 공연·회차 수정·삭제 없음. 통계는 요청마다 전체 결제를 훑는다(O(결제 수)).
- 알려진 경고: starlette TestClient의 httpx 관련 폐기 경고 1건(기능 무관).
- 다음 슬라이스 후보: 가격 변경을 관리자 API로 이전(공개 경로 폐지 여부 결정 필요), PostgreSQL 저장소 전환, Redis 기반 대기열·선점 TTL, 실제 결제 연동(결제 대기 상태·멱등 키).

## 커밋 단위 (필수, 4개)
1. 설계: 이 문서 — `docs: add slice 7 admin show/concert management, seat open control and sales stats API contract`
2. RED: 테스트 파일 + `scripts/test-hashes.json` — `test: ... (RED)`
3. GREEN: `backend/`만 — `feat: ... (GREEN)`
4. 리뷰·최종 검증: 이 문서의 결과 절 — `docs: record slice 7 review result and final verification`

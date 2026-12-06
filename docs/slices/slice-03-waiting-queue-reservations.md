# 슬라이스 3: 대기열 기반 입장(좌석 선점 자격)·예약 조회 (API 계약)

목표: 인기 공연에 사용자가 몰릴 때 대기열로 동시에 좌석을 고를 수 있는 인원을 제한하고(입장 = ADMITTED),
사용자가 자신이 확정한 예약을 조회할 수 있게 한다. 여전히 FastAPI + 메모리 저장소만 쓴다.
결제, PostgreSQL·Redis, 대기열 입장 시간 제한(입장 후 TTL)은 **범위 밖**이다.

## 실행 환경
슬라이스 1·2와 같다. 저장소 루트에서 `.venv/bin/python -m pytest -q tests`.

## 하위 호환 (필수)
- 슬라이스 1·2 테스트는 **수정 없이** 계속 통과해야 한다.
- 좌석 객체 모양은 그대로 `{"seat_id", "status", "held_by"}`.
- `create_app()`과 `create_app(clock=..., hold_ttl_seconds=...)`는 지금처럼 동작한다. **대기열 제한은 켤 때만** 적용된다.

## 모듈 계약
- `create_app(clock=None, hold_ttl_seconds=300, admit_limit=None) -> FastAPI` (키워드 인자)
  - `admit_limit=None`: 대기열 **게이트 꺼짐**. 대기열 API는 동작하지만 hold는 대기열과 무관하게 슬라이스 2처럼 동작한다(입장 제한 없음 → 참가자는 모두 즉시 ADMITTED).
  - `admit_limit=N`(정수 ≥ 1): 공연별로 동시에 ADMITTED일 수 있는 사용자 수가 최대 N. 게이트 켜짐.

## 대기열 항목 객체
```json
{"concert_id": 1, "user_id": "u1", "status": "WAITING", "position": 3}
```
- `status`: `"ADMITTED" | "WAITING"`
- `position`: WAITING이면 대기 중인 사람들 사이에서 1부터 시작하는 순번(앞에 기다리는 사람 수 + 1), ADMITTED이면 `null`.
- 대기열은 공연별 FIFO. 참가 순서대로 ADMITTED 자리가 채워지고, 자리가 나면 가장 앞의 WAITING이 ADMITTED로 승격된다.

## API

### `POST /concerts/{concert_id}/queue`
- 요청 본문: `{"user_id": "<비어 있지 않은 문자열>"}`
- 200: 대기열 항목 객체. ADMITTED 자리가 남아 있으면(또는 `admit_limit=None`) `ADMITTED`, 아니면 맨 뒤에 `WAITING`.
- **멱등**: 이미 대기열에 있는 사용자가 다시 참가하면 새 항목을 만들지 않고 현재 항목을 200으로 돌려준다(순번 유지).
- 404: `{"detail": "concert not found"}`
- 422: `user_id` 누락·빈 문자열·문자열 아님

### `GET /concerts/{concert_id}/queue/{user_id}`
- 200: 그 사용자의 현재 대기열 항목 객체(순번은 조회 시점 기준).
- 404: `{"detail": "concert not found"}` / `{"detail": "not in queue"}`

### `DELETE /concerts/{concert_id}/queue/{user_id}`
- 대기열에서 나간다(ADMITTED든 WAITING이든).
- 204: 본문 없음. ADMITTED가 나갔으면 가장 앞의 WAITING이 즉시 ADMITTED로 승격된다. 뒤 사람들의 순번은 당겨진다.
- 404: `{"detail": "concert not found"}` / `{"detail": "not in queue"}`
- 나가도 그 사용자의 기존 HELD 좌석은 그대로 둔다(TTL·release 규칙을 따름).

### 게이트(`admit_limit`이 정수일 때만)
- `POST .../seats/{seat_id}/hold`: user_id가 그 공연 대기열에서 **ADMITTED가 아니면** 403 `{"detail": "user not admitted"}`.
  - 검사 순서: 404(공연 → 좌석) → 403(입장 여부) → 409(좌석 상태).
- confirm·release에는 게이트를 적용하지 않는다(선점자 본인 검사로 충분).
- confirm이 200이면 그 사용자는 해당 공연 대기열에서 **자동으로 나간다**(예약 완료) → 다음 WAITING 승격. 게이트가 꺼져 있어도 대기열에 있었다면 나간다.

### `GET /users/{user_id}/reservations`
- 200: `{"user_id": "u1", "reservations": [{"concert_id": 1, "seat_id": "A2"}, ...]}` — confirm 성공 순서. 없으면 빈 목록.
- 시드에서 RESERVED인 `A5`는 누구의 예약도 아니다(목록에 나오지 않음).
- 사용자 존재 여부는 따로 없다: 처음 보는 user_id도 200 + 빈 목록.

## 동시성 요구사항
- 대기열 참가·나가기·승격·confirm에 따른 자동 퇴장과 hold의 입장 검사는 하나의 락 안에서 원자적이어야 한다
  (슬라이스 1·2와 같은 락을 쓰는 것을 권장 — hold의 입장 검사와 좌석 변경 사이에 끼어들기가 없어야 함).
- 검증 예 1: `admit_limit=3`, 서로 다른 user_id 20개가 동시에 참가 → ADMITTED 정확히 3명, WAITING 17명의 순번이 정확히 {1..17}(중복·누락 없음).
- 검증 예 2: 같은 user_id로 20번 동시 참가 → 항목 1개(이후 다른 사용자의 참가 순번이 이를 반영).
- 검증 예 3: `admit_limit=1`, ADMITTED 사용자의 DELETE와 confirm을 각각 여러 번 동시에 해도 승격은 한 번만 일어나 ADMITTED가 1명을 넘지 않는다.

## 완료 기준
- `tests/test_slice03_waiting_queue_reservations.py`(새 파일)가 위 계약 전부를 다룬다: 참가(ADMITTED/WAITING, 멱등, 404, 422), 조회(순번 계산, 404 두 사유), 나가기(204, 승격, 순번 당김, 404), 게이트(403·검사 순서·게이트 꺼짐 시 무제한), confirm 시 자동 퇴장·승격, 예약 조회(순서, 빈 목록, A5 제외), 동시성 3종, 기존 인자 호환.
- 슬라이스 1·2 테스트 파일은 건드리지 않는다.
- RED: 구현 없이 실행하면 실패 이유가 '미구현'(`TypeError: ... 'admit_limit'`, 대기열·예약 엔드포인트 404/405)이어야 하고, 슬라이스 1·2(75개)는 통과 상태여야 한다.
- GREEN: server가 `backend/`만 바꿔 전부 통과, `python3 scripts/verify_tests.py check` OK.
- review 지적 사항 해결 후 결과를 이 문서에 기록하고 통합.

## 계약 보충 (RED 단계에서 확정한 해석)
test가 문서에 명시되지 않은 부분을 아래처럼 해석했고 lead가 계약과 일치한다고 승인했다. 테스트가 이를 단언한다.
1. 대기열에서 나간 사용자가 다시 참가하면 맨 뒤(FIFO)로 간다.
2. 게이트가 켜져 있을 때 confirm으로 자동 퇴장한 사용자의 hold는 403이며, 재참가해 ADMITTED가 되면 다시 가능하다.
3. ADMITTED 사용자의 DELETE와 confirm이 동시에 와도 승격은 한 번만 일어난다(confirm이 먼저 퇴장시키면 DELETE는 404).
4. 이미 대기열에 없는 사용자의 confirm은 게이트 미적용이라 200일 수 있고, 이때 추가 승격은 없다.

## 결과 (2026-12-07 완료)

| 단계 | 커밋 | 내용 |
|---|---|---|
| 설계 | `4143349` | 이 문서(API 계약) |
| RED | `126df87` | test `tests/test_slice03_waiting_queue_reservations.py` 77개. 76개가 `TypeError: create_app() got an unexpected keyword argument 'admit_limit'` / 엔드포인트 404로 실패 → 미구현 확인. 통과 1개는 의도된 하위 호환 가드(`test_gate_off_default_create_app_hold_works_without_queue`). 슬라이스 1·2는 75 passed 유지. 해시 기록 |
| GREEN | `c0b2746` | server `backend/app/main.py`: 공연별 FIFO 리스트에서 앞 `admit_limit`명을 ADMITTED로 계산(승격이 암묵적이라 이중 승격 불가), hold 게이트 404→403→409, confirm 시 예약 기록 + 대기열 퇴장, 전부 기존 store 락 하나 |
| 리뷰·최종 검증 | (이 커밋) | 아래 |

- review(dev-review): 지적 없음(must-fix·nit 0). 순번·승격이 FIFO 순서에서 유도되는지, 입장 검사·대기열 변경·좌석 변경이 같은 락인지, 게이트 검사 순서, 게이트 꺼짐·무인자 `create_app()` 호환, 테스트의 동시성 검증력을 확인함. 리뷰로 바뀐 파일 없음.
- lead 최종 검증: `.venv/bin/python -m pytest -q tests` → 152 passed (슬라이스 1·2 75 + 슬라이스 3 77), `python3 scripts/verify_tests.py check` → OK (보호 파일 4개 일치).
- 알려진 한계(이번 범위에서 수용): 순번 계산·퇴장이 리스트 선형 탐색(O(n))이라 대기열이 매우 길면 느려진다. 저장소를 Redis(정렬 집합 등)로 옮기는 슬라이스에서 다룬다. 입장 후 시간 제한도 범위 밖.
- 알려진 경고: starlette TestClient의 httpx 관련 폐기 경고 1건(기능 무관).
- 다음 슬라이스 후보: 결제 대기·확정(결제 실패 시 선점 해제), PostgreSQL 저장소 전환, Redis 기반 대기열·선점 TTL, 입장 후 시간 제한.

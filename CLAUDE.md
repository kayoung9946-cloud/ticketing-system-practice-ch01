








# 팀 작업 규칙 (tkt)

## 폴더 소유
- **test** (`dev-test`): `tests/`, `e2e/` — 테스트만 작성·실행하고 제품 코드는 고치지 않는다.
- **server** (`dev-server`): `backend/` — 제품 구현. 테스트 파일은 고치지 않는다.
- **lead** (`dev-lead`): `docs/`, `scripts/`, 루트 설정(`CLAUDE.md`, `AGENTS.md`, `.claude/`, `.gitignore` 등).
- **review** (`dev-review`): 읽기 전용. 발견 사항은 파일 위치·근거와 함께 lead에게 보낸다.
- 남의 폴더를 고쳐야 하면 직접 고치지 말고 lead에게 큐(`rig queue create`)로 요청한다.

## 작업 순서: 테스트 먼저(RED) → 구현(GREEN)
1. lead가 요구사항·API 계약을 정해 test와 server에 같은 내용으로 배정한다.
2. test가 실패하는 테스트를 쓰고 RED(실패 이유가 '미구현'인지)를 lead에게 보고한다.
3. lead가 RED를 확인하고 `python3 scripts/verify_tests.py record`로 테스트 해시를 기록한다.
4. server가 테스트를 고치지 않고 `backend/`만 바꿔 GREEN을 만든다. 테스트가 틀렸다고 보면 lead에게 알린다.
5. lead가 테스트 실행 결과와 `python3 scripts/verify_tests.py check` 통과를 확인한 뒤 review에 맡기고, 지적 사항을 해결한 다음 통합한다.

## 보호 장치
- `.claude/settings.json`의 훅(`scripts/hooks/guard_server_tests.py`)이 server 자리의 Edit·Write로 `tests/`·`e2e/`를 고치는 것을 막는다.
- 훅은 대표 실수를 막는 장치일 뿐 셸 명령 등으로 우회될 수 있다. **최종 확인은 `scripts/verify_tests.py check`로 한다.**

# macOS(Apple Silicon) 환경에서 OpenRig 기반 멀티 에이전트 실습 구축 및 트러블슈팅 보고서

## 1. 실습 환경 개요
- **OS / 하드웨어:** macOS (Apple Silicon)
- **사용 도구:** OpenRig (`http://127.0.0.1:7433`), `tmux`, Claude Code CLI, Codex CLI, Python (`pytest`, FastAPI)
- **대상 프로젝트:** `ticketing-system-practice-ch01` (4-노드 멀티 에이전트 기반 TDD 티켓팅 백엔드 개발)

## 2. 발생한 환경 이슈 및 해결 내역
1. **`tmux` 세션 의존성 누락:** `rig up` 실행 시 에이전트 세션 생성 실패 -> `brew install tmux` 설치 후 데몬 재연동
2. **`rig.yaml` 경로 플레이스홀더 미치환 (`HTTP 400`):** `./rigs/tkt/rig.yaml` 내 `NPM_ROOT` 플레이스홀더 미치환 -> `npm root -g` 경로 조회 후 `sed`로 일괄 치환
3. **CLI 보안 정책 및 인증 오류 (`HTTP 500`):** `claude-code` `allow-scripts` 정책 제한 및 `codex` 세션 토큰 미인증 -> 보안 정책 허용 및 개별 CLI 로그인 인증 완료
4. **`Bypass Permissions` 초기 프롬프트 대기 (`ATTN`):** 최초 실행 시 사용자 수락 대기 -> `tmux attach -t <seat>` 접속 후 `Yes, I accept` 승인 및 `rig seat continue` 실행

## 3. 검증 및 실행 결과
- 4개 에이전트 노드(`dev-lead`, `dev-server`, `dev-test`, `dev-review`) 정상 가동 확인
- **슬라이스 1(좌석 조회 및 선점 API) 완주:** `backend/app/main.py` 구현(`threading.Lock` 동시성 제어), `pytest` 21개 통과, 해시 무결성 검증 및 독립 코드 리뷰 완료 (`docs/slices/slice-01-seat-hold.md`)

# ticketing-system-practice

콘서트 좌석 예매 시스템을 AI 에이전트 팀(Claude Code + OpenRig + Herdr)과 함께 만들며 백엔드 시스템 설계를 배우는 실습 저장소예요.

- 서버: Python FastAPI · PostgreSQL · Redis

---

## 실행 및 환경 구축 트러블슈팅 요약 (macOS Apple Silicon)

- **슬라이스 1 완료:** 좌석 조회 및 선점 API 구현 (`backend/app/main.py`, `threading.Lock` 동시성 제어), `pytest` 21개 통과 및 코드 리뷰 완료 (`docs/slices/slice-01-seat-hold.md`)
- **트러블슈팅 요약:**
  1. `brew install tmux` 설치
  2. `./rigs/tkt/rig.yaml` 내 `NPM_ROOT` 플레이스홀더를 `npm root -g` 실제 경로로 치환
  3. `tmux attach -t <seat>` 접속 후 `Bypass Permissions` 경고 수락 및 `rig seat continue` 실행

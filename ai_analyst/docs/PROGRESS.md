# 포트폴리오 문서 패키지: 진행 기록

## 최종 요약 (2026-11-13, 6개 파일 모두 완료)

코드, 테스트, DESIGN.md, CLAUDE.md, eval_notes.md 는 수정하지 않았다 (`git status --short` 에 `M README.md` 와 `?? docs/` 만 나온다).
OpenAI 호출 0회, DB 접속 0회, 네트워크 0회, 설치 없음, `.env` 열람 없음, 커밋 없음. 작업 뒤 `python -m pytest -q`: 1308 passed.

### (1) 만든 파일
1. `docs/CLAIMS_CHECK.md` (신규)
2. `README.md` (개편)
3. `docs/ARCHITECTURE.md` (신규)
4. `docs/KEY_CODE.md` (신규)
5. `docs/INCIDENTS.md` (신규)
6. `docs/INTERVIEW_PREP.md` (신규)
7. `docs/PROGRESS.md` (이 파일)
- 의도하지 않게 생긴 파일: `docs/_q.tmp` (아래 (4)의 1번).

### (2) 각 파일의 분량
| 파일 | 줄 수 | 글자 수 |
|---|---|---|
| docs/CLAIMS_CHECK.md | 167 | 약 14,500 |
| README.md | 180 | 약 7,700 |
| docs/ARCHITECTURE.md | 74 (mermaid 도표 3개) | 약 4,400 |
| docs/KEY_CODE.md | 180 | 약 11,400 |
| docs/INCIDENTS.md | 91 | 약 7,100 |
| docs/INTERVIEW_PREP.md | 144 (질문 15개, 과장 표현 13개) | 약 8,000 |

### (3) CLAIMS_CHECK 의 상태별 개수 (주장 96줄)
| 상태 | 개수 |
|---|---|
| 확인함 (담당자 확인, DESIGN.md 기록 포함) | 85 |
| 추정 | 2 |
| 확인 못 함 | 1 |
| 근거 없음-삭제 | 8 |

"확인함" 85줄 가운데 내가 직접 보지 않고 담당자의 확인에 기댄 것: A6(GitHub 에 올림), A7(사람과 AI 의 역할), D7(계정 권한), F6(Q25, Q35 의 값), G3(9개 질문 통과). 이탈 위험 수치(E3~E12)는 DESIGN.md 에서 옮겼고 다시 계산하지 않았다.

### (4) 담당자가 결정하거나 확인해야 할 것
1. **`docs/_q.tmp` 를 지울 것.** 로그의 질문 문장 10줄을 한글로 읽으려고 내가 잘못 만든 임시 파일이다(행 값 없음). 파일 삭제 금지 규칙이라 지우지 않았다. 커밋에 들어가지 않게 한다.
2. **INTERVIEW_PREP.md 의 "내가 직접 채울 것" 4곳.** 질문 1, 3, 12, 15. 본인의 경험과 판단이라 내가 쓸 수 없었다. 답변 초안 전체도 본인 말로 바꿔야 한다.
3. **사람과 AI 의 역할 표가 사실과 맞는지.** INTERVIEW_PREP.md 맨 위 표와 README 의 "만든 방식에 대해"는 작업 기록과 담당자 진술로 썼다. 틀린 칸이 있으면 고친다.
4. **다른 문서가 낡았다 (이번 범위 밖이라 고치지 않았다).**
   - CLAUDE.md "현재 상태": 테스트 631개, "실제 호출로 돌려 본 적은 없다", "Day 5(평가) 남음"으로 적혀 있다.
   - eval/README.md: "질문이 전부 미검증", "후보 40문항의 정답 SQL 은 DB 에서 실행해 보지 않았다"로 적혀 있다 (지금은 Q25, Q35 확인됨).
   - DESIGN.md 10장: `reasoning_effort="none"` 과 `max_completion_tokens` 가 "미검증"으로 적혀 있다. 로그에는 수정 뒤 도구 호출이 성공한 줄이 있다. 새 문서에는 "받아들여진 것으로 보인다(추정)"로만 썼다.
5. **"실제 모델로 9개 질문 통과"의 기록 위치.** 근거가 담당자 확인과 로컬 로그(git 제외)뿐이다. eval_notes.md 같은 추적되는 파일에 날짜와 질문 목록을 남길지.
6. **모델 이름을 문서에 쓰지 않았다.** 비밀은 아니지만 지시에 없어서 "추론 계열 모델"로만 썼다. 쓸지 여부.
7. **KEY_CODE.md 1번의 문장 확인**: "외부 보안 전문가의 점검이나 실제 모델을 상대로 한 공격 실험은 하지 않았다"고 썼다. 사실과 다르면 고친다.
8. **README 의 "보안 구조 (방어 3겹)" 절을 "안전 설계" 표(6층)로 바꿨다.** DESIGN.md 3장은 여전히 "방어 3겹"이다. 표의 1~3층이 그 3겹이다. 이름을 맞출지.
9. DESIGN.md Day 5 의 산출물 중 아직 없는 것: `eval/report.md`(평가를 실행해야 생긴다), 화면 녹화와 스크린샷.
10. INCIDENTS.md 4번의 예외 이름: 담당자 기록은 TypeError, 테스트 파일 기록은 "튜플 언패킹에서 터짐"(이 경우 보통 ValueError 나 TypeError 다). 둘을 다 적었다. 정확한 이름을 아는 대로 고친다.

### (5) 확인 못 한 것
- mermaid 도표 3개가 VS Code 미리보기와 GitHub 에서 실제로 그려지는지 (렌더러를 실행하지 않았다. 문법은 단순한 flowchart TD 로 썼다).
- GitHub 에 올라간 상태 (네트워크 명령을 쓰지 않았다).
- 9개 질문의 답이 맞았는지 (로그에는 행 값이 없다. 오류 없이 끝난 질문 수가 9개라는 것만 확인했다).
- 허용 함수 60개 중 "실제로 문을 여는 것은 8개"라는 값 (DESIGN.md 에서 옮겼고 다시 세지 않았다).
- 이탈 위험 수치 전부 (DESIGN.md 에서 옮겼고 노트북을 다시 실행하지 않았다).
- ID 가리기의 원래 패턴이 `\b` 였다는 것, 사건 1~3 의 구체적인 발견 과정 (옛 코드와 당시 기록을 확인하지 않았다. 담당자 기록으로 표시했다).
- 로그의 `ImportError` 1건과 `RuntimeError` 3건의 원인 (RuntimeError 는 모델 환경변수 미설정으로 추정).
- INCIDENTS.md 5번에서 `param` 이 붙은 오류 2줄 중 두 번째가 "옛 서버 프로세스" 때의 것이라는 대응 (추정).
- 2026-11-12 이후 커밋에 대한 API 키 모양 검사 (DESIGN.md 의 기록은 당시 76개 커밋까지다).

---

## 진행 기록 (2026-11-13)

규칙: 작업 위치는 `README.md` 와 `docs/` 뿐. 코드, 테스트, DESIGN.md, CLAUDE.md, eval_notes.md 는 수정하지 않는다. OpenAI 호출, DB 접속, 네트워크, 설치, `.env` 열람, 커밋 없음.

### 시작 점검
- 브랜치 `feature/ai-analyst`, 미커밋 변경 없음 (`git status --short` 출력 없음).
- `python -m pytest -q`: 1308 passed. `--collect-only -q`: 1308 collected.
- 읽은 것: CLAUDE.md, README.md, DESIGN.md, eval_notes.md, eval/README.md, eval/PROGRESS.md, app/ 의 sql_guard, agent, safety, text2sql, tools, llm, db, deadline, churn(분할, 라벨, 모집단, 특징, 모델, 부트스트랩), main, ui/app.py, eval/ 의 questions, exposure, run_eval, scripts/profile_db.py, 로컬 logs/ 의 줄 수와 사용량과 질문 문장(행 값 없음).
- 허용 명령 밖으로 쓴 것: 파일 목록과 줄 수를 보려고 `ls`, `wc`, `grep`, `sed` 를 썼고, 로그와 YAML 을 세려고 짧은 파이썬을 실행했다. 모두 읽기 전용이다 (예외: 아래 2번의 임시 파일).

### 1. docs/CLAIMS_CHECK.md 완료
- 주장 96줄: 확인함 85, 추정 2, 확인 못 함 1, 근거 없음-삭제 8.

### 2. README.md 개편 완료
- 기존 "시작하기" 명령 블록과 그 아래 두 줄(외부에 열지 않는다, 호출 한도)은 글자 그대로 "실행 방법"에 보존했다.
- 기존 "보안 구조 (방어 3겹)"은 "안전 설계" 표(6층)로 넓혔다. 기존 3겹의 내용은 1~3층에 그대로 있다.
- 실수 1건: 로그의 질문 문장을 한글로 읽으려고 임시 파일 `docs/_q.tmp` 를 만들었다(질문 문장 10줄, 행 값 없음). 스크래치 폴더에 썼어야 했다.
  파일 삭제는 금지 규칙이라 지우지 않았다. **담당자가 지워야 한다.**

### 3. docs/ARCHITECTURE.md 완료
- mermaid 도표 3개 (flowchart TD, 라벨은 모두 큰따옴표로 감쌌다). VS Code 미리보기나 GitHub 에서 실제로 그려지는지는 확인하지 못했다(렌더러를 실행하지 않았다).

### 4. docs/KEY_CODE.md 완료
- 5곳의 파일과 함수 이름은 코드에서 확인했다.
- 로그로 추가 확인: 실제 모델로 돌린 질문에서 forced_final 은 0건, 오류 없이 끝난 9개 질문의 호출 수는 1~3회.

### 5. docs/INCIDENTS.md 완료
- 사건 8건을 CLAIMS_CHECK 8절의 대조 결과대로 썼다. 처음 쓴 초안에 근거 없는 발견 과정 묘사가 6곳 있어서 "담당자 기록" 또는 파일의 문장 인용으로 고쳤다.
- 목록 밖의 로그 오류(ImportError 1건, RuntimeError 3건)는 원인을 확정하지 못해 덧붙임에만 적었다.

### 6. docs/INTERVIEW_PREP.md 완료
- 질문 15개, 사람과 AI 의 역할 표, 과장 표현 13개. 본인만 쓸 수 있는 곳 4곳을 "내가 직접 채울 것"으로 표시했다.

# 주장 점검표 (CLAIMS_CHECK)

작성일: 2026-11-13 (평가 결과 반영 2026-12-25). 이 표는 README 와 docs/ 의 다른 문서에 쓸 숫자와 핵심 주장을 먼저 모아, 근거가 있는지 확인한 것이다.
다른 문서는 이 표에서 상태가 "확인함"인 것만 쓴다. "추정"은 추정이라고 밝혀서만 쓰고, "근거 없음-삭제"는 쓰지 않는다.

상태의 뜻
- **확인함**: 이 문서를 쓰면서 파일이나 명령 출력에서 직접 확인했다. 또는 담당자(사람)가 DBeaver 나 화면에서 직접 확인했다고 알려 준 사실이다(근거 칸에 "담당자 확인"이라고 적는다. 이 경우 문서 작성자인 AI 는 그 값을 직접 보지 않았다).
- **추정**: 근거가 간접적이다. 문서에 쓸 때는 추정이라고 적는다.
- **근거 없음-삭제**: 근거를 찾지 못했다. 문서에 쓰지 않는다.

경로는 모두 `ai_analyst/` 기준이다.

## 1. 규모와 테스트

| # | 주장 | 값 | 근거 | 상태 |
|---|---|---|---|---|
| A1 | pytest 테스트 수 | 1600개, 전부 통과 | `python -m pytest -q`(파일을 세 묶음으로 나눠 실행: 809 + 138 + 653 passed)와 `--collect-only -q`(1600 collected)를 2026-12-25 에 실행 | 확인함 |
| A2 | 테스트는 실제 DB 와 OpenAI 를 부르지 않는다 | mock | CLAUDE.md "현재 상태", tests/ 의 가짜 부품 사용. 2026-12-25 에 이 말이 틀린 적이 있다: 테스트 하나가 실제 평가를 시작했다 (INCIDENTS.md 10번). 그 뒤로 tests/conftest.py 가 막는다. 전체 실행이 DB 없이 18초 안팎에 끝난다 | 확인함 |
| A3 | 파일별 테스트 수 | sql_guard 136, text2sql 107, actions 93, agent 60, tools 52, timeouts 40, churn 43, safety 37, numcheck 32, llm 25, main 15, db 9, ui_app 54, ui_view 55, ui_integration 29, eval_candidates 298, eval_grading 83, eval_heldout_v1 38, eval_questions 70, eval_run 49, eval_resume 84, eval_ablation 41, eval_report 47, eval_exposure 14, eval_gitignore 6, eval_v2 79, no_real_calls 4 | `--collect-only -q` 출력에서 복사 (합계 1600) | 확인함 |
| A4 | 코드 분량 | app/ 12개 파일 2,437줄, ui/ 3개 파일 550줄, eval/ 11개 파일 1,631줄, scripts/ 77줄 (빈 `__init__` 제외, `wc -l` 기준) | `wc -l` 출력 | 확인함 |
| A5 | 브랜치와 커밋 | feature/ai-analyst, 최근 커밋 "merge: eval harness into feature/ai-analyst" | `git branch --show-current`, `git log --oneline` | 확인함 |
| A6 | GitHub 에 올렸다 | - | 담당자 확인 (네트워크 명령을 쓰지 않아 직접 보지 않았다) | 확인함 (담당자 확인) |
| A7 | 구현의 대부분은 AI(Claude Code)가 했고, 사람이 설계 결정, DBeaver 검증, 오류 진단, 정의 확정을 했다 | - | 담당자 진술. 간접 근거: eval/PROGRESS.md 가 Claude Code 의 작업 기록이고, eval/candidates.yaml 의 source 가 `draft-by-claude-code-2026-11-12` 이며, eval_notes.md 와 DESIGN.md "보안 검증 기록"에 사람이 DBeaver 로 확인한 항목이 따로 적혀 있다 | 확인함 (담당자 진술) |

## 2. Text-to-SQL 과 가드레일

| # | 주장 | 값 | 근거 | 상태 |
|---|---|---|---|---|
| B1 | 허용 테이블 수 | 15개 (meta_generation_run 제외) | app/sql_guard.py `ALLOWED_TABLES` (개수는 코드로 세어 확인) | 확인함 |
| B2 | 허용 함수 목록 | 60개. 그중 sqlglot 이 "모르는 함수"로 읽어 실제로 목록이 문을 여는 것은 8개 | 60개: `ALLOWED_FUNCTIONS` 를 코드로 셈. 8개: DESIGN.md 10장 (이 문서에서 다시 세지는 않았다) | 60 은 확인함, 8 은 DESIGN.md 기록 |
| B3 | 금지 함수 목록 | 53개 + 접두사 7종 | `FORBIDDEN_FUNCTIONS` 를 코드로 셈, `FORBIDDEN_FUNCTION_PREFIXES` | 확인함 |
| B4 | 가드레일이 하는 일 | SELECT 한 문장, 변경 구문 금지, SELECT INTO 와 잠금 금지, 함수 검사, CTE 이름과 범위 검사, 허용 테이블, public 스키마만, LIMIT 을 1000 이하 정수로 강제, FETCH FIRST 거부 | app/sql_guard.py `_validate`, `_check_functions`, `_check_cte_names`, `_visible_cte_names`, `_check_tables`, `_enforce_limit` | 확인함 |
| B5 | 가드레일은 어떤 예외도 차단으로 끝낸다 (닫는 방향) | - | app/sql_guard.py `validate_sql` 의 except 세 갈래 | 확인함 |
| B6 | 질문당 LLM 호출 (ask) | SQL 생성 최대 3회 + 요약 1회 = 최대 4회 | app/text2sql.py `MAX_SQL_CALLS = 3`, 모듈 설명 | 확인함 |
| B7 | 재시도 대상 | 가드레일 차단, SQLSTATE 42/22/57014 인 DB 오류, 파싱 실패, 거짓 거절(질문당 1회) | app/text2sql.py `ask`, `is_retryable_db_error` | 확인함 |
| B8 | 접속/인증 오류와 LLM API 오류는 재시도하지 않는다 | - | app/text2sql.py `ask` | 확인함 |
| B9 | 0행 결과는 재시도하지 않고 고정 문구를 쓴다 | "조건에 해당하는 데이터가 없습니다." | app/text2sql.py `NO_DATA_SUMMARY`, `ask` | 확인함 |
| B10 | 프로파일에 허용 테이블이 빠져 있으면 프롬프트 생성이 오류로 멈춘다 | RuntimeError | app/text2sql.py `build_system_prompt` | 확인함 |
| B11 | 재시도, 거짓 거절 교정 경로는 실제 API 로 실행된 적이 없다 | mock 테스트로만 검증 | DESIGN.md 10장, eval_notes.md "한계". 로컬 로그(logs/)의 ask_data 호출 8건도 모두 내부 호출 1회로 끝났다(재시도 없음) | 확인함 |
| B12 | 접속 오류 즉시 중단 경로는 실제로 한 번 일어났다 | 2026-11-13 09:52 줄: ask_data 가 "[DB 오류] 데이터베이스 접속 문제..." 로 끝남 | logs/agent_20261113.jsonl (로컬, git 제외) | 확인함 |
| B13 | 프롬프트 캐싱으로 비용이 줄었다 | - | 코드 주석에 "캐싱이 적용된다"는 설계 의도만 있고 측정값이 없다 | 근거 없음-삭제 (설계 의도로만 언급 가능) |

## 3. 에이전트, 한도, 시간 제한

| # | 주장 | 값 | 근거 | 상태 |
|---|---|---|---|---|
| C1 | 에이전트 단계 상한 | 5단계 | app/agent.py `MAX_STEPS = 5` | 확인함 |
| C2 | 질문당 LLM 호출 총합 상한 | 10회 (에이전트 + 도구 내부) | app/agent.py `MAX_LLM_CALLS = 10` | 확인함 |
| C3 | 도구 3개와 예산 | ask_data (최대 3회, 질문당 2번), get_churn_segments (0회, 3번), recommend_actions (최대 2회, 1번) | app/tools.py `TOOLS` 의 `llm_cost`, `max_per_question` | 확인함 |
| C4 | 도구는 "남은 예산 - 도구 최대 비용 >= 1" 일 때만 실행한다 | 최종 답 1회를 남긴다 | app/agent.py `_run_tool` | 확인함 |
| C5 | 에이전트는 SQL 을 직접 쓰지 않고 ask() 를 도구로 쓴다 | - | app/tools.py `run_ask_data`, DESIGN.md 5장 | 확인함 |
| C6 | 화면 한도 | 세션 30회, 하루 100회(환경변수로 조정), 남은 한도가 10회 미만이면 입력 차단 | ui/view.py `SESSION_CALL_LIMIT`, `DAILY_CALL_LIMIT`, `calls_blocked`, `daily_blocked`; DESIGN.md Day 4 | 확인함 |
| C7 | /ask 와 CLI 는 한도로 막지 않고 기록만 한다. /ask 는 인증이 없다 | - | DESIGN.md 10장, app/main.py | 확인함 |
| C8 | LLM 호출 옵션 | SDK 재시도 끔(max_retries=0), 호출당 60초, 출력 상한 4000 토큰 | app/llm.py | 확인함 |
| C9 | DB 제한 | 연결 5초, 문 실행 5초, 읽기 전용 트랜잭션 | app/db.py `CONNECT_TIMEOUT_SECONDS`, `connect_args` | 확인함 |
| C10 | 질문 전체 마감 | 120초. 새 호출을 시작하지 않는 방식이라 최악의 종료는 마감 + 호출 하나 | app/deadline.py, DESIGN.md 10장 | 확인함 |
| C11 | 마감은 화면(run_agent)에만 걸리고 /ask, CLI, 평가에는 걸리지 않는다 | - | app/deadline.py 설명, DESIGN.md 10장 | 확인함 |
| C12 | DNS 지연까지 연결 제한이 덮는지 | - | DESIGN.md 10장에 "확인하지 못했다" | 확인 못 함 (그렇게 적는다) |

## 4. 사용자 ID 가리기와 출력 안전

| # | 주장 | 값 | 근거 | 상태 |
|---|---|---|---|---|
| D1 | 가리는 모양 | `user_` + 숫자 6자리 이상, 앞뒤가 ASCII 글자/숫자/밑줄이 아닐 때. 한글이 바로 붙어도 가린다 | app/safety.py `USER_ID_PATTERN`, tests/test_safety.py 의 "user_000123의 주문" 사례 | 확인함 |
| D2 | 값 기준으로 가린다 (컬럼 이름과 무관) | - | app/safety.py 모듈 설명, `mask_rows`, app/text2sql.py `ask` | 확인함 |
| D3 | 가려지는 곳 | 요약 모델 입력, 에이전트 입력, 화면 표, /ask 응답, CLI 출력, 로그 | DESIGN.md 10장, app/agent.py `build_log_record` | 확인함 |
| D4 | 이것은 익명화가 아니다 (재식별 가능, 모양이 다른 표기는 못 잡음) | - | DESIGN.md 10장 | 확인함 |
| D5 | LLM 오류는 종류 이름만 보이고, HTTP 400 만 code/param 을 조건부로 보인다 | - | app/text2sql.py `llm_error_text`, `_safe_diagnostic` | 확인함 |
| D6 | DB 접속 실패는 고정 문구만 내보낸다 | "[DB 오류] 데이터베이스 접속 문제로 실행하지 못했습니다." | app/text2sql.py `DB_CONNECTION_ERROR` | 확인함 |
| D7 | 읽기 전용 계정 권한 확인 | 슈퍼유저/생성/복제 권한 없음, 15개 테이블 SELECT 만, meta_generation_run 은 SELECT 불가, 변경 불가 | DESIGN.md "보안 검증 기록" (담당자가 DBeaver 로 확인, 2026-11-12) | 확인함 (담당자 확인) |
| D8 | git 이력에 API 키 모양 없음 | 당시 76개 커밋에서 0건 | DESIGN.md "보안 검증 기록" (2026-11-12). 그 뒤 커밋은 다시 검사하지 않았다 | 확인함 (2026-11-12 시점) |
| D9 | 프롬프트에만 기대는 안전 규칙이 있고, 실제 LLM 으로 체계적으로 시험하지 않았다 | - | DESIGN.md 10장 "코드로 강제되지 않고 프롬프트에만 의존하는 안전 규칙" | 확인함 |
| D10 | 보안이 완전하다 / 뚫리지 않는다 | - | 근거 없음. 알려진 우회와 한계가 DESIGN.md 에 적혀 있다 | 근거 없음-삭제 |

## 5. 이탈 위험 점수 (2026-12-23 갱신)

탈퇴 판정을 기준일 시점으로 고친 뒤 `notebooks/churn_validation.ipynb` 를 처음부터 다시 실행한 값이다. 고치기 전 값은 INCIDENTS.md 9번의 비교표에 있다.

| # | 주장 | 값 | 근거 | 상태 |
|---|---|---|---|---|
| E1 | 예측 문제 | 기준일 t 에 active 인 팬이 t+1 ~ t+14일에 핵심 활동을 한 번도 하지 않는가 | DESIGN.md Day 3, app/churn.py 모듈 설명과 `make_labels` | 확인함 |
| E2 | 분할 | 기준일 9개(7일 간격). 학습 5개(5,961행, 양성 326) / 02-19 버림 / 평가 3개(4,321행, 양성 170). 시간순, 무작위 분할 없음 | DESIGN.md Day 3, app/churn.py `split_dates`, 상수 | 확인함 |
| E3 | 평균 AUC | M0 0.592 / M1 0.649 / M2 0.638 / M3 0.639 | 노트북 3절, DESIGN.md Day 3 | 확인함 (노트북 재실행) |
| E4 | lift@100 평균 | M0 1.90 / M1 2.00 / M2 1.44 / M3 1.28 | 노트북 3절, DESIGN.md Day 3 | 확인함 (노트북 재실행) |
| E5 | M1 - M0 차이의 95% 구간 | 평균 AUC +0.014 ~ +0.097 (0 미포함), lift -0.45 ~ +0.64 (0 포함) | 노트북 3절, DESIGN.md Day 3 | 확인함 (노트북 재실행) |
| E6 | 군별 실제 비율 (평가 구간) | 상위 10%군 7.2%(1.82배) / 11~30%군 5.4%(1.38배) / 나머지 3.0%(0.77배) | 노트북 5절, DESIGN.md Day 3 | 확인함 (노트북 재실행) |
| E7 | 상위 10%군 등은 기준선 M0 과 구분되지 않는다 | 세 군 모두 구간이 겹침 | 노트북 5절, DESIGN.md 한계 (e) | 확인함 (노트북 재실행) |
| E8 | M1 의 lift 구간과 기준일 간 편차 | 구간 1.36 ~ 2.71, 기준일별 1.32배 ~ 2.99배, 기준일당 양성 41~70건 | 노트북 2, 3절, DESIGN.md 한계 (f) | 확인함 (노트북 재실행) |
| E9 | 예측 확률 최댓값 | 17% 수준 (순위로만 쓸 수 있다) | 평가 구간 M1 점수의 최댓값 0.171 을 app/churn.py `run_evaluation` 으로 다시 계산함. DESIGN.md 한계 (h) | 확인함 (재계산) |
| E10 | 평가 구간 사용자 1,535명 중 1,360명이 학습 구간에도 있다 | 새 팬에 대한 일반화는 검증 못 함 | 노트북 2절, DESIGN.md 한계 (c) | 확인함 (노트북 재실행) |
| E11 | 현재 점수 대상 | 03-31 모집단 1,585명 (+ 가입 14일 미만 74명 = 그날까지 탈퇴하지 않은 active 1,659명). is_deleted 기준 1,643명과의 차이 16명은 03-31 뒤에 탈퇴한 active 사용자 | 노트북 1절(SQL 과 코드가 일치), DESIGN.md Day 3 | 확인함 (노트북 재실행) |
| E12 | 처음에는 기준일 뒤에 탈퇴한 사용자까지 모집단에서 뺐고(미래 정보 사용) 2026-12-23 에 고쳤다 | 잘못 빠졌던 인원: 기준일마다 8~13명(고친 모집단의 0.7~1.0%), 03-31 은 16명. 예전의 "약 1.7%"는 탈퇴자 전체 29 / 1,750 의 비율이라 이 인원이 아니다 | 노트북 2절의 표, app/churn.py `deleted_by`, DESIGN.md 한계 (m) | 확인함 (노트북 재실행) |
| E13 | 가상 데이터이고, 결과는 가정한 생성 규칙의 탐지이며 인과가 아니다 | - | DESIGN.md Day 3 표현 원칙, app/churn.py `CAVEAT` | 확인함 |
| E14 | 누수 방지 장치 | 특징은 t 이하, 라벨은 t 이후 / 14일 간격의 기준일 버림 / 팔로우, 구독, 탈퇴를 기준일 시점으로 재계산(탈퇴는 2026-12-23 부터) / 표준화는 학습 구간만 / 사용자 단위 부트스트랩 1,000회 | app/churn.py `make_features`, `make_labels`, `split_dates`, `_active_on`, `deleted_by`, `fit_model`, `bootstrap_ci` | 확인함 |
| E15 | 이탈을 "예측한다", "이탈할 팬을 찾는다" | - | DESIGN.md 가 이 표현을 금지한다. AUC 0.649 와 구간으로는 주장할 수 없다 | 근거 없음-삭제 |

## 6. 평가

| # | 주장 | 값 | 근거 | 상태 |
|---|---|---|---|---|
| F1 | 개발용 6문항 정답 | 전환율 791/4,817 = 16.42%, 구매 건수 879, 휴면 3, 이탈 위험 75(전체 77 - 탈퇴 2), 활동 중 1,643(전체 1,670 - 탈퇴 27) 등 | eval_notes.md | 확인함 |
| F2 | 개발용 6문항 결과 | 6/6 일치, 재시도 0회, 호출 7회 (2026-11-11, Day 2 버전) | eval_notes.md "Day 2 버전 재확인" | 확인함 |
| F3 | 6/6 은 일반화 성능의 근거가 아니다 | 정의를 이 질문들에 맞춰 고쳤다 | eval_notes.md "이 6문항의 성격" | 확인함 |
| F4 | 후보 질문 | 40문항. 단순 집계 8, 조인 8, 지표 정의 7, 기간 해석 6, 함정 6, 거절 5. 정의 미확정 2(Q17, Q21) | eval/candidates.yaml 을 코드로 셈, eval/PROGRESS.md | 확인함 |
| F5 | 사람이 확인해 verified: true 인 문항 | 22개: Q02, Q05, Q07, Q13, Q14, Q16, Q18, Q19, Q22, Q25, Q27, Q28, Q29, Q31, Q32, Q33, Q35 와 거절 문항 Q36~Q40. 나머지 18개는 false | eval/candidates.yaml 을 코드로 셈, tests/test_eval_candidates.py `VERIFIED_IDS` | 확인함 |
| F6 | Q25, Q35 확인 내용 | Q25 = 90, Q35 = 7, 둘 다 이벤트 테이블로 독립 확인해 일치. Q35 는 UTC 로 자르면 12건 | eval/candidates.yaml 의 verification, eval/verify/VERIFY_CHECKLIST.md (담당자가 DBeaver 로 확인, 2026-11-13) | 확인함 (담당자 확인) |
| F7 | questions.yaml 과 dev_drafts.yaml | 개발용 2문항 + 4문항, 모두 verified: false | 두 파일을 코드로 읽음 | 확인함 |
| F8 | 실제 평가 실행 | 1회 (2026-12-25, run_20261225_162931). 22문항 x 구성 A~D, 모델 1개, LLM 호출 88회, 재시도 0회, OpenAI 오류 0건, 시간 초과 0건 | eval/results/run_20261225_162931.json (git 제외), eval/report.md. 실행은 담당자가 했다 | 확인함 |
| F9 | 보류 문항 결과 (17문항 / 노출 없는 11문항, Wilson 95%) | A 10/17 (36.0~78.4), 5/11 (21.3~72.0) / B 12/17 (46.9~86.7), 6/11 (28.0~78.7) / C 와 D 17/17 (81.6~100.0), 11/11 (74.1~100.0) | eval/report.md, 결과 파일을 코드로 셈 | 확인함 |
| F10 | 실제 실행의 관문 | FANLOG_EVAL_ALLOW=1, --confirm-calls N 이 예상 최대 호출 수와 일치, 문항 전부 verified, FANLOG_MODEL 설정, 읽기 전용 DB 확인 성공, 이미 노출된 보류 문항이 없음 | eval/run_eval.py `main` | 확인함 |
| F11 | verified: true 인데 verification 이 없거나 깨져 있으면 로더가 거부한다 | 필수 키 5개: verified_by, verified_on, method, result_value, independent_check | eval/questions.py `_check_verification`, `VERIFICATION_REQUIRED` | 확인함 |
| F12 | 후보 파일은 로더가 직접 읽지 않고, 테스트가 후보 40문항을 로더 규칙에 통과시킨다 | - | tests/test_eval_candidates.py `as_question`, `test_candidates_load_through_the_question_schema` | 확인함 |
| F13 | 오염 방지 | 보류 질문을 처음 평가한 때의 semantic_layer.yaml sha256 을 기록하고, 달라지면 리포트가 경고한다 | eval/exposure.py, eval/report.py | 확인함 |
| F14 | 오염 방지의 한계 | 주석만 고쳐도 경고, schema_profile.json 과 SYSTEM_RULES 변경은 경고하지 않음 | eval/exposure.py 모듈 설명 | 확인함 |
| F15 | 채점 | scalar 는 1행 1열만 통과, rows 는 행 집합 비교(열 순서는 6열까지 바꿔 봄), refusal 은 거절로 끝나야 통과. 테이블을 조회하지 않은 상수 SQL 은 값이 맞아도 오답 | eval/README.md, eval/grading.py | 확인함 |
| F16 | 비교 실험 구성 A~D | A 스키마만 / B + 값 프로파일 / C + 시맨틱 레이어 / D + 재시도 | eval/ablation.py, eval/README.md | 확인함 |
| F17 | 변이 점검 (일부러 고장 내 테스트가 잡는지 확인) | eval 쪽 파일 기록분: exposure 4, run_eval 3, report 2, compare_scalar 1 = 10건 모두 잡힘 | eval/PROGRESS.md | 확인함 |
| F18 | 그 밖의 변이 점검 건수 (보안 34건, verification 규칙 15건 등) | - | 작업 대화에만 있고 저장소 파일에 기록이 없다 | 근거 없음-삭제 (문서에는 F17 만 쓴다) |
| F19 | 처음 보는 질문에도 일반화된다 / "정확도 100%" | - | 17문항의 구간이 81.6~100.0 이고 F24 의 한계가 있다 | 근거 없음-삭제 |
| F20 | 거절 5문항 | 네 구성 모두 5/5 (56.6~100.0). 답할 수 있는 17문항을 거절한 수는 A 5, B 1, C 0, D 0 | eval/report.md, 결과 파일의 failure "거짓 거절" | 확인함 |
| F21 | 말할 수 있는 구성 비교 | A 와 C, A 와 D 만 (두 묶음 모두 구간이 겹치지 않음). A 와 B, B 와 C, B 와 D, C 와 D 는 겹침 | eval/report.md "95% 구간 비교" | 확인함 |
| F22 | A 와 C, D 의 차이는 아슬아슬하다 | 17문항의 구간 사이 3.2%p. A Q22 를 정답으로 치면 11/17 (41.3~82.7) 이라 겹침 | eval/report.py `wilson_interval` 로 계산. A Q22 의 값(2026-03-31, 78)은 담당자가 DBeaver 로 확인 | 확인함 |
| F23 | A 와 B 는 공통 규칙 때문에 일부 날짜 문항에서 불리했다 | A 오답 7개 중 4개(Q25, Q27, Q29, Q35), B 오답 5개 중 1개(Q27) | app/text2sql.py `SYSTEM_RULES`, eval/ablation.py, logs/agent_20261225.jsonl 의 거절 사유 | 확인함 |
| F24 | 평가의 범위 | 질문은 AI 가 시맨틱 레이어와 프로파일을 보고 씀. 가상 데이터, 모델 1개, 실행 1회. 에이전트 경로와 요약 문장은 평가하지 않음 | eval/candidates.yaml 머리 설명, eval/README.md | 확인함 |
| F25 | "구매"의 정의가 둘이다 | 시맨틱 레이어는 `status <> 'pending'`(환불 포함), 퍼널 뷰의 reached_purchase 는 `status = 'completed'` | semantic/semantic_layer.yaml `purchase_count`, 저장소 루트의 sql/marts/004_mart_commerce_funnel.sql | 확인함 |
| F26 | 재시도와 거짓 거절 교정이 정확도를 올린다 | - | 두 평가에서 한 번도 쓰이지 않았다 (F8, F27) | 근거 없음-삭제 |
| F27 | 두 번째 평가(v2) 실행 | 2026-12-25, v2_run_20261225_202124. 사람이 쓴 질문 20개, 구성 D, 모델 1개, LLM 호출 38회, 재시도 0회 | 결과 파일(git 제외)을 코드로 셈, eval/report_v2.md. 실행은 담당자가 했다 | 확인함 |
| F28 | v2 결과 (Wilson 95%) | 의도 일치 7/20 (18.1~56.7), 타당한 해석까지 인정 13/20 (43.3~81.9) | eval/report_v2.md, tests/test_eval_v2.py `test_the_saved_report_matches_the_confirmed_verdicts` | 확인함 |
| F29 | v2 판정 | 판정자 1명(담당자). Claude 가 답변과 SQL 을 읽고 추천했고 담당자가 확정 | 담당자 확인, eval/report_v2.md | 확인함 (담당자 확인) |
| F30 | v2 점수 범위 | H02, H04, H07, H13 의 판정이 바뀌면 의도 일치 7~8, 인정 12~16 | eval/v2_report.py `score_range` 로 계산 | 확인함 |
| F31 | v2 는 첫 실행이 아니다 | 사고로 H01~H13 이 먼저 모델에 보였다. 그 답변은 읽지 않았고, 정식 실행은 커밋 217aab0(20:21:16)에 미리 적은 뒤 20:21:24 에 시작했다 | docs/INCIDENTS.md 10번, git log, 결과 파일의 started_at | 확인함 |
| F32 | v2 문항별 한계 | H07 은 기준이 엄격했다. H15 는 정답 값이 프롬프트에 있다. H17 은 보조 비교값(탈퇴한 팬 제외)을 구하지 못했다 | eval/report_v2.md, 비교 파일의 skipped | 확인함 |
| F33 | v1 과 v2 를 비교해 나아졌다거나 나빠졌다고 말하기 | - | 질문과 채점 방법이 다르다 | 근거 없음-삭제 |
| F34 | 팬 연결 검사의 시험 결과 | v2 18개 중 1개(H17), v1 62개 중 0개가 걸림 | 앱 밖의 시험용 스크립트로 확인. 저장소에 없고 앱에도 넣지 않았다. eval/v2_improvements.md | 확인함 (제안 단계) |

## 7. 실제 모델로 돌려 본 기록 (로컬 로그 기준)

logs/ 는 git 에서 제외된 로컬 폴더다. 아래는 2026-11-13 에 이 PC 의 로그 파일을 읽어 센 값이다. 로그에는 행 값이 없다.

| # | 주장 | 값 | 근거 | 상태 |
|---|---|---|---|---|
| G1 | 로그 줄 수와 호출 합계 | 2개 파일 19줄 (11-12: 6줄, 11-13: 13줄), usage.llm_calls 합 37회 (8 + 29) | logs/agent_20261112.jsonl, logs/agent_20261113.jsonl 을 코드로 셈 | 확인함 |
| G2 | 그중 오류로 끝난 줄 | 8줄 (11-12: 5줄, 11-13: 3줄) | 같은 파일의 error 칸 | 확인함 |
| G3 | 실제 모델로 에이전트와 화면에서 9개 질문을 돌려 통과했다 | 9개 | 담당자 확인. 로그 대조: 11-13 에 오류 없이 끝난 서로 다른 질문이 9개다(같은 질문 1개는 2번 실행). "통과"(답이 맞았다는 판단)는 담당자의 확인이고 로그만으로는 알 수 없다 | 확인함 (담당자 확인 + 로그의 개수 일치) |
| G4 | 이 9개 질문은 개발 중에 쓴 질문이라 평가 성능의 근거가 아니다 | - | 담당자 확인("개발용"), F3 과 같은 논리 | 확인함 |
| G5 | reasoning_effort 오류의 로그 흔적 | 11-12 17:55, 17:57 에 "BadRequestError", 18:02 와 18:15 에 "BadRequestError (param=reasoning_effort)", 18:16 에 첫 성공 | logs/agent_20261112.jsonl | 확인함 |
| G6 | Docker 가 꺼진 질문의 소요 시간 | 269,538 ms (약 4분 30초), ask_data 가 DB 접속 오류로 끝남 | logs/agent_20261113.jsonl 의 09:52 줄 elapsed_ms | 확인함 |
| G7 | 정상 질문의 소요 시간 | 11-13 의 오류 없는 줄 9개(위 G6 제외)는 1.7초 ~ 14.5초 | 같은 파일의 elapsed_ms (1,652 ~ 14,498 ms) | 확인함 (표본 9줄, 대표값으로 쓰지 않는다) |
| G8 | reasoning_effort="none" 이 실제 모델에서 받아들여졌다 | - | DESIGN.md 10장에는 "미검증"으로 적혀 있다. 그런데 로그에는 수정 뒤 도구 호출이 성공한 줄이 있다(G5 의 18:16, 11-13 의 9개 질문). 코드상 도구 호출에는 항상 이 값을 보내므로 받아들여진 것으로 보인다 | 추정 (DESIGN.md 는 아직 "미검증". 갱신 여부는 담당자 결정) |
| G9 | max_completion_tokens 가 실제 모델에서 받아들여졌다 | - | G8 과 같은 사정 | 추정 |
| G10 | 평균 응답 시간, 질문당 평균 비용 | - | 표본이 9줄이고 측정 설계가 없다 | 근거 없음-삭제 |
| G11 | 실사용자가 썼다 / 운영 환경에 배포했다 | - | 공개 배포하지 않았다 (DESIGN.md 8장). 사용자는 담당자 한 명이다 | 근거 없음-삭제 |

## 8. 사건 기록 (INCIDENTS.md 용. 담당자가 준 사실을 파일과 대조)

| # | 사건 | 파일 근거 | 상태 |
|---|---|---|---|
| H1 | 프로파일링이 VIEW 를 빠뜨려 mart_* 4개가 프롬프트에서 빠졌고 모델이 거짓 거절함. 이후 빠진 테이블이 있으면 오류 | eval_notes.md "함정 케이스", scripts/profile_db.py 머리 설명("이전 버전은 BASE TABLE 만 훑어서 mart_* 4개가..."), app/text2sql.py `build_system_prompt` | 확인함 |
| H2 | is_closed_funnel_complete 로 필터하면 전환율 100% | eval_notes.md "함정 케이스", semantic/semantic_layer.yaml 의 주의 문구(537행) | 확인함 |
| H3 | 정답표 77/1,670 이 탈퇴자 포함 값이었고 75/1,643 으로 고침 | eval_notes.md "함정 케이스"와 표 | 확인함 (아래 주 1) |
| H4 | 테스트 642개 통과 상태에서 브라우저 화면이 TypeError. 원인은 옛 모듈을 든 서버. 통합 테스트 추가 | 커밋 "…, 642 tests" 다음 커밋 "test: real-parts UI integration tests …, 671 tests", tests/test_ui_integration.py 머리 설명, DESIGN.md 10장 끝의 운영 메모 2줄. "TypeError"라는 예외 이름은 담당자 진술이고 파일에는 "튜플 언패킹에서 터졌다"로 적혀 있다 | 확인함 (예외 이름은 담당자 진술) |
| H5 | 첫 실제 호출이 BadRequestError (param=reasoning_effort). code/param 표시 덕분에 원인 확정. 도구 호출에만 reasoning_effort="none" | DESIGN.md 10장 "추론 계열 모델 대응", app/llm.py, 커밋 2개(400 진단, reasoning_effort), 로그 G5 | 확인함 (아래 주 2) |
| H6 | Docker 가 꺼진 채 제출해 3분 넘게 멈춤, Ctrl+C 불가. 연결 5초와 마감 120초 추가 | DESIGN.md 10장 "시간 제한", app/db.py, app/deadline.py, 로그 G6 | 확인함. Ctrl+C 가 듣지 않은 원인은 확정하지 못함(DESIGN.md 에 추정으로 기록) |
| H7 | ID 가리기 패턴이 한글 조사 앞에서 안 잡힘(\b) | 현재 코드와 테스트가 "한글이 바로 붙어도 가린다"를 지킨다(app/safety.py 주석, tests/test_safety.py). "원래 패턴이 \b 였다"는 것은 담당자 진술이고 이 문서에서 옛 코드를 확인하지 않았다 | 확인함 (원래 패턴은 담당자 진술) |
| H8 | verified 규칙을 만들었는데 후보 파일이 로더를 거치지 않는 것을 구현 전에 발견 | eval/questions.py, tests/test_eval_candidates.py `as_question`, eval/PROGRESS.md "결정 기록"(후보는 로더로 직접 읽히지 않는다) | 확인함 |
| H9 | 이탈 모델이 기준일 뒤의 탈퇴까지 써서 모집단을 골랐다. 문서에 한계로 적혀 있던 것을 2026-12-23 에 고치고 재계산 | 고치기 전 DESIGN.md 한계 마지막 항목과 app/churn.py `select_population` 주석(커밋 aa046a5), 노트북 1, 2절, tests/test_churn.py | 확인함 |

주 1: 담당자 메모는 "정답표의 75 와 1,643 이 탈퇴 사용자를 포함한 값과 달라"라고 적었고, eval_notes.md 는 "내가 센 정답(77, 1,670)이 탈퇴자 포함 값이었고 모델은 75, 1,643 을 냈다"고 적는다. 같은 사건이다. 문서에는 eval_notes.md 의 서술을 따른다.

주 2: 담당자 메모는 "한 번의 호출로 원인을 확정했다"고 적었다. 로그에는 param 이 보이는 오류 줄이 2개다(18:02, 18:15). 담당자 메모의 "같은 오류가 한 번 더 났을 때는 옛 서버 프로세스가 원인"이 18:15 줄에 해당하는 것으로 보인다(추정). 그 앞의 param 없는 BadRequestError 2줄(17:55, 17:57)은 진단 표시를 넣기 전의 호출로 보인다(추정: 커밋 순서와 맞는다).

## 9. 상태별 개수

| 상태 | 개수 |
|---|---|
| 확인함 (담당자 확인, DESIGN.md 기록 포함) | 92 |
| 추정 | 2 (G8, G9) |
| 확인 못 함 (그렇게 적어서만 씀) | 1 (C12) |
| 근거 없음-삭제 | 9 (B13, D10, E15, F18, F19, F26, G10, G11 과 아래 I1) |

| # | 주장 | 근거 | 상태 |
|---|---|---|---|
| I1 | "LLM 이 SQL 을 정확하게 만든다", "정확도가 높다" 같은 일반 문장 | 측정값은 개발용 질문과 보류 22문항의 첫 실행뿐이다. 문항 수, 구간, 한계 없이 일반 문장으로 쓸 수 없다 | 근거 없음-삭제 |

B2 는 한 줄에 상태가 둘(60 은 확인함, 8 은 DESIGN.md 기록)이라 "확인함"으로 셌다.

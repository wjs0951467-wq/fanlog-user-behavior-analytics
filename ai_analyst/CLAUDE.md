# FANLOG AI 분석가 프로젝트 규칙

## 목표
FANLOG DB(PostgreSQL)에 자연어로 질문하면 SQL을 생성·검증·실행해 답하고,
이탈 위험 사용자 세그먼트와 CRM 액션까지 제안하는 분석 에이전트. 취업 포트폴리오용.

## 현재 상태
- 완료: 읽기 전용 DB 계정(fanlog_ro), SQL 가드레일(app/sql_guard.py, tests/test_sql_guard.py 136개),
  DB 프로파일링(scripts/profile_db.py, 뷰 포함), 시맨틱 레이어 v3, Text-to-SQL 1회 호출(app/text2sql.py).
- 완료: Day 3 이탈 위험 점수와 세그먼트(app/churn.py).
- 완료: Day 4 A~C단계 (A: 에이전트 루프, 호출 예산, 로그 / B: 도구 3개 ask_data, get_churn_segments, recommend_actions,
  app/actions.py, 숫자 점검 app/numcheck.py, ask() 오류 문장 정리, 표본 수 "검증 불가" 시 코드가 계산한 대안 목록 /
  C: Streamlit 화면 ui/app.py, 세션 한도 30회와 일일 한도 100회).
- 완료: 시간 제한(DB 연결 5초, 질문 전체 마감 120초)과 평가 코드(eval/: 질문 로더, 채점, 실행기, 비교 실험 구성, 오염 방지, 중간 저장과 이어하기, 리포트).
  평가 코드가 feature/ai-analyst 에 합쳐졌다. 사람이 DBeaver 로 확인한 verified 후보 질문은 40문항 중 22문항이고(2026-12-25 기준. 거절 5문항 포함),
  그 22문항으로 첫 평가를 2026-12-25 에 한 번 실행했다(구성 A~D, 88회 호출). 결과와 한계는 README.md "평가 결과", eval/report.md, DESIGN.md 10장.
  이 22문항은 모델에 이미 보였다. 결과를 보고 질문, 정답, 채점 규칙, 시맨틱 레이어를 고치지 않는다.
  두 번째 평가(v2, 자연스러운 질문 20개, 구성 D)는 2026-12-25 에 정식 실행하고 사람이 판정했다(38회 호출).
  의도 일치 7/20, 타당한 해석까지 인정 13/20. v1 과 합치거나 비교하지 않는다. 결과와 한계는 eval/report_v2.md, 개선안은 eval/v2_improvements.md(제안만, 앱은 고치지 않음).
  첫 실행이 아니다: AI 가 돌린 테스트가 실수로 실제 실행을 시작해 H01~H13 이 먼저 모델에 보였다(docs/INCIDENTS.md 10번).
  사고로 생긴 eval/results/v2_run_20261225_175318.json 과 로그의 그 답변은 열지 않는다. v2 20문항도 이제 개발용이다.
- 테스트: pytest 1600개 통과 (python -m pytest --collect-only -q 로 확인, 2026-12-25. DB 와 LLM 은 mock. tests/conftest.py 가 외부 연결과 진짜 키를 막는다).
- 완료: 보안 점검 수정. SQL 가드레일 우회 4종 차단(CTE 범위, 함수 허용 목록, 행 수 제한, catalog 이름), 사용자 ID 값 기준 가리기
  (app/safety.py), DB 오류 문장 가리기와 200자 제한, 모델 입력 길이 제한, LLM 호출 옵션(재시도 끔, 60초, 출력 상한),
  /ask 질문 길이 제한과 /ask·CLI 호출의 일일 합계 기록. 자세한 내용과 한계는 DESIGN.md 10장.
- 남은 것: 보안 점검 나머지 항목(의존성 버전 고정과 정리는 Day 5 정리 때, 프로파일 값 길이 상한),
  D단계(실제 OpenAI 로 에이전트와 화면을 돌려 보는 것. 사용자가 직접 한다. 2026-11-13 에 개발용 질문 9개로 돌려 봤고
  기록은 eval_notes.md "D단계 첫 실제 호출". 보류 질문이 아니라 개발용이다. llm.py 의 OUTPUT_TOKEN_PARAM 은 수정 뒤 호출이
  성공해 거부되지 않은 것으로 본다. DESIGN.md 10장),
  E단계(문서 정리), 첫 평가에서 재지 못한 것(재시도와 거짓 거절 교정의 효과, 에이전트 경로, 요약 문장),
  "구매" 정의 통일(시맨틱 레이어는 환불 주문 포함, 퍼널 뷰는 completed 만. 사람이 정한다).
- 화면 실행 (ai_analyst 폴더에서, 접속 http://localhost:8502):
  python -m streamlit run ui/app.py --server.port 8502 --server.headless true --server.address localhost
  OpenAI 호출(공용 크레딧)을 쓰므로 외부에 열지 않는다. 제출 버튼을 누를 때만 호출한다.
- LLM은 OpenAI API를 쓴다 (환경변수 OPENAI_API_KEY, FANLOG_MODEL). 모델명을 코드에 박지 않는다.
- 사람이 직접 검증한 정답은 eval_notes.md 에 있다. 새 기능은 이 정답을 깨뜨리면 안 된다.

## 구조
- app/sql_guard.py : SQL 가드레일 (SELECT 1문장, 허용 테이블, 금지 함수, LIMIT 강제)
- app/db.py : 읽기 전용 계정으로만 DB 접속
- app/text2sql.py : 질문 -> SQL -> 검증 -> 실행
- semantic/semantic_layer.yaml : 지표 정의 (프롬프트에 통째로 들어감)
- semantic/schema_profile.json : 실제 컬럼 값/날짜 범위 (profile_db.py 가 생성, git 제외)

## 절대 규칙
- ai_analyst/ 밖의 기존 코드(src/, dashboard/, sql/ 등)는 수정하지 않는다.
- .env 는 열거나 출력하지 않는다. API 키/비밀번호를 코드나 대화에 쓰지 않는다.
- DB는 fanlog_ro 계정으로만 접근한다. INSERT/UPDATE/DELETE/DDL 을 실행하지 않는다.
- 실제 OpenAI API 를 호출하는 명령(python -m app.text2sql 등)은 실행 전에 나에게 허락을 받는다.
  (공용 크레딧이라 호출 횟수를 관리해야 한다.) 테스트에서는 LLM 호출을 mock 처리한다.
- 현재 브랜치가 main 이면 작업을 멈추고 알려준다. (작업 브랜치: feature/ai-analyst)
- sql_guard.py 의 허용 범위를 넓히는 변경은 하기 전에 나에게 묻는다.
- 비즈니스 정의(휴면 기준, 매출 기준 등)를 추측해서 확정하지 않는다. 근거를 보여주고 나에게 확인받는다.

## 작업 방식 (나는 이 코드를 이해하고 면접에서 설명할 수 있어야 한다)
- 구현 전에 변경 계획을 5줄 이내로 보여주고, 내가 "진행"이라고 답한 뒤에 파일을 수정한다.
- 새 기능에는 pytest 를 함께 만든다. pytest 는 ai_analyst 폴더에서 실행한다.
- 코드는 단순하게, 주석은 "왜 이렇게 했는지"를 한국어로 쓴다.
- 작업이 끝나면 (1) 바뀐 파일 목록 (2) 실행 방법 (3) 내가 이해했는지 확인할 질문 3개를 준다.

## 설계서
- 구현은 DESIGN.md 를 따른다. 내가 지정한 Day 섹션만 구현하고, 다른 Day 는 건드리지 않는다.
- DESIGN.md 와 현실(코드, 데이터)이 충돌하거나 설계가 모호하면 임의로 정하지 말고 먼저 나에게 묻는다.
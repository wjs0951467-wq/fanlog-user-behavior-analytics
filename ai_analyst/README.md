# FANLOG AI 분석가

운영 담당자가 한국어로 질문하면 SQL 을 만들어 검증하고 읽기 전용으로 실행해, SQL 근거와 계산 가정을 함께 보여 주며 답하는 분석 에이전트다. 이탈 위험 순위가 높은 팬 세그먼트를 보여 주고, 운영 액션을 "가설 + 검증 방법"의 초안으로 제안한다.

FANLOG 는 가상의 K-엔터테인먼트 팬 플랫폼 데이터다(원 프로젝트: 저장소 루트). 이 폴더는 그 위에 얹은 확장 프로젝트이고 취업 포트폴리오용이다. **모든 결과는 가상 데이터에서 가정한 생성 규칙을 탐지한 것이며 인과가 아니다.**

이 문서의 숫자는 [docs/CLAIMS_CHECK.md](docs/CLAIMS_CHECK.md) 에서 근거를 확인한 것만 썼다 (작성일 2026-11-13).

## 해결하려는 문제

- SQL 을 모르는 운영/CRM 담당자가 "현재 휴면 팬은 몇 명이야?" 같은 질문의 답을 바로 얻기 어렵다.
- LLM 에게 SQL 을 맡기면 세 가지가 걱정된다. (1) 틀린 숫자를 그럴듯하게 말한다. (2) 위험한 SQL 을 실행한다. (3) 얼마나 맞는지 잴 방법이 없다.
- 이 프로젝트는 그 세 가지를 각각 다룬다. 숫자는 SQL 실행 결과에서만 나오게 하고 근거를 같이 보여 준다. 실행 전후에 방어를 여러 겹 둔다. 사람이 직접 확인한 정답으로만 채점하는 평가 체계를 만든다.

## 무엇을 하는가

질문 유형 네 가지를 다룬다 (DESIGN.md 2장).

| 유형 | 예 | 처리 |
|---|---|---|
| 지표 질문 | 현재 휴면 팬은 몇 명이야? | `ask_data` 도구: SQL 생성 -> 가드레일 -> 읽기 전용 실행 |
| 위험 세그먼트 | 이탈 위험 순위가 높은 팬(상위 10%군) 중 구매 경험이 있는 팬은 몇 명이야? | `get_churn_segments` 도구: 코드가 계산한 점수와 세그먼트 표 (LLM 호출 없음) |
| 액션 제안 | 상위 10%군 중 구매 경험이 있는 팬에게 보낼 메시지 초안과 효과 검증 방법을 알려줘. | `recommend_actions` 도구: LLM 이 초안을 쓰고, 필요 표본 수와 대안은 코드가 계산 |
| 답할 수 없는 질문 | 팬 나이대별 구매 비율을 알려줘 | 데이터에 없는 정보(나이)는 지어내지 않고 거절 |

화면(Streamlit)은 이렇게 생겼다. 실제 답변 문장은 모델이 쓰므로 실행마다 다르다.

```text
FANLOG AI 분석가
[이번 질문의 LLM 호출 3회] [세션 누적 호출 3회] [세션 한도 30회] [오늘 전체 호출 / 일일 한도  3회 / 100회]

질문: [ 현재 휴면 팬은 몇 명이야?                          ]   [제출]

답변      (모델이 쓴 2~5문장. 일반 텍스트로만 그린다)
결과 표   (코드가 SQL 실행 결과에서 직접 그린다. 사용자 ID 모양의 값은 [ID] 로 가린다)
> SQL 보기            실행한 SQL 과 시도 이력
> 계산 가정 보기      예: 탈퇴 사용자 제외, 데이터의 마지막 날짜 기준
> 도구 호출 기록 보기  어떤 도구를, 왜, 무슨 인자로 불렀는가
(답변의 숫자가 도구 결과에 없으면 경고를 붙인다)
```

## 아키텍처 요약

```text
화면 (ui/app.py)
  -> 에이전트 (app/agent.py: 최대 5단계, 질문당 LLM 호출 최대 10회, 전체 마감 120초)
       -> ask_data           -> app/text2sql.py ask(): LLM 이 SQL 생성 -> app/sql_guard.py 검증 -> app/db.py 읽기 전용 실행
                                실패하면 오류를 돌려주고 재시도 (SQL 생성 최대 3회)
       -> get_churn_segments -> app/churn.py: 로지스틱 회귀 점수와 세그먼트 (LLM 없음)
       -> recommend_actions  -> app/actions.py: 초안은 LLM, 표본 수와 금지어 검사는 코드
  -> 로그 (logs/agent_YYYYMMDD.jsonl: 행 값은 남기지 않는다)
```

핵심 결정: 에이전트는 SQL 을 직접 쓰지 않는다. 검증된 `ask()` 파이프라인을 도구로만 쓴다. 에이전트가 가드레일을 우회할 길을 만들지 않기 위해서다. LLM 호출은 `app/llm.py` 한 곳에만 있다.

도표와 자세한 설명은 [docs/ARCHITECTURE.md](docs/ARCHITECTURE.md), 면접에서 설명할 코드는 [docs/KEY_CODE.md](docs/KEY_CODE.md) 에 있다.

## 안전 설계: 방어를 여러 겹으로 둔 이유

LLM 이 만든 SQL 과 글은 믿을 수 없는 입력으로 다룬다. 한 층이 뚫려도 다음 층이 막도록 겹쳐 두었다.

| 층 | 하는 일 | 위치 |
|---|---|---|
| 1. DB 계정 | `fanlog_ro` 는 SELECT 권한만. 권한은 담당자가 DBeaver 로 직접 확인했다 (2026-11-12) | `sql/01_readonly_role.sql` |
| 2. SQL 가드레일 | 실행 전에 파싱해서 SELECT 한 문장, 허용 테이블 15개, 함수 허용/금지 목록, CTE 범위, LIMIT 1000 이하를 강제. 판단할 수 없으면 막는다 | `app/sql_guard.py` |
| 3. 연결 옵션 | 연결 단위로도 읽기 전용, 문 실행 5초, 연결 5초 | `app/db.py` |
| 4. 출력 가리기 | 사용자 ID 모양의 값을 컬럼 이름과 상관없이 `[ID]` 로 가림. 오류 원문은 내보내지 않음 | `app/safety.py`, `app/text2sql.py` |
| 5. 호출 한도 | 질문당 10회, 세션 30회, 하루 100회 (공용 크레딧 보호) | `app/agent.py`, `ui/view.py` |
| 6. 시간 제한 | OpenAI 호출당 60초, 질문 전체 마감 120초 | `app/llm.py`, `app/deadline.py` |

코드로 강제하지 못하고 프롬프트에만 기대는 규칙도 있다(예: 도구 결과 안의 지시문을 따르지 않기). 그 목록과 알려진 우회는 DESIGN.md 10장에 숨기지 않고 적어 두었다.

## 평가 방식

- **개발용과 보류를 나눈다.** 개발용 질문은 시맨틱 레이어를 만들며 정의를 맞추는 데 쓴 질문이라 잘 나오는 것이 당연하다. 일반화의 근거는 개발 중 모델에 한 번도 묻지 않은 보류(heldout) 질문의 정확도뿐이다.
- **사람이 확인한 정답만 쓴다.** 정답 SQL 은 사람이 DBeaver 로 직접 실행하고 다른 테이블로 독립 확인한 뒤에만 `verified: true` 로 표시한다. 모델이 낸 SQL 이나 숫자로 정답을 만들지 않는다. 확인 기록(`verification`) 없이 `verified: true` 로 두면 질문 로더가 거부한다.
- **미검증 문항으로는 실제 평가가 실행되지 않는다.** 실행기는 기본이 dry-run 이고, 실제 실행은 네 가지 조건이 모두 맞을 때만 한다.
- **오염을 기록한다.** 보류 질문을 처음 평가한 때의 시맨틱 레이어 해시를 남기고, 그 뒤 해시가 바뀌면 리포트가 경고한다.

자세한 내용은 [eval/README.md](eval/README.md) 에 있다.

## 지금까지 측정한 것과 측정하지 않은 것

측정한 것
- 자동 테스트 1516개가 통과한다. 실제 DB 와 OpenAI 를 부르지 않는 테스트다.
- 개발용 6문항: 사람이 계산한 정답과 6/6 일치했다 (2026-11-11, eval_notes.md). 정의를 이 질문들에 맞춰 고쳤으므로 **일반화 성능의 근거가 아니다.**
- 실제 모델로 에이전트와 화면에서 질문 9개(개발 중에 쓴 질문)를 돌려 통과했다 (2026-11-13, 담당자 확인). 이것도 같은 이유로 평가 성능의 근거가 아니다.
- 이탈 위험 점수(가상 데이터, 평가 구간 기준일 3개): 주 모델 M1 의 기준일별 평균 AUC 는 0.649, 규칙 기준선 M0 은 0.592 이다. 차이의 95% 구간은 +0.014 ~ +0.097 이다.
  한계를 같이 읽어야 한다. 상위 100명 정밀도(lift)의 차이 구간은 -0.45 ~ +0.64 로 0 을 포함하고, 상위 10%군의 실제 비율(7.2%, 전체 대비 1.82배)은 기준선과 구분되지 않는다. 약한 신호이고 순위로만 쓸 수 있다.
  이 값은 2026-12-23 에 미래의 탈퇴 정보를 쓰던 문제를 고치고 다시 계산한 것이다. 결론은 바뀌지 않았다 ([docs/INCIDENTS.md](docs/INCIDENTS.md) 9번).

측정하지 않은 것
- **보류 질문 정확도는 아직 측정하지 않았다.** 평가 하네스는 만들었지만 실제 평가를 한 번도 실행하지 않았다. 후보 40문항 중 사람이 확인을 끝낸 것은 22문항이다(답할 수 있는 17문항, 거절이 정답인 5문항).
- 비교 실험(구성 A~D)도 실행하지 않았다.
- 재시도와 거짓 거절 교정 경로는 실제 API 로 실행된 적이 없다. mock 테스트로만 검증했다.
- 프롬프트에만 기대는 안전 규칙(프롬프트 주입 대응 등)을 실제 모델로 체계적으로 시험하지 않았다.
- 응답 시간과 비용의 대표값, 여러 사람이 동시에 쓸 때의 동작.

## 알려진 한계

전체 목록은 DESIGN.md 10장에 있다. 큰 것만 옮긴다.

- 요약과 답변 문장의 숫자는 코드로 검증하지 않는다. 숫자 점검은 경고만 한다. 정확한 숫자의 근거는 항상 화면의 결과 표다.
- 0행 결과는 재시도하지 않는다. 모델이 없는 값으로 조건을 걸어 0행이 나온 오답은 걸러내지 못한다.
- 사용자 ID 가리기는 ID 문자열을 가리는 것이지 익명화가 아니다. 모양이 다른 표기는 잡지 못한다.
- 로그인과 권한 관리가 없다. 화면은 localhost 로만 열고, `/ask` 는 인증도 한도 검사도 없다. 외부에 열지 않는 것이 전제다.
- 질문 전체 마감(120초)은 화면에만 걸린다. 진행 중인 호출은 강제로 끊지 못한다.
- 이탈 위험 점수는 가상 데이터 90일, 한 번의 분할, 평가 기준일 3개의 결과다. 다른 기간에서도 같은지는 알 수 없다.
- 대화 기억(멀티턴), 공개 배포, 실제 메시지 발송은 범위 밖이다.

겪은 문제와 해결은 [docs/INCIDENTS.md](docs/INCIDENTS.md) 에 있다.

## 실행 방법

```bash
python -m venv .venv
.venv\Scripts\activate            # Windows PowerShell
pip install -r requirements.txt
copy .env.example .env             # 열어서 값 채우기

# 1) DBeaver(관리자 계정)에서 sql/01_readonly_role.sql 실행
# 2) DB 프로파일링 -> semantic/schema_profile.json 생성
python -m scripts.profile_db
# 3) semantic/semantic_layer.yaml 의 TODO / [검증 필요] 채우기  <- 가장 중요
# 4) 가드레일 테스트
pytest
# 5) 터미널에서 질문
python -m app.text2sql "아티스트별 현재 팔로워 수 상위 5명은?"
# 6) API 서버
uvicorn app.main:app --reload     # http://127.0.0.1:8000/docs
# 7) 화면 (Streamlit) - ai_analyst 폴더에서. 접속: http://localhost:8502
python -m streamlit run ui/app.py --server.port 8502 --server.headless true --server.address localhost
```

화면은 OpenAI 호출(공용 크레딧)을 쓰므로 외부에 열지 않는다 (`--server.address localhost` 를 빼지 않는다).
호출 한도: 세션 30회, 하루 100회(환경변수 `FANLOG_DAILY_CALL_LIMIT` 로 조정). 둘 다 남은 한도가 10회 미만이면 입력 차단.

- 5), 6), 7) 은 실제 OpenAI 를 호출한다. `pytest` 는 호출하지 않는다.
- `sql/01_readonly_role.sql` 과 `.env.example` 의 비밀번호 `change_me` 는 예시다. 계정을 만들 때 반드시 바꾼다.
- 코드를 고친 뒤에는 Streamlit 서버를 껐다가 다시 켠다 (옛 모듈이 메모리에 남을 수 있다).

평가 (자세한 것은 [eval/README.md](eval/README.md))

```bash
python -m eval.run_eval                 # dry-run: OpenAI 도 DB 도 부르지 않고 예상 최대 호출 수만 보여 준다
python -m eval.report eval/results/run_YYYYMMDD_HHMMSS.json   # 결과 파일로 리포트 생성 (호출 0회)
```

## 폴더 구조

```text
ai_analyst/
  app/
    llm.py         LLM 호출을 모은 한 곳 (재시도 끔, 60초, 출력 상한)
    text2sql.py    ask(): 질문 -> SQL 생성 -> 검증 -> 실행 -> 재시도 -> 요약
    sql_guard.py   SQL 가드레일
    db.py          읽기 전용 연결과 실행
    safety.py      사용자 ID 가리기, 모델 입력 길이 자르기
    agent.py       도구 호출 에이전트, 호출 예산, 로그
    tools.py       도구 3개 (ask_data, get_churn_segments, recommend_actions)
    churn.py       이탈 위험 점수와 세그먼트 (LLM 없음)
    actions.py     필요 표본 수 계산, 초안의 형식과 금지어 검사
    numcheck.py    답변 숫자 점검 (경고 전용)
    deadline.py    질문 전체 마감
    main.py        FastAPI /ask
  ui/              Streamlit 화면 (app.py 화면, view.py 계산, render.py 그리기)
  eval/            평가 하네스 (questions, grading, run_eval, ablation, exposure, report, 후보 질문과 검증 파일)
  semantic/        semantic_layer.yaml (지표 정의), schema_profile.json (프로파일 결과, git 제외)
  scripts/         profile_db.py (DB 프로파일링)
  sql/             01_readonly_role.sql (읽기 전용 계정)
  notebooks/       churn_validation.ipynb (이탈 위험 검증)
  tests/           pytest 1516개
  docs/            ARCHITECTURE, KEY_CODE, INCIDENTS, INTERVIEW_PREP, CLAIMS_CHECK
  DESIGN.md        설계서와 알려진 한계 (가장 자세한 문서)
  eval_notes.md    사람이 검증한 개발용 정답
  logs/            질문별 호출 기록 (git 제외)
```

## 만든 방식에 대해

구현 코드와 테스트의 대부분은 AI 코딩 도구(Claude Code)가 작성했다. 사람(담당자)은 설계 결정, 지표 정의의 확정, DBeaver 로 한 직접 검증(정답, 계정 권한), 실제 실행에서 나온 오류의 진단과 수정 방향 결정을 했다. 구분은 [docs/INTERVIEW_PREP.md](docs/INTERVIEW_PREP.md) 에 적었다.

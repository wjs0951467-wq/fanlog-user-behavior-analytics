"""평가를 즉시 멈춰야 하는 오류를 가려낸다 (2026-12-25 결정).

왜 필요한가
  평가는 한 번만 실행한다. API 키가 틀렸거나 DB 가 꺼진 채로 계속 돌면, 모델의 실력과 무관한 오답이 남은 문항 전부에 쌓이고 되돌릴 수 없다.
  그래서 "계속해도 이어서 실패할 오류"는 그 문항을 완료로 저장하지 않고 멈춘다. 고치거나 기다린 뒤 이어하기로 남은 문항을 돌린다.
  그 밖의 OpenAI 오류(시간 초과, 서버 오류 등)는 오답으로 센다. 골라서 다시 돌리면 유리한 결과만 남길 수 있기 때문이다.

왜 예외를 엿보는가
  ask() 는 오류를 짧은 글로 바꿔 돌려준다. 글에는 예외 종류만 있어서 "크레딧 부족"과 "잠깐의 한도 초과"가 똑같이 RateLimitError 로 보인다.
  app/ 를 고치지 않으려고, 실행하는 동안만 text2sql 의 complete 와 run_query 를 감싸 예외 객체를 기록한다 (결과와 예외는 그대로 통과시킨다).
  오류 문장은 읽지도 저장하지도 않는다. 종류 이름과 정해진 코드만 본다 (키 조각이나 접속 정보가 섞일 수 있다).
"""
from contextlib import contextmanager

import openai
from sqlalchemy.exc import InterfaceError, OperationalError

from app import text2sql

# 429 는 두 가지다. 크레딧 부족은 기다려도 풀리지 않고, 분당 한도 초과는 잠시 뒤 풀린다. 둘 다 멈추지만 사람이 할 일이 달라서 사유를 구분한다.
NO_CREDIT_CODES = {"insufficient_quota", "billing_not_active", "billing_hard_limit_reached"}
# 요청의 모양이 모델과 맞지 않는다는 400. 모든 문항이 같은 모양으로 요청하므로 다음 문항도 실패한다.
BAD_SETUP_CODES = {"unsupported_parameter", "unsupported_value", "unknown_parameter", "model_not_found"}


class Seen:
    """질문 하나를 처리하는 동안 LLM 호출과 DB 실행에서 난 예외."""

    def __init__(self):
        self.llm, self.db = [], []

    def llm_error_name(self) -> str | None:
        return type(self.llm[-1]).__name__ if self.llm else None

    def stop_reason(self) -> str | None:
        for e in self.llm:
            if (reason := fatal_llm_reason(e)) is not None:
                return reason
        for e in self.db:
            if is_connection_failure(e):
                return connection_reason(e)
        return None


@contextmanager
def watch():
    """with watch() as seen: 안에서 난 예외를 seen 에 모은다. 나갈 때 text2sql 을 원래대로 되돌린다."""
    seen = Seen()
    complete, run_query = text2sql.complete, text2sql.run_query

    def recorded(function, bucket):
        def wrapper(*args, **kwargs):
            try:
                return function(*args, **kwargs)
            except Exception as e:
                bucket.append(e)
                raise
        return wrapper

    text2sql.complete, text2sql.run_query = recorded(complete, seen.llm), recorded(run_query, seen.db)
    try:
        yield seen
    finally:
        text2sql.complete, text2sql.run_query = complete, run_query


def fatal_llm_reason(e: Exception) -> str | None:
    """계속해도 모두 실패할 OpenAI 오류면 사유를, 아니면 None 을 돌려준다."""
    name = type(e).__name__
    codes = {getattr(e, "code", None), getattr(e, "type", None)}
    if codes & NO_CREDIT_CODES:
        return f"OpenAI 크레딧 부족 또는 결제 문제 ({name})"
    if isinstance(e, openai.AuthenticationError) or type(e) is openai.OpenAIError:  # 뒤쪽은 API 키가 아예 없을 때다
        return f"OpenAI 인증 오류 ({name})"
    if isinstance(e, openai.PermissionDeniedError):
        return f"OpenAI 권한 오류 ({name})"
    if isinstance(e, openai.NotFoundError) or codes & BAD_SETUP_CODES:
        return f"모델 이름 또는 요청 설정 오류 ({name})"
    if isinstance(e, openai.RateLimitError):  # 바로 계속하면 다음 문항도 같은 한도에 걸린다
        return f"OpenAI 호출 한도 초과 ({name}). 잠시 기다린 뒤 이어서 실행할 것"
    # 인터넷이 끊기면 남은 문항도 모두 실패한다. SDK 에서 시간 초과는 연결 오류의 하위 종류라서 따로 뺀다 (시간 초과는 오답으로 센다)
    if isinstance(e, openai.APIConnectionError) and not isinstance(e, openai.APITimeoutError):
        return f"OpenAI 연결 오류 ({name})"
    return None


def is_connection_failure(e: Exception) -> bool:
    """DB 에 닿지 못한 오류인가. SQL 이 잘못된 오류와 구분한다.

    text2sql 의 "접속 문제" 문구를 그대로 믿지 않는다: 그 문구는 "여러 행을 돌려준 하위 질의"(21000)처럼 SQL 이 틀린 경우에도 나온다.
    그런 문항에서 멈추면 이어하기를 해도 같은 자리에서 또 멈춘다. 그래서 오류 코드(SQLSTATE)로 다시 본다.
      코드 없음, 08 접속, 28 인증, 3D 없는 DB, 57P 서버 종료, 53300 접속 수 초과
    """
    if getattr(e, "connection_invalidated", False):
        return True
    if not isinstance(e, (OperationalError, InterfaceError)):
        return False
    orig = getattr(e, "orig", None)
    code = getattr(orig, "sqlstate", None) or getattr(orig, "pgcode", None)
    return not code or code[:2] in ("08", "28", "3D") or code[:3] == "57P" or code == "53300"


def connection_reason(e: Exception) -> str:
    return f"DB 연결 오류 ({type(e).__name__})"

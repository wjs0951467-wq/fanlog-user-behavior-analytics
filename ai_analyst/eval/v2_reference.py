"""v2 의 비교용 값.

- 기본값은 사람이 DBeaver 로 확인한 verify/v2_check_results.tsv 에서 읽는다. DB 가 없어도 비교할 수 있다.
- 변형 값만 verify/v2_check.sql 을 읽기 전용 계정으로 실행해 구한다. 답변을 모두 저장한 뒤에 실행하고, 실패해도 예외를 내지 않는다.
- 기본값도 DB 에서 다시 구해 TSV 와 같은지 본다: 다르면 사람이 확인한 뒤에 데이터가 바뀐 것이다.
- 문항별로 나누는 이유: 읽기 전용 계정에는 5초 제한이 있어 20문항을 한 번에 계산하면 걸릴 수 있다.
- 가드레일(validate_sql)을 거치지 않는다: 이 SQL 은 "그런 열이 없다"를 확인하려고 information_schema 를 읽는데 가드레일이 막는다.
  모델이 쓴 SQL 이 아니라 저장소에 고정된 파일이고(churn.py 의 고정 SQL 과 같다), 계정과 연결이 읽기 전용이다.
- 변형(variant): 공통 기준이 함께 인정한 뜻(핵심 활동 12종, 탈퇴한 팬 제외, 최근 7일)으로 같은 SQL 을 다시 계산한 값이다.
  원본 파일을 고치지 않고 재료 부분만 바꿔서 만든다. 변형에서도 ref 와 check 가 같은지 확인한다.
"""
import csv
import itertools
import re
from pathlib import Path

SQL_PATH = Path(__file__).resolve().parent / "verify" / "v2_check.sql"
ANSWERS_PATH = SQL_PATH.with_name("v2_check_results.tsv")
ANSWERS_HEADER = ["q", "해석", "항목", "ref_value", "check_value"]
QUESTION_FILTER = "WHERE q BETWEEN 'H01' AND 'H20'"
BASE = "기본"
NO_DELETED, CORE, DAYS7 = "탈퇴한 팬 제외", "방문 = 핵심 활동 12종", "최근 7일"
# 문항마다 값이 달라지는 변형만 계산한다. 팬 수가 아닌 문항(H07, H12, H14, H18, H20)과 H15 는 탈퇴 기준을 바꾸지 않는다.
VARIANTS = {**{q: (NO_DELETED,) for q in ("H01", "H02", "H03", "H04", "H05", "H08", "H09", "H17")},
            "H06": (NO_DELETED, CORE), "H11": (NO_DELETED, CORE, DAYS7), "H13": (NO_DELETED, CORE), "H15": (CORE,),
            "H16": (NO_DELETED, CORE, DAYS7), "H19": (DAYS7,)}

USER_TABLES = ("dim_user", "fact_user_event", "fact_order", "fact_message_subscription", "bridge_user_artist_follow")
VISIT_EVENT = "WHERE event_name = 'session_start'"
NOT_CORE = "('sign_up', 'session_start', 'artist_view', 'artist_unfollow', 'message_subscription_cancel', 'refund')"
SHIFT_7 = {"DATE '2026-03-18'": "DATE '2026-03-25'", "DATE '2026-03-17'": "DATE '2026-03-24'", "DATE '2026-03-04'": "DATE '2026-03-18'"}


class ReferenceValueError(ValueError):
    """비교용 값을 믿을 수 없다."""


def _replace(sql: str, old: str, new: str, count: int) -> str:
    if sql.count(old) != count:  # 원본 SQL 이 바뀌어 변형을 만들 수 없는데 조용히 기본값을 쓰면 안 된다
        raise ReferenceValueError(f"v2_check.sql 에서 바꿀 자리를 찾지 못했다: {old[:40]}")
    return sql.replace(old, new)


def build_sql(sql: str, question_id: str, variant: tuple = ()) -> str:
    """한 문항만 계산하는 SQL. variant 가 있으면 재료(CTE)를 바꾼다."""
    sql = _replace(sql.replace("\r\n", "\n"), QUESTION_FILTER, f"WHERE q = '{question_id}'", 1)
    if CORE in variant:
        sql = _replace(sql, VISIT_EVENT + "\n)", f"WHERE event_name NOT IN {NOT_CORE}\n)", 2)
    if DAYS7 in variant:  # 한 번에 바꾼다: 차례로 바꾸면 3/4 -> 3/18 -> 3/25 로 두 번 바뀐다
        sql = re.sub("|".join(map(re.escape, SHIFT_7)), lambda m: SHIFT_7[m[0]], sql)
    if NO_DELETED in variant:  # 같은 이름의 CTE 로 테이블을 가린다. 안쪽은 public. 을 붙여 진짜 테이블을 읽는다
        shadows = "".join(f"{t} AS NOT MATERIALIZED (SELECT * FROM public.{t} WHERE user_id IN "
                          "(SELECT user_id FROM public.dim_user WHERE is_deleted IS NOT TRUE)),\n" for t in USER_TABLES)
        sql = _replace(sql, "\nWITH\n", "\nWITH\n" + shadows, 1)
    return sql


def variants_of(question_id: str) -> list:
    """기본(빈 튜플)과, 그 문항의 변형을 모두 조합한 것."""
    parts = VARIANTS.get(question_id, ())
    return [c for n in range(len(parts) + 1) for c in itertools.combinations(parts, n)]


def name_of(variant: tuple) -> str:
    return " + ".join(variant) or BASE


def _same(a, b) -> bool:
    if a is None or b is None:
        return False
    try:
        return abs(float(a) - float(b)) < 0.011   # 소수 둘째 자리에서 반올림한 값끼리의 차이
    except ValueError:
        return a == b


def to_values(rows) -> dict:
    """[q, 해석, 항목, ref, check] 행들을 {해석: {항목: 값(글자)}} 로 바꾼다. 두 계산이 다르면 오류."""
    values = {}
    for q, meaning, item, ref, check in rows:
        if not _same(ref, check):
            raise ReferenceValueError(f"{q} '{meaning}' 의 '{item}': 두 계산이 다르다")
        values.setdefault(meaning, {})[item] = ref
    if not values:
        raise ReferenceValueError("결과가 0행이다")
    return values


def load_answers() -> dict:
    """사람이 확인한 값. {문항: {해석: {항목: 값}}}. 파일이 없거나 두 값이 다른 줄이 있으면 오류."""
    try:
        with open(ANSWERS_PATH, encoding="utf-8-sig", newline="") as f:
            rows = list(csv.reader(f, delimiter="\t"))
    except OSError as e:
        raise ReferenceValueError(f"정답 값 파일을 읽을 수 없다: {ANSWERS_PATH.name} ({type(e).__name__})") from None
    if not rows or rows[0] != ANSWERS_HEADER or any(len(r) != len(ANSWERS_HEADER) for r in rows):
        raise ReferenceValueError(f"정답 값 파일의 모양이 다르다: {ANSWERS_PATH.name}")
    by_question = {}
    for r in rows[1:]:
        by_question.setdefault(r[0], []).append(r)
    return {q: to_values(found) for q, found in by_question.items()}


def missing_answers(questions, answers) -> list:
    """정답 값이 없는 (문항, 해석). 비어 있어야 실행한다."""
    return [f"{q.id} {key}" for q in questions for key, meaning in q.interpretations.items() if f"{key}. {meaning}" not in answers.get(q.id, {})]


def collect(question_ids, query_fn, known=None, is_connection_failure=lambda e: False) -> dict:
    """비교용 값을 모은다. 예외를 내지 않는다: 이 단계가 실패해도 이미 저장한 답변과 기본 비교는 그대로 쓸 수 있어야 한다.

    known: 전에 구해 둔 값({문항: {변형 이름: ...}}). 있는 것은 다시 구하지 않는다.
    돌려주는 값: values(기본값은 항상 TSV 의 것), skipped(구하지 못한 것과 이유), base_checked, base_differs(지금 DB 의 값이 TSV 와 다른 문항).
    """
    sql, answers, known = SQL_PATH.read_text(encoding="utf-8"), load_answers(), known or {}
    values = {q: {BASE: answers[q]} for q in question_ids}
    skipped, checked, differs, broken = [], [], [], None
    for q in question_ids:
        for variant in variants_of(q):
            name = name_of(variant)
            if variant and name in known.get(q, {}):
                values[q][name] = known[q][name]
                continue
            if broken:   # 연결이 끊겼으면 남은 것도 모두 실패한다. 하나씩 시간 초과를 기다리지 않는다
                skipped.append(f"{q} ({name}): {broken}")
                continue
            try:
                found = to_values(query_fn(build_sql(sql, q, variant))[1])
            except Exception as e:   # 오류 원문에는 접속 정보가 섞일 수 있어 종류 이름만 남긴다
                if is_connection_failure(e):
                    broken = type(e).__name__
                skipped.append(f"{q} ({name}): {type(e).__name__}")
                continue
            if variant:
                values[q][name] = found
            else:
                checked.append(q)
                if not _same_values(found, answers[q]):
                    differs.append(q)
    return {"values": values, "skipped": skipped, "base_checked": checked, "base_differs": differs}


def _same_values(a: dict, b: dict) -> bool:
    return {k: set(v) for k, v in a.items()} == {k: set(v) for k, v in b.items()} and all(_same(a[k][i], b[k][i]) for k in a for i in a[k])

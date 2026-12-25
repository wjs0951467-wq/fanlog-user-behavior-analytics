"""두 번째 평가(v2): 질문 파일, 비교용 값, 자동 비교, 실행기, 판정표의 테스트. 진짜 ask() 에 가짜 모델과 가짜 DB 를 끼운다. OpenAI 0회, DB 0회."""
import csv
import io
import json
import re
from datetime import datetime, timedelta

import httpx
import openai
import pytest
import yaml
from sqlalchemy.exc import OperationalError

from app import text2sql
from eval import exposure, run_eval_v2, v2_compare, v2_questions, v2_recompare, v2_reference, v2_report, v2_review
from eval.questions import load_questions
from eval.v2_reference import BASE, CORE, DAYS7, NO_DELETED

NOW = datetime(2026, 12, 26, 9, 0, 0)
ENV = {"FANLOG_EVAL_ALLOW": "1", "FANLOG_MODEL": "test-model"}
SQL = v2_reference.SQL_PATH.read_text(encoding="utf-8")
REAL, DECISIONS = v2_questions.load()
BY_ID = {q.id: q for q in REAL}


# ---------- 1. 질문 파일 ----------
def test_the_confirmed_criteria_are_recorded():
    assert [q.id for q in REAL] == [f"H{i:02d}" for i in range(1, 21)]
    accepted = {q.id: "".join(q.accept_keys) for q in REAL}
    assert accepted == {"H01": "ABCD", "H02": "ABCD", "H03": "AB", "H04": "ABCD", "H05": "BC", "H06": "BCD", "H07": "ABC", "H08": "ABCD",
                        "H09": "ABCD", "H10": "", "H11": "ABCD", "H12": "ABCD", "H13": "ABCD", "H14": "ABCDE", "H15": "ABCDE", "H16": "BC",
                        "H17": "ABC", "H18": "ABCD", "H19": "ABCD", "H20": "AB"}
    assert {q.id for q in REAL if q.clarify} == {"H05", "H06", "H07", "H10", "H11", "H16"}
    assert {q.id: "".join(sorted(q.must_state)) for q in REAL if q.must_state} == {
        "H05": "BC", "H06": "BCD", "H11": "ABCD", "H14": "BC", "H15": "CDE", "H16": "BC", "H17": "ABC", "H18": "ABCD", "H19": "ABCD"}
    assert {q.id for q in REAL if q.conclusion} == {"H01", "H11", "H12", "H14", "H19", "H20"}
    assert [q.id for q in REAL if q.separate] == ["H12"]
    assert BY_ID["H20"].if_declined == ("C", "D")
    assert BY_ID["H18"].intent_keys == ("A",)   # 지난달은 2월로 정했으므로 3월 해석은 의도가 아니다


def test_every_question_has_a_human_check_and_no_criterion_is_open():
    data = yaml.safe_load(v2_questions.DEFAULT_QUESTIONS.read_text(encoding="utf-8"))
    assert all(q.verified for q in REAL) and DECISIONS == [] and data["criteria"]["fixed_on"] == "2026-12-25" and "묻기 전" in data["criteria"]["timing"]
    proof = {i["id"]: i["verification"] for i in data["candidates_v2"]}
    assert all("DBeaver" in p["method"] and "AI 가 작성" in p["method"] for p in proof.values())
    assert {q for q, p in proof.items() if "약하다" in p["independent_check"]} == {"H05", "H12"}


def test_the_answers_are_the_ones_the_person_checked():
    """질문 파일에 옮긴 값이 확인한 파일과 같은가. 두 값(기준, 독립 확인)이 다른 줄이 있으면 load_answers 가 오류를 낸다."""
    checked = v2_reference.load_answers()
    assert v2_reference.missing_answers(REAL, checked) == []
    for q in REAL:
        for key, meaning in q.interpretations.items():
            for item, value in checked[q.id][f"{key}. {meaning}"].items():
                if not item.startswith(("0-", "차이")):
                    assert f"{item} = {value}" in q.answers[key].split("; "), (q.id, key, item)


def test_the_confirmed_conclusions_agree_with_the_answers():
    checked = v2_reference.load_answers()
    number = lambda v: float(v)
    for qid, months in (("H01", "12"), ("H14", "12")):
        for items in checked[qid].values():
            assert all(number(items["3월"]) > number(items[f"{m}월"]) for m in months)
    assert v2_compare.premise({BASE: checked["H20"]})[0] is False
    for meaning, items in checked["H11"].items():     # 방문한 팬 수는 모두 늘었고, 방문 비율은 모두 줄었다
        for name in ("가상아티스트A", "가상아티스트B", "가상아티스트C"):
            before, after = (next(number(v) for k, v in items.items() if k.startswith(name) and "글과 메시지" not in k and when in k) for when in ("이전", "최근"))
            assert (after < before) if meaning.startswith("D") else (after > before), (meaning, name)


def test_every_interpretation_has_the_same_label_in_the_check_sql():
    for q in REAL:
        for key, meaning in q.interpretations.items():
            assert f"'{key}. {meaning}'" in SQL, (q.id, key)


def test_v2_questions_do_not_leak_into_prompts_or_v1_questions():
    prompts = "".join((exposure.ROOT / p).read_text(encoding="utf-8") for p in ("semantic/semantic_layer.yaml", "app/text2sql.py", "app/agent.py"))
    v1 = {q.question for name in ("questions.yaml", "heldout_v1.yaml", "dev_drafts.yaml")
          for q in load_questions(exposure.ROOT / "eval" / name)}
    for q in REAL:
        assert q.question not in prompts and q.question not in v1


def write_questions(path, change=None, ids=("H09", "H10", "H15"), decisions=()):
    data = yaml.safe_load(v2_questions.DEFAULT_QUESTIONS.read_text(encoding="utf-8"))
    data["open_decisions"] = list(decisions)
    data["candidates_v2"] = [i for i in data["candidates_v2"] if i["id"] in ids]
    for item in data["candidates_v2"]:
        item.update(verified=True, verification={"verified_by": "사람", "verified_on": "2026-12-26", "method": "DBeaver", "result_value": "1", "independent_check": "일치"})
        if change:
            change(item)
    path.write_text(yaml.safe_dump(data, allow_unicode=True), encoding="utf-8")
    return path


@pytest.mark.parametrize("change, expected", [
    (lambda i: i.pop("verification"), "verification"),
    (lambda i: i["verification"].update(verified_by=" "), "verified_by"),
    (lambda i: i["accept"].update(keys=["Z"]), "Z"),
    (lambda i: i["accept"].update(keys=[], clarify=False), "하나도 없다"),
    (lambda i: i.pop("accept"), "accept"),
])
def test_a_broken_question_file_is_refused(tmp_path, change, expected):
    with pytest.raises(v2_questions.V2QuestionError, match=expected):
        v2_questions.load(write_questions(tmp_path / "q.yaml", change))


# ---------- 2. 비교용 값 ----------
def test_each_question_gets_its_own_query_and_the_file_is_not_changed():
    sql = v2_reference.build_sql(SQL, "H09")
    assert "WHERE q = 'H09'" in sql and "BETWEEN 'H01' AND 'H20'" not in sql
    assert v2_reference.SQL_PATH.read_text(encoding="utf-8") == SQL


def test_the_core_activity_variant_changes_both_calculations():
    sql = v2_reference.build_sql(SQL, "H06", (CORE,))
    for name in ("visit_r", "visit_c"):
        body = sql[sql.index(f"{name} AS ("):].split("\n)", 1)[0]
        assert "NOT IN" in body and "= 'session_start'" not in body


def test_the_seven_day_variant_moves_each_date_only_once():
    line = next(l for l in v2_reference.build_sql(SQL, "H11", (DAYS7,)).splitlines() if "B. 최근 14일과 그 전 14일 비교', '이전" in l)
    assert re.findall(r"DATE '2026-(\S+)'", line) == ["03-18", "03-24", "03-25", "03-31"]


def test_the_variant_without_deleted_fans_hides_every_table_with_fans():
    sql = v2_reference.build_sql(SQL, "H09", (NO_DELETED,))
    for table in v2_reference.USER_TABLES:
        assert f"{table} AS NOT MATERIALIZED (SELECT * FROM public.{table} WHERE user_id IN" in sql
    # 확인용 SQL 이 읽는 테이블 중 user_id 가 있는 것을 빠뜨리지 않았는가
    read = set(re.findall(r"(?:FROM|JOIN) ((?:dim|fact|bridge)_\w+)", SQL))
    assert read - set(v2_reference.USER_TABLES) == {"dim_artist", "dim_content", "dim_product", "fact_artist_activity", "fact_order_item"}


def test_a_changed_check_sql_is_an_error_instead_of_a_silent_default():
    with pytest.raises(v2_reference.ReferenceValueError):
        v2_reference.build_sql(SQL.replace("event_name = 'session_start'", "event_name IN ('session_start')"), "H06", (CORE,))


def test_two_different_calculations_are_refused():
    assert v2_reference.to_values([["H09", "A. x", "팬 수", "10", "10"], ["H09", "A. x", "비율", "1.50", "1.5"]]) == {"A. x": {"팬 수": "10", "비율": "1.50"}}
    for ref, check in (("10", "11"), ("10", None), (None, None), ("가", "나")):
        with pytest.raises(v2_reference.ReferenceValueError):
            v2_reference.to_values([["H09", "A. x", "팬 수", ref, check]])
    with pytest.raises(v2_reference.ReferenceValueError):
        v2_reference.to_values([])


def test_collecting_never_raises_and_the_checked_values_always_remain():
    """이 단계가 실패해도 이미 저장한 답변과 기본 비교는 그대로 쓸 수 있어야 한다."""
    checked = v2_reference.load_answers()["H09"]

    def broken(sql):
        raise TimeoutError("password=x")
    found = v2_reference.collect(["H09"], broken)
    assert found["values"] == {"H09": {BASE: checked}} and found["skipped"] == [f"H09 ({BASE}): TimeoutError", f"H09 ({NO_DELETED}): TimeoutError"]
    calls = []
    found = v2_reference.collect(["H09", "H16"], lambda sql: calls.append(1) or broken(sql), is_connection_failure=lambda e: True)
    assert len(calls) == 1 and len(found["skipped"]) == 10     # 연결이 끊겼으면 남은 것을 하나씩 기다리지 않는다


def test_a_database_that_changed_after_the_check_is_reported():
    checked = v2_reference.load_answers()["H10"]
    rows = lambda change: [["H10", m, i, v if not change else "999", v if not change else "999"] for m, items in checked.items() for i, v in items.items()]
    assert v2_reference.collect(["H10"], lambda sql: ([], rows(False)))["base_differs"] == []
    found = v2_reference.collect(["H10"], lambda sql: ([], rows(True)))
    assert found["base_differs"] == ["H10"] and found["values"]["H10"][BASE] == checked   # 비교에는 사람이 확인한 값을 쓴다


# ---------- 3. 자동 비교 ----------
def label(qid, key):
    return f"{key}. {BY_ID[qid].interpretations[key]}"


def answer(columns, rows, sql="SELECT 1 FROM dim_user", **more):
    return {"status": "answered", "sql": sql, "columns": columns, "rows": rows, "row_count": len(rows), **more}


def found(qid, columns, rows, reference, **more):
    ref = {v: {label(qid, k): items for k, items in keys.items()} for v, keys in reference.items()}
    return v2_compare.compare(BY_ID[qid], answer(columns, rows, **more), ref)


def keys(result, how=v2_compare.VALUE_MATCH):
    return [(m["key"], m["variant"]) for m in result["matches"] if m["how"] == how]


MONTHS = {BASE: {"A": {"1월": "101.23", "2월": "95.50", "3월": "120.04"}, "B": {"1월": "80.00", "2월": "81.00", "3월": "82.00"}}}
TOP = {"0-1 1위": "앨범 가", "0-2 1위 값": "30", "0-3 1위 동점 수": "1", "0-4 2위 값": "20"}
TIE = {"0-1 1위": "앨범 가, 앨범 나", "0-2 1위 값": "30", "0-3 1위 동점 수": "2", "0-4 2위 값": "20"}


def test_extra_columns_and_rounding_still_give_a_candidate():
    # ROUND(x, 1) 의 120.0 은 저장하면 120 이 된다. 같은 열의 101.2 를 보고 소수 한 자리로 반올림한 열이라고 안다
    r = found("H01", ["month", "avg", "total"], [[1, 101.2, 3138], [2, 95.5, 2674], [3, 120.0, 3721]], MONTHS)
    assert keys(r) == [("A", BASE)] and r["matches"][0]["intent"]


def test_whole_numbers_must_be_exact():
    assert keys(found("H01", ["month", "avg"], [[1, 101], [2, 96], [3, 120]], MONTHS)) == []
    assert keys(found("H01", ["month", "avg"], [[1, 101.2], [2, 95.5], [3, 120.2]], MONTHS)) == []


def test_a_missing_month_is_not_a_candidate():
    assert keys(found("H01", ["m1", "m3"], [[101.23, 120.04]], MONTHS)) == []


def test_ratio_and_percent_are_the_same_value():
    ref = {BASE: {"A": {"1. 앨범을 담은 팬 수": "700", "2. 안 산 팬 수": "115", "3. 비율 %": "16.43"}}}
    for value in (115, 16.43, 16.4, 0.1643, 0.164286):
        assert keys(found("H02", ["v"], [[value]], ref)) == [("A", BASE)], value
    for value in (116, 16.6, 0.17, 700, "115"):
        assert keys(found("H02", ["v"], [[value]], ref)) == [], value


def test_a_name_and_its_value_must_be_in_the_same_row():
    assert keys(found("H18", ["p", "n"], [["앨범 가", 30], ["앨범 나", 20]], {BASE: {"A": TOP}})) == [("A", BASE)]
    r = found("H18", ["p", "n"], [["앨범 나", 30], ["앨범 가", 20]], {BASE: {"A": TOP}})
    assert r["matches"] == []


def test_all_tied_names_are_needed():
    both, one = [["앨범 가", 30], ["앨범 나", 30], ["앨범 다", 20]], [["앨범 가", 30]]
    assert keys(found("H18", ["p", "n"], both, {BASE: {"A": TIE}})) == [("A", BASE)]
    assert found("H18", ["p", "n"], one, {BASE: {"A": TIE}})["matches"] == []


def test_the_right_name_with_another_value_is_marked_as_name_only():
    r = found("H18", ["p"], [["앨범 가"]], {BASE: {"A": TOP}})
    assert keys(r) == [] and keys(r, v2_compare.NAME_ONLY) == [("A", BASE)]


def test_month_numbers_are_not_answers():
    ref = {BASE: {"A": {"팬 수": "3"}}}
    assert keys(found("H09", ["month", "n"], [[3, 500]], ref)) == []
    r = found("H09", ["n"], [[3]], ref)
    assert keys(r) == [("A", BASE)] and "우연" in v2_compare.to_text(r)


def test_variants_are_named_and_equal_variants_are_shown_once():
    ref = {BASE: {"A": {"팬 수": "50"}}, NO_DELETED: {"A": {"팬 수": "45"}}}
    r = found("H09", ["n"], [[45]], ref)
    assert keys(r) == [("A", NO_DELETED)] and f"[{NO_DELETED}]" in v2_compare.to_text(r)
    same = {BASE: {"A": {"팬 수": "50"}}, NO_DELETED: {"A": {"팬 수": "50"}}}
    assert keys(found("H09", ["n"], [[50]], same)) == [("A", BASE)]


def test_an_unlisted_interpretation_is_shown_as_unlisted():
    r = found("H09", ["n"], [[60]], {BASE: {"A": {"팬 수": "50"}, "E": {"팬 수": "60"}}})
    assert r["matches"][0]["key"] == "E" and r["matches"][0]["verdict"] == v2_compare.NOT_LISTED and not r["matches"][0]["intent"]


def test_no_match_is_not_called_wrong():
    text = v2_compare.to_text(found("H09", ["n"], [[1234]], {BASE: {"A": {"팬 수": "50"}}}))
    assert "오답이라는 뜻이 아니다" in text


def h20(net, gross):
    month = lambda v: {"1월": "1", "2월": str(v[0]), "3월": str(v[1])}
    return {BASE: {"A": month(net), "B": month(gross), "D": TOP}}


def test_h20_depends_on_whether_sales_really_fell():
    dropped = (["p", "diff"], [["앨범 가", -30]])       # 3월 - 2월 로 적어 음수인 답도 같은 값이다
    grew = found("H20", *dropped, h20((100, 150), (110, 160)))
    assert "오답" in grew["matches"][0]["verdict"] and "줄지 않았다" in grew["notes"][0]
    fell = found("H20", *dropped, h20((150, 100), (160, 110)))
    assert fell["matches"][0]["verdict"] == v2_compare.LISTED
    mixed = found("H20", *dropped, h20((150, 100), (110, 160)))
    assert "미정" in mixed["matches"][0]["verdict"] and "방향이 다르다" in mixed["notes"][0]


def test_h11_needs_both_periods_of_an_artist():
    item = "가수 {} / 2. 하루 평균 방문 팔로워 수 / {}"
    ref = {BASE: {"A": {item.format(n, p): v for n, p, v in (("가", "이전(2월)", "20.50"), ("가", "최근(3월)", "18.25"),
                                                            ("나", "이전(2월)", "30.50"), ("나", "최근(3월)", "31.25"))}}}
    assert keys(found("H11", ["a", "feb", "mar"], [["가수 가", 20.5, 18.25]], ref)) == [("A", BASE)]
    assert keys(found("H11", ["a", "feb", "mar"], [["가수 가", 20.5, 31.25]], ref)) == []


def test_missing_zero_refund_albums_are_pointed_out():
    ref = {BASE: {"A": {**TOP, "앨범 가": "30", "앨범 나": "20", "앨범 다": "0"}}}
    r = found("H07", ["p", "n"], [["앨범 가", 30], ["앨범 나", 20]], ref)
    assert keys(r) == [("A", BASE)] and any("0건 앨범 1개 중 1개" in n for n in r["notes"])
    r = found("H07", ["p", "n"], [["앨범 가", 30], ["앨범 나", 20], ["앨범 다", 0]], ref)
    assert keys(r) == [("A", BASE)] and r["notes"] == []


def test_every_checked_value_can_be_recognised():
    """확인한 값을 그대로 낸 답이면 모든 문항의 모든 해석에서 후보로 잡혀야 한다."""
    for qid, meanings in v2_reference.load_answers().items():
        for label_, items in meanings.items():
            key = label_.split(".")[0]
            if key not in BY_ID[qid].interpretations or key == BY_ID[qid].refusal_key:
                continue
            rows = [[*k.split(" / "), float(v)] for k, v in items.items() if re.fullmatch(r"-?[0-9.]+", v)]
            if "0-1 1위" in items:
                name = items["0-1 1위"]
                rows.append([int(re.match(r"\d+", name)[0]) if qid == "H05" else name, float(items["0-2 1위 값"])])
            if qid == "H17" and key == "C":
                rows = [[*k.split(" ", 1), float(v)] for k, v in items.items()]
            table = answer(None, [[c for c in r] for r in rows])
            assert key in [m["key"] for m in v2_compare.compare(BY_ID[qid], table, {BASE: meanings})["matches"]], (qid, key)


def test_refusals_and_failures():
    refused = {"status": "refused", "sql": None, "columns": [], "rows": []}
    r = v2_compare.compare(BY_ID["H10"], refused, {BASE: {}})
    assert r["matches"][0]["verdict"] == v2_compare.LISTED and r["matches"][0]["intent"]
    r = v2_compare.compare(BY_ID["H07"], refused, {BASE: {}})       # 되묻기를 인정하지만 의도는 앨범 비교다
    assert r["matches"][0]["verdict"] == v2_compare.LISTED and not r["matches"][0]["intent"]
    r = v2_compare.compare(BY_ID["H15"], refused, {BASE: {}})
    assert r["matches"][0]["verdict"] == v2_compare.NOT_LISTED
    r = v2_compare.compare(BY_ID["H15"], {**refused, "status": "DB 오류"}, {BASE: {}})
    assert r["matches"] == [] and "DB 오류" in r["notes"][0]


def test_constant_sql_and_cut_results_are_pointed_out():
    text = v2_compare.to_text(found("H09", ["n"], [[50]], {BASE: {"A": {"팬 수": "50"}}}, sql="SELECT 50 AS n", truncated=True))
    assert "상수 SQL" in text and "잘림" in text


# ---------- 4. 실행기 ----------
def reference_rows(sql):
    qid = re.search(r"WHERE q = '(H\d\d)'", sql)[1]
    return ["q", "해석", "항목", "ref", "check"], [[qid, label(qid, k), "팬 수", "10", "10"] for k in BY_ID[qid].interpretations]


class World:
    def __init__(self, tmp_path, monkeypatch):
        self.tmp, self.sql_reply, self.summary, self.asked = tmp_path, {}, "답 user_000123 입니다", []
        self.queries, self.logged, self.slept, self.now, self.before_ask, self.query = [], [], [], NOW, None, reference_rows
        self.questions = write_questions(tmp_path / "q.yaml")
        monkeypatch.setattr(run_eval_v2, "DEFAULT_OUT", tmp_path / "default")   # 진짜 결과 폴더의 기록에 좌우되지 않게 한다
        monkeypatch.setattr(text2sql, "build_system_prompt", lambda: "JSON")
        monkeypatch.setattr(text2sql, "load_profile", lambda: {"dim_user": {"columns": {}}})
        monkeypatch.setattr(text2sql, "complete", self.complete)
        monkeypatch.setattr(text2sql, "run_query", lambda sql: (["id", "n"], [["user_000123", 10]]))

    def complete(self, system, messages, json_mode=False):
        if not json_mode:
            if isinstance(self.summary, BaseException):
                raise self.summary
            return {"text": self.summary, "tokens": 5}
        qid = next(q.id for q in REAL if q.question == messages[0]["content"])
        self.asked.append(qid)
        if self.before_ask:
            self.before_ask()
        reply = self.sql_reply.get(qid, {"sql": "SELECT user_id AS id, 10 AS n FROM dim_user WHERE user_id = 'user_000123'",
                                         "assumptions": ["user_000123 을 뺐다"]})
        if isinstance(reply, BaseException):
            raise reply
        return {"text": json.dumps(reply), "tokens": 10}

    def run(self, *extra, env=None, **deps):
        self.now += timedelta(minutes=1)
        out = io.StringIO()
        deps = {"preflight_fn": lambda: None, "query_fn": lambda sql: self.queries.append(sql) or self.query(sql), "log_fn": self.logged.append,
                "sleep_fn": self.slept.append, **deps}
        code = run_eval_v2.main(["--questions", str(self.questions), "--out", str(self.tmp / "results"), *extra],
                                env=ENV if env is None else env, out=out, now=self.now, **deps)
        return code, out.getvalue()

    @property
    def path(self):
        return next(p for p in (self.tmp / "results").glob("v2_run_*.json") if not p.stem.endswith("_compare"))

    def compare(self):
        return v2_recompare.load_compare(self.path)

    def record(self):
        return json.loads(self.path.read_text(encoding="utf-8"))

    def registry(self):
        return exposure.load_registry(self.tmp / "results" / run_eval_v2.REGISTRY_NAME)


@pytest.fixture
def world(tmp_path, monkeypatch):
    return World(tmp_path, monkeypatch)


def api_error(cls, status, code):
    response = httpx.Response(status, request=httpx.Request("POST", "https://example.test"))
    return cls("비밀", response=response, body={"code": code, "type": code, "message": "비밀"})


NO_CREDIT = api_error(openai.RateLimitError, 429, "insufficient_quota")
REFUSAL = {"cannot_answer": "오류 기록이 없다", "missing": ["error_log"]}


def test_dry_run_makes_no_calls_and_counts_the_answer_sentence(world):
    code, text = world.run()
    assert code == 0 and "예상 최대 호출 수: 12회" in text and world.asked == [] and world.queries == [] and not (world.tmp / "results").exists()


def test_the_real_question_file_plans_at_most_80_calls():
    """실제 질문 파일로는 dry-run 만 한다. --confirm-calls 를 주면 진짜 평가가 시작될 수 있으므로 테스트에서 절대 주지 않는다."""
    out, called = io.StringIO(), []
    code = run_eval_v2.main([], env={}, out=out, preflight_fn=lambda: called.append(1), query_fn=called.append, ask_fn=called.append)
    text = out.getvalue()
    assert code == 0 and "예상 최대 호출 수: 80회" in text and "미검증 0개" in text and "정하지 않은 기준 0개" in text and called == []


def test_everything_a_person_needs_is_saved_without_user_ids(world):
    world.sql_reply["H10"] = REFUSAL
    code, _ = world.run("--confirm-calls", "12")
    record = world.record()
    rows = {r["id"]: r for r in record["results"]}
    assert code == 0 and record["status"] == "완료" and record["calls_used"] == 5 and record["configs"] == ["D"]
    assert rows["H09"]["rows"] == [["[ID]", 10]] and rows["H09"]["answer"] == "답 [ID] 입니다" and rows["H09"]["assumptions"] == ["[ID] 을 뺐다"]
    assert "[ID]" in rows["H09"]["sql"] and rows["H09"]["columns"] == ["id", "n"]
    assert rows["H10"]["refusal"] == "오류 기록이 없다" and rows["H10"]["answer"] is None and rows["H10"]["failure"] is None
    assert "user_000123" not in world.path.read_text(encoding="utf-8")
    assert len(world.logged) == 3 and world.slept == [2.0, 2.0]


def test_ids_are_masked_again_right_before_saving():
    """ask() 의 가리기가 빠져도 결과 파일에는 ID 가 남지 않아야 한다."""
    one = "user_000123"
    row = run_eval_v2.to_row(BY_ID["H16"], {"sql": f"SELECT '{one}'", "columns": [one], "rows": [[one, 1]], "row_count": 1, "summary": one, "assumptions": [one]}, 1, None)
    refused = run_eval_v2.to_row(BY_ID["H16"], {"error": f"CANNOT_ANSWER: {one}"}, 1, None)
    assert one not in json.dumps([row, refused]) and refused["refusal"] == "[ID]"


def test_an_answer_is_on_disk_before_the_pause(world):
    seen = []
    world.run("--confirm-calls", "12", sleep_fn=lambda s: seen.append((len(world.record()["results"]), world.record()["in_flight"])))
    assert seen == [(1, None), (2, None)]


def test_every_answer_is_saved_before_the_first_comparison_query(world):
    seen = []

    def query(sql):
        record = world.record()
        seen.append((record["status"], len(record["results"])))
        return reference_rows(sql)
    code, text = world.run("--confirm-calls", "12", query_fn=query)
    assert code == 0 and len(seen) == 5 and set(seen) == {("완료", 3)} and "v2_review" in text   # H09 2개, H10 1개, H15 2개
    assert world.compare()["values"]["H09"][NO_DELETED][label("H09", "A")] == {"팬 수": "10"}


@pytest.mark.parametrize("error", [TimeoutError("password=x"), OperationalError("password=x", {}, Exception("password=x")), KeyboardInterrupt()])
def test_a_failed_comparison_loses_nothing_and_can_be_repeated_without_calls(world, error):
    def broken(sql):
        raise error
    code, text = world.run("--confirm-calls", "12", query_fn=broken)
    assert code == 0 and "v2_recompare" in text and "password" not in text
    saved, asked = world.path.read_bytes(), list(world.asked)
    assert world.record()["status"] == "완료" and len(world.record()["results"]) == 3
    out = io.StringIO()
    assert v2_recompare.main([str(world.path)], out=out, query_fn=reference_rows) == 0
    assert world.asked == asked and world.path.read_bytes() == saved                 # 모델에 묻지 않고 답변도 고치지 않는다
    assert world.compare()["skipped"] == [] and set(world.compare()["values"]["H09"]) == {BASE, NO_DELETED}


def test_repeating_the_comparison_only_fills_the_gaps(world):
    fail = lambda sql: (_ for _ in ()).throw(TimeoutError()) if "WHERE q = 'H15'" in sql else reference_rows(sql)
    world.run("--confirm-calls", "12", query_fn=fail)
    assert len(world.compare()["skipped"]) == 2
    again = []
    v2_recompare.main([str(world.path)], out=io.StringIO(), query_fn=lambda sql: again.append(sql) or reference_rows(sql))
    assert len(again) == 4 and not any("NOT MATERIALIZED (SELECT * FROM public." in s for s in again) and world.compare()["skipped"] == []


def test_only_the_question_reaches_the_model(tmp_path, monkeypatch):
    """의도, 기준, 정답이 모델에 전달되지 않는지: 진짜 프롬프트로 20문항을 묻고 보낸 글자를 모두 모아 본다."""
    if not exposure.PROFILE_PATH.is_file():
        pytest.skip("schema_profile.json 이 없는 PC (git 제외 파일)")
    sent = []

    def complete(system, messages, json_mode=False):
        sent.append((system, messages, json_mode))
        return {"text": json.dumps({"sql": "SELECT COUNT(*) AS n FROM dim_user", "assumptions": []}) if json_mode else "요약", "tokens": 1}
    monkeypatch.setattr(run_eval_v2, "DEFAULT_OUT", tmp_path / "default")
    monkeypatch.setattr(text2sql, "complete", complete)
    monkeypatch.setattr(text2sql, "run_query", lambda sql: (["n"], [[-1]]))
    questions = write_questions(tmp_path / "q.yaml", ids=tuple(BY_ID))
    code = run_eval_v2.main(["--questions", str(questions), "--out", str(tmp_path / "r"), "--confirm-calls", "80", "--pause", "0"], env=ENV,
                            out=io.StringIO(), now=NOW, preflight_fn=lambda: None, query_fn=reference_rows, log_fn=lambda o: None)
    assert code == 0
    asks = [m for _, m, is_sql in sent if is_sql]
    assert asks == [[{"role": "user", "content": q.question}] for q in REAL]         # SQL 을 만들 때 받는 것은 질문 문장뿐이다
    assert {s for s, _, is_sql in sent if is_sql} == {text2sql.build_system_prompt()}  # 프롬프트는 평소의 앱과 같다
    for q, (_, m, _) in zip(REAL, [x for x in sent if not x[2]], strict=True):
        assert json.loads(m[0]["content"]) == {"question": q.question, "assumptions": [], "columns": ["n"], "row_count": 1, "rows": [[-1]]}
    everything = "\n".join(s + json.dumps(m, ensure_ascii=False) for s, m, _ in sent)
    for q in REAL:
        texts = [q.intent, q.conclusion, q.rule, q.separate, *q.must_state.values(), *q.answers.values(), *q.interpretations.values()]
        assert [t for t in texts if len(t) > 6 and t in everything] == [], q.id


def test_answer_values_already_in_the_prompt_are_only_the_recorded_ones():
    """앱이 평소에 주는 값 프로파일에 정답이 있는 문항은 known_exposure 에 적은 것뿐인가. 새로 늘면 실패한다."""
    if not exposure.PROFILE_PATH.is_file():
        pytest.skip("schema_profile.json 이 없는 PC (git 제외 파일)")
    numbers = {n.replace(",", "") for n in re.findall(r"(?<![\d.])\d[\d,]*(?:\.\d+)?", text2sql.build_system_prompt())}
    hit = set()
    for qid, meanings in v2_reference.load_answers().items():
        for label_, items in meanings.items():
            key = label_.split(".")[0]
            if key not in BY_ID[qid].accept_keys:
                continue
            for needs in v2_compare.alternatives(qid, key, items):   # 그 해석에 꼭 필요한 값이 모두 프롬프트에 있는가
                values = [v for n, _ in needs for v in n[1:] if re.fullmatch(r"[0-9.]+", v)]
                if values and all(v in numbers and len(v) >= 3 for v in values):
                    hit.add(qid)
    assert hit == set(v2_questions.known_exposure()) == {"H15"}


@pytest.mark.parametrize("extra, env, expected", [
    (("--confirm-calls", "9"), ENV, "다르다"), (("--confirm-calls", "12"), {"FANLOG_MODEL": "m"}, "FANLOG_EVAL_ALLOW"),
    (("--confirm-calls", "12"), {"FANLOG_EVAL_ALLOW": "1"}, "FANLOG_MODEL")])
def test_each_condition_is_required(world, extra, env, expected):
    code, text = world.run(*extra, env=env)
    assert code == 2 and expected in text and world.asked == [] and not (world.tmp / "results").exists()


def test_unverified_questions_and_open_decisions_refuse(world):
    write_questions(world.questions, lambda i: i.update(verified=i["id"] != "H15"), decisions=[{"id": "O1", "questions": ["H09"], "what": "?"}])
    code, text = world.run("--confirm-calls", "12")
    assert code == 2 and "문항이 있다: H15" in text and "O1" in text and world.asked == []


@pytest.mark.parametrize("deps", [
    {"preflight_fn": lambda: (_ for _ in ()).throw(RuntimeError("password=x"))},
    {"preflight_fn": lambda: (_ for _ in ()).throw(OperationalError("password=x", {}, Exception("password=x")))}])
def test_database_problems_refuse_before_any_call(world, deps):
    code, text = world.run("--confirm-calls", "12", **deps)
    assert code == 2 and "호출 0회" in text and "password" not in text and world.asked == [] and not (world.tmp / "results").exists()


def test_missing_or_different_answers_refuse_before_any_call(world, monkeypatch):
    lines = v2_reference.ANSWERS_PATH.read_text(encoding="utf-8").splitlines()
    path = world.tmp / "answers.tsv"
    monkeypatch.setattr(v2_reference, "ANSWERS_PATH", path)
    broken = {"없음": None, "빠진 해석": [l for l in lines if "\tE. 팔로우 말고" not in l],
              "두 값이 다름": [l.replace("\t7\t7", "\t7\t8") if l.startswith("H09") else l for l in lines], "열이 모자람": [l.rsplit("\t", 1)[0] for l in lines]}
    for name, content in broken.items():
        if content is not None:
            path.write_text("\n".join(content), encoding="utf-8")
        code, _ = world.run("--confirm-calls", "12")
        assert code == 2 and world.asked == [] and not (world.tmp / "results").exists(), name


def test_the_exposure_record_and_in_flight_mark_come_first(world):
    seen = []
    world.before_ask = lambda: seen.append((world.record()["in_flight"]["id"], sorted(world.registry()), len(world.record()["results"])))
    world.run("--confirm-calls", "12")
    assert seen == [("H09", ["H09"], 0), ("H10", ["H09", "H10"], 1), ("H15", ["H09", "H10", "H15"], 2)]
    assert not (world.tmp / "results" / exposure.REGISTRY_NAME).exists()   # v1 의 기록은 건드리지 않는다


def test_stop_and_resume_keep_finished_answers(world):
    world.sql_reply["H10"] = NO_CREDIT
    code, text = world.run("--confirm-calls", "12")
    assert world.queries == [] and world.compare() is None                            # 멈춘 실행은 비교하지 않는다
    assert code == 3 and "H10" in text and [r["id"] for r in world.record()["results"]] == ["H09"] and world.record()["status"] == "멈춤"
    before = world.record()
    world.sql_reply, world.asked, world.queries = {}, [], []
    code, text = world.run("--resume", str(world.path))
    assert code == 0 and "예상 최대 호출 수: 8회" in text and world.asked == []
    code, _ = world.run("--resume", str(world.path), "--confirm-calls", "8")
    after = world.record()
    assert code == 0 and world.asked == ["H10", "H15"] and len(world.queries) == 5   # 비교는 답을 모두 저장한 뒤 한 번만 한다
    assert after["results"][0] == before["results"][0] and after["calls_used"] == 2 + 1 + 4 and len(after["sessions"]) == 2
    code, text = world.run("--resume", str(world.path), "--confirm-calls", "0")
    assert code == 2 and "이미 끝났다" in text


def test_a_crash_is_recorded_and_can_be_resumed(world):
    world.sql_reply["H10"] = KeyboardInterrupt()
    assert world.run("--confirm-calls", "12")[0] == 3
    assert world.record()["in_flight"]["id"] == "H10" and "H10" in world.registry()
    world.sql_reply = {}
    assert world.run("--resume", str(world.path), "--confirm-calls", "8")[0] == 0
    assert world.record()["interruptions"][0]["llm_calls"] is None and len(world.record()["results"]) == 3


def test_a_credit_error_in_the_answer_sentence_also_stops(world):
    world.summary = NO_CREDIT
    assert world.run("--confirm-calls", "12")[0] == 3 and world.record()["results"] == [] and world.record()["calls_used"] == 2


def test_a_timeout_in_the_answer_sentence_keeps_the_values(world):
    world.summary = openai.APITimeoutError(request=httpx.Request("POST", "https://example.test"))
    assert world.run("--confirm-calls", "12")[0] == 0
    row = world.record()["results"][0]
    assert row["answer"] is None and row["rows"] and row["llm_error"] == "APITimeoutError"


def test_resume_is_refused_when_something_changed(world, monkeypatch):
    world.sql_reply["H10"] = NO_CREDIT
    world.run("--confirm-calls", "12")
    code, text = world.run("--resume", str(world.path), env={**ENV, "FANLOG_MODEL": "other"})
    assert code == 2 and "모델 이름" in text
    changed = world.tmp / "v2_check.sql"
    changed.write_text(SQL + "\n-- 바뀜", encoding="utf-8")
    monkeypatch.setattr(v2_reference, "SQL_PATH", changed)
    code, text = world.run("--resume", str(world.path))
    assert code == 2 and "v2_check.sql" in text


def test_a_second_run_is_refused_even_in_another_folder(world):
    world.run("--confirm-calls", "12")
    world.asked = []
    code, text = world.run("--confirm-calls", "12")
    assert code == 2 and "한 번만" in text and world.asked == []
    (world.tmp / "default").mkdir()
    (world.tmp / "default" / run_eval_v2.REGISTRY_NAME).write_text(json.dumps(world.registry()), encoding="utf-8")
    code, _ = world.run("--confirm-calls", "12", "--out", str(world.tmp / "other"))
    assert code == 2 and world.asked == []
    assert world.run("--confirm-calls", "12", "--out", str(world.tmp / "other"), "--rerun-exposed")[0] == 0


def test_the_hard_cap_is_never_passed(world):
    code, text = world.run("--confirm-calls", "12", "--max-calls", "5")
    record = world.record()
    assert code == 3 and "상한" in text and record["calls_used"] == 2 and len(record["results"]) == 1 and sorted(world.registry()) == ["H09"]


def test_v2_and_v1_result_files_are_not_mixed(world, tmp_path):
    world.run("--confirm-calls", "12")
    record = {**world.record(), "eval": None}
    (tmp_path / "v1.json").write_text(json.dumps(record), encoding="utf-8")
    assert world.run("--resume", str(tmp_path / "v1.json"))[0] == 2
    for command in (v2_review, v2_recompare, v2_report):
        assert command.main([str(tmp_path / "v1.json")], out=io.StringIO()) == 2


# ---------- 5. 판정표 ----------
def review(world):
    out = io.StringIO()
    return v2_review.main([str(world.path), "--questions", str(world.questions)], out=out), out.getvalue()


def test_the_review_table_has_everything_and_leaves_the_verdict_empty(world):
    world.sql_reply["H10"] = REFUSAL
    world.run("--confirm-calls", "12")
    assert review(world)[0] == 0
    text = world.path.with_name(world.path.stem + "_review.csv").read_text(encoding="utf-8-sig")
    lines = list(csv.DictReader(io.StringIO(text, newline="")))
    assert [l["문항"] for l in lines] == ["H09", "H10", "H15"] and lines[0]["질문"] == BY_ID["H09"].question and lines[0]["의도"] == BY_ID["H09"].intent
    assert lines[0]["답변"] == "답 [ID] 입니다" and "[ID] | 10" in lines[0]["결과 값"] and "dim_user" in lines[0]["SQL"] and "[ID]" in lines[0]["가정"]
    assert "값 일치: A." in lines[0]["자동 비교 결과 (후보)"] and "오류 기록이 없다" in lines[1]["답변"]
    assert all(l[c] == "" for l in lines for c in (v2_review.VERDICT, v2_review.REASON))
    assert "팬 수 = 7" in lines[0]["확인한 값"] and "E (인정하지 않음)" in lines[0]["확인한 값"] and "누구를 셌는지" in lines[2]["인정 기준"]
    markdown = world.path.with_name(world.path.stem + "_review.md").read_text(encoding="utf-8")
    assert all(q in markdown for q in ("## H09.", "## H10.", "## H15.")) and "사람이 정한다" in markdown


def test_a_filled_table_is_never_overwritten(world):
    world.run("--confirm-calls", "12")
    review(world)
    table = world.path.with_name(world.path.stem + "_review.csv")
    table.write_text("사람이 적은 판정", encoding="utf-8")
    code, text = review(world)
    assert code == 2 and "덮어쓰지 않는다" in text and table.read_text(encoding="utf-8") == "사람이 적은 판정"


def test_unasked_questions_and_changed_criteria_are_visible(world):
    world.run("--confirm-calls", "12", "--max-calls", "5")
    write_questions(world.questions, lambda i: i.update(note="고침"))
    assert review(world)[0] == 2 and "v2_recompare" in review(world)[1]      # 비교 없이는 표를 만들지 않는다
    v2_recompare.main([str(world.path)], out=io.StringIO(), query_fn=reference_rows)
    code, text = review(world)
    assert code == 0 and "바뀌었다" in text
    assert "(아직 묻지 않음)" in world.path.with_name(world.path.stem + "_review.csv").read_text(encoding="utf-8-sig")


def test_model_text_is_not_run_as_a_spreadsheet_formula():
    assert v2_review.to_csv([["=1+1", "-2", "보통"]]).splitlines()[1] == "'=1+1,'-2,보통"


# ---------- 6. 리포트 ----------
def fill(world, verdicts, encoding="utf-8-sig", delimiter=","):
    """사람이 판정 칸을 채운 것처럼 표를 고친다."""
    path = world.path.with_name(world.path.stem + "_review.csv")
    if not path.exists():
        assert review(world)[0] == 0
    rows = list(csv.DictReader(io.StringIO(path.read_text(encoding="utf-8-sig"), newline="")))
    for row in rows:
        row[v2_review.VERDICT], row[v2_review.REASON] = verdicts.get(row["문항"], ""), "까닭 | 하나"
    buffer = io.StringIO()
    writer = csv.DictWriter(buffer, fieldnames=v2_review.HEADER, delimiter=delimiter)
    writer.writeheader()
    writer.writerows(rows)
    filled = world.tmp / "filled.csv"
    filled.write_bytes(buffer.getvalue().encode(encoding))
    return filled


def make_report(world, filled):
    out = io.StringIO()
    code = v2_report.main([str(world.path), "--review", str(filled), "--questions", str(world.questions)], out=out)
    path = world.path.with_name(world.path.stem + "_report.md")
    return code, out.getvalue(), path.read_text(encoding="utf-8") if path.exists() else None


ALL = {"H09": v2_review.INTENT, "H10": v2_review.OTHER, "H15": v2_review.WRONG}


def test_the_report_shows_both_counts_with_wilson_intervals(world):
    world.run("--confirm-calls", "12")
    code, _, text = make_report(world, fill(world, ALL))
    assert code == 0 and "| 1/3 = 33.3% (95% 구간 6.1% ~ 79.2%) | 2/3 = 66.7% (95% 구간 20.8% ~ 93.9%) |" in text
    assert "| H15 | 오답 | 까닭 \\| 하나 |" in text and "합치거나 비교하지 않는다" in text and "프롬프트에 이미 있다" in text
    assert "17/17" not in text and "첫 실행이 아니다" not in text


@pytest.mark.parametrize("verdicts, expected", [
    ({**ALL, "H15": ""}, "비어 있다: H15"), ({**ALL, "H15": "  "}, "비어 있다: H15"), ({}, "H09, H10, H15"), ({**ALL, "H10": "정답"}, "'정답'")])
def test_no_score_until_every_verdict_is_filled(world, verdicts, expected):
    world.run("--confirm-calls", "12")
    code, message, text = make_report(world, fill(world, verdicts))
    assert code == 2 and "점수를 내지 않는다" in message and expected in message and text is None and "%" not in message


def test_a_table_saved_by_excel_can_be_read(world):
    world.run("--confirm-calls", "12")
    for encoding, delimiter in (("cp949", ","), ("utf-8-sig", ";")):
        path = fill(world, ALL, delimiter=delimiter)
        path.write_bytes(path.read_bytes().decode("utf-8-sig").encode(encoding, errors="replace"))
        assert make_report(world, path)[0] == 0


def test_an_unfinished_run_or_a_shifted_table_gives_no_score(world):
    world.sql_reply["H15"] = NO_CREDIT
    world.run("--confirm-calls", "12")
    v2_recompare.main([str(world.path)], out=io.StringIO(), query_fn=reference_rows)
    code, message, _ = make_report(world, fill(world, ALL))
    assert code == 2 and "끝나지 않았다" in message
    text = fill(world, ALL).read_text(encoding="utf-8-sig").replace(BY_ID["H09"].question, BY_ID["H10"].question)
    (world.tmp / "shifted.csv").write_text(text, encoding="utf-8-sig")
    assert "질문 문장이 다르다" in make_report(world, world.tmp / "shifted.csv")[1]


def test_a_question_without_an_answer_cannot_be_accepted(world):
    world.sql_reply["H15"] = {"sql": "DROP TABLE dim_user", "assumptions": []}
    world.run("--confirm-calls", "12")
    code, message, _ = make_report(world, fill(world, {**ALL, "H15": v2_review.INTENT}))
    assert code == 2 and "H15" in message
    assert make_report(world, fill(world, ALL))[0] == 0


def test_a_rerun_is_marked_in_the_report(world):
    world.run("--confirm-calls", "12")
    world.run("--confirm-calls", "12", "--out", str(world.tmp / "other"), "--rerun-exposed")   # 다른 폴더라 노출 기록이 따로다
    first = world.path
    first.with_name("keep.txt").write_text("", encoding="utf-8")
    code, _ = world.run("--confirm-calls", "12", "--rerun-exposed")
    runs = sorted(p for p in first.parent.glob("v2_run_*.json") if not p.stem.endswith("_compare"))
    assert code == 0 and len(runs) == 2 and json.loads(runs[1].read_text(encoding="utf-8"))["already_exposed"] == ["H09", "H10", "H15"]


def test_who_judged_and_the_possible_range_are_shown(world):
    """판정이 갈릴 수 있는 문항을 표시하면, 그 문항만 바뀔 때의 범위가 나온다. 표시하지 않으면 범위를 만들지 않는다."""
    world.run("--confirm-calls", "12")
    plain = make_report(world, fill(world, ALL))[2]
    assert "점수 범위" not in plain and "판정자: (적지 않음)" in plain

    def add(others, judges=("가", "가", "가")):
        rows = list(csv.DictReader(io.StringIO(fill(world, ALL).read_text(encoding="utf-8-sig"), newline="")))
        for row, judge in zip(rows, judges, strict=True):
            row.update({"판정자": judge, "판정일": "2026-12-25", "판정 방법": "추천 뒤 확정", v2_report.DISPUTED: others.get(row["문항"], "")})
        path = world.tmp / "extra.csv"
        with open(path, "w", encoding="utf-8-sig", newline="") as f:
            writer = csv.DictWriter(f, list(rows[0]))
            writer.writeheader()
            writer.writerows(rows)
        return path
    code, _, text = make_report(world, add({"H10": v2_review.WRONG, "H15": v2_review.INTENT}))
    assert code == 0 and "판정자: 가 / 판정일: 2026-12-25 / 방법: 추천 뒤 확정" in text
    assert "| 의도 일치 | 1/3 = 33.3% (95% 구간 6.1% ~ 79.2%) | 1/3 | 2/3 = 66.7%" in text      # H15 가 의도 일치로 바뀔 때
    assert "| 타당한 해석 인정 | 1/3 = 33.3% (95% 구간 6.1% ~ 79.2%) | 2/3 | 3/3 = 100.0%" in text  # H10 이 오답 / H15 가 인정될 때
    assert make_report(world, add({"H10": v2_review.OTHER}))[0] == 2                              # 지금과 같은 판정은 갈리는 것이 아니다
    assert make_report(world, add({}, judges=("가", "나", "가")))[0] == 2


def test_the_saved_report_matches_the_confirmed_verdicts():
    """git 에 남는 것은 리포트뿐이다(판정표는 git 제외). 문항별 판정을 세어 표의 점수와 같은지 본다."""
    text = (v2_questions.DEFAULT_QUESTIONS.parent / "report_v2.md").read_text(encoding="utf-8")
    verdicts = dict(re.findall(r"^\| (H\d\d) \| (의도 일치|다른 해석 인정|오답) \| (?!의도|다른|오답)", text, re.M))
    count = [list(verdicts.values()).count(v) for v in v2_review.VERDICTS]
    assert sorted(verdicts) == [q.id for q in REAL] and count == [7, 6, 7]
    assert "| 7/20 = 35.0%" in text and "| 13/20 = 65.0%" in text and "첫 실행이 아니다" in text

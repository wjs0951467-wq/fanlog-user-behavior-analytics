"""중간 저장, 이어하기, 시작 전 점검, 멈춤 조건의 테스트. 진짜 ask() 에 가짜 모델과 가짜 DB 를 끼운다. OpenAI 호출 0회, DB 접속 0회."""
import io
import json
from datetime import datetime, timedelta

import httpx
import openai
import pytest
import yaml
from sqlalchemy.exc import InterfaceError, OperationalError, ProgrammingError

from app import text2sql
from eval import ablation, checkpoint, exposure, files, grading, report, run_eval, stop_rules
from eval.questions import load_questions

NOW = datetime(2026, 12, 26, 9, 0, 0)
ENV = {run_eval.ALLOW_ENV: "1", "FANLOG_MODEL": "test-model"}
SECRET = "sk-SECRET host=db.internal password=hunter2"
GOOD = json.dumps({"sql": "SELECT COUNT(*) AS n FROM dim_user", "assumptions": []})


def api_error(cls, status, code=None):
    response = httpx.Response(status, request=httpx.Request("POST", "https://example.test"))
    return cls(SECRET, response=response, body={"code": code, "type": code, "message": SECRET})


def timeout_error():
    return openai.APITimeoutError(request=httpx.Request("POST", "https://example.test"))


def db_error(sqlstate=None, cls=OperationalError):
    orig = Exception(SECRET)
    orig.sqlstate = sqlstate
    return cls("SELECT 1", {}, orig)


NO_CREDIT = api_error(openai.RateLimitError, 429, "insufficient_quota")
BAD_KEY = api_error(openai.AuthenticationError, 401, "invalid_api_key")


class World:
    """가짜 모델, 가짜 DB, 가짜 로그. model 과 db 는 {질문: 예외 또는 값}, 한 번 쓰면 없어지지 않는다."""

    def __init__(self, tmp_path, monkeypatch):
        self.tmp, self.model, self.db_error, self.reference_error = tmp_path, {}, None, None
        self.asked, self.logged, self.preflight_error, self.before_ask = [], [], None, None
        self.now, self.slept = NOW, []
        monkeypatch.setattr(text2sql, "build_system_prompt", lambda: "JSON")
        monkeypatch.setattr(text2sql, "load_profile", lambda: {"dim_user": {"columns": {"user_id": {"type": "text"}}}})
        monkeypatch.setattr(ablation, "build_prompt", lambda config: "JSON")
        monkeypatch.setattr(text2sql, "complete", self.complete)
        monkeypatch.setattr(text2sql, "run_query", self.run_query)

    def complete(self, system, messages, json_mode=False):
        question = messages[0]["content"]
        self.asked.append(question)
        if self.before_ask:
            self.before_ask()
        reply = self.model.get(question, GOOD)
        if isinstance(reply, BaseException):
            raise reply
        return {"text": reply, "tokens": 10}

    def run_query(self, sql):
        if self.db_error:
            raise self.db_error
        return ["n"], [[10]]

    def reference(self, sql):
        if self.reference_error:
            raise self.reference_error
        return ["n"], [[10]]

    def preflight(self):
        if self.preflight_error:
            raise self.preflight_error

    def questions(self, *ids, split="heldout"):
        verification = {"verified_by": "사람", "verified_on": "2026-12-25", "method": "t", "result_value": "10", "independent_check": "일치"}
        items = [{"id": i, "question": i, "category": "단순 집계", "split": split, "expected_kind": "scalar", "verified": True,
                  "source": "t", "reference_sql": "SELECT COUNT(*) FROM dim_user", "verification": verification} for i in ids]
        (self.tmp / "q.yaml").write_text(yaml.safe_dump({"questions": items}, allow_unicode=True), encoding="utf-8")

    def run(self, *extra, configs="A", env=None):
        self.now += timedelta(minutes=1)
        out = io.StringIO()
        code = run_eval.main(["--questions", str(self.tmp / "q.yaml"), "--configs", configs, "--out", str(self.tmp / "results"), *extra],
                             env=ENV if env is None else env, out=out, now=self.now, reference_fn=self.reference,
                             log_fn=self.logged.append, preflight_fn=self.preflight,
                             sleep_fn=self.slept.append)   # 실제로 기다리지 않는다
        return code, out.getvalue()

    @property
    def path(self):
        found = sorted((self.tmp / "results").glob("run_*.json"))
        assert len(found) == 1
        return found[0]

    def record(self):
        return json.loads(self.path.read_text(encoding="utf-8"))

    def registry(self):
        return exposure.load_registry(self.tmp / "results" / exposure.REGISTRY_NAME)

    def nothing_started(self):
        return self.asked == [] and not (self.tmp / "results").exists()


@pytest.fixture
def world(tmp_path, monkeypatch):
    w = World(tmp_path, monkeypatch)
    w.questions("H1", "H2", "H3")
    return w


def done_ids(record):
    return [(r["config"], r["id"]) for r in record["results"]]


# ---------- 1. 중간 저장과 노출 기록 ----------
def test_each_result_is_on_disk_before_the_next_question_is_asked(world):
    seen = []
    world.before_ask = lambda: seen.append((done_ids(world.record()), world.record()["in_flight"]["id"], sorted(world.registry())))
    code, _ = world.run("--confirm-calls", "3")
    assert code == 0 and seen == [([], "H1", ["H1"]),                                   # 노출 기록은 그 문항의 첫 호출보다 먼저다
                                  ([("A", "H1")], "H2", ["H1", "H2"]),
                                  ([("A", "H1"), ("A", "H2")], "H3", ["H1", "H2", "H3"])]
    record = world.record()
    assert record["status"] == "완료" and record["in_flight"] is None and record["calls_used"] == 3 == record["hard_cap"]
    assert world.registry()["H1"] == {"first_run": record["run_id"], "semantic_sha256": record["semantic_sha256"], "runs": 1}


def test_a_result_is_saved_right_after_it_is_graded_and_not_only_before_the_next_question(world, monkeypatch):
    """다음 문항의 정답 SQL 을 실행하는 동안 꺼져도 앞 문항은 남아 있어야 한다."""
    seen, normal = [], world.reference

    def reference(sql):
        if world.asked:
            seen.append((done_ids(world.record()), world.record()["in_flight"], world.record()["calls_used"]))
        return normal(sql)

    monkeypatch.setattr(world, "reference", reference)
    world.run("--confirm-calls", "3")
    assert seen == [([("A", "H1")], None, 1), ([("A", "H1"), ("A", "H2")], None, 2)]


def test_a_crash_keeps_finished_questions_and_the_exposure_record(world):
    world.model["H2"] = KeyboardInterrupt()
    code, text = world.run("--confirm-calls", "3")
    assert code == run_eval.EXIT_STOPPED and "--resume" in text
    record = world.record()
    assert done_ids(record) == [("A", "H1")] and record["in_flight"] == {"config": "A", "id": "H2"}
    assert sorted(world.registry()) == ["H1", "H2"]        # H2 는 답을 못 받았어도 모델에 보였을 수 있다
    assert ablation.is_restored()


def test_a_failed_write_keeps_the_previous_file(tmp_path, monkeypatch):
    path = tmp_path / "x.json"
    files.write_json(path, {"n": 1})
    monkeypatch.setattr(files.os, "replace", lambda a, b: (_ for _ in ()).throw(PermissionError()))
    monkeypatch.setattr(files.time, "sleep", lambda s: None)
    with pytest.raises(PermissionError):
        files.write_json(path, {"n": 2})
    assert json.loads(path.read_text(encoding="utf-8")) == {"n": 1}


def test_a_briefly_locked_file_is_retried(tmp_path, monkeypatch):
    real, tries = files.os.replace, []

    def flaky(a, b):
        tries.append(1)
        if len(tries) < 3:
            raise PermissionError()
        real(a, b)

    monkeypatch.setattr(files.os, "replace", flaky)
    monkeypatch.setattr(files.time, "sleep", lambda s: None)
    files.write_json(tmp_path / "x.json", {"n": 1})
    assert len(tries) == 3 and json.loads((tmp_path / "x.json").read_text(encoding="utf-8")) == {"n": 1}


def test_a_broken_exposure_registry_stops_before_the_first_call(world):
    (world.tmp / "results").mkdir()
    (world.tmp / "results" / exposure.REGISTRY_NAME).write_text("{깨짐", encoding="utf-8")
    code, text = world.run("--confirm-calls", "3")
    assert code == run_eval.EXIT_REFUSED and "노출 기록" in text and world.asked == []


# ---------- 2. 이어하기 ----------
def stop_at_h2(world):
    """H1 은 오답으로 끝나고 H2 에서 크레딧이 떨어져 멈춘 상태를 만든다."""
    world.model.update({"H1": json.dumps({"sql": "SELECT 10 AS n"}), "H2": NO_CREDIT})
    code, _ = world.run("--confirm-calls", "3")
    assert code == run_eval.EXIT_STOPPED and world.asked == ["H1", "H2"]
    world.model, world.asked = {}, []


def test_resume_skips_finished_questions_even_when_they_were_wrong(world):
    stop_at_h2(world)
    first = world.record()["results"][0]
    assert first["passed"] is False
    code, text = world.run("--resume", str(world.path), "--confirm-calls", "2")
    record = world.record()
    assert code == 0 and world.asked == ["H2", "H3"]
    assert done_ids(record) == [("A", "H1"), ("A", "H2"), ("A", "H3")] and record["results"][0] == first
    assert record["status"] == "완료" and record["calls_used"] == 4 == record["hard_cap"]   # 멈춘 호출 1회도 전체에 들어간다
    assert [s["ended"] for s in record["sessions"]] == ["멈춤", "완료"] and "통과 2/3" in text   # 앞서 끝난 문항까지 합쳐서 센다
    assert all(e["runs"] == 1 for e in world.registry().values())                          # 같은 실행이므로 횟수가 늘지 않는다


def test_resume_without_confirm_shows_the_remaining_calls_and_does_nothing(world):
    stop_at_h2(world)
    before = world.path.read_bytes()
    code, text = world.run("--resume", str(world.path))
    assert code == 0 and "예상 최대 호출 수: 2회" in text and "남은 2건" in text
    assert world.asked == [] and world.path.read_bytes() == before


def test_resume_needs_the_remaining_call_count_and_a_working_db(world):
    stop_at_h2(world)
    before = world.path.read_bytes()
    code, text = world.run("--resume", str(world.path), "--confirm-calls", "3")
    assert code == run_eval.EXIT_REFUSED and "다르다" in text
    world.preflight_error = db_error()
    code, text = world.run("--resume", str(world.path), "--confirm-calls", "2")
    assert code == run_eval.EXIT_REFUSED and world.asked == [] and world.path.read_bytes() == before


def test_resume_continues_in_the_middle_of_the_configs(world):
    world.model["H2"] = timeout_error()                   # 시간 초과는 오답으로 끝난다
    calls = []

    def stop_in_b():
        calls.append(1)
        if len(calls) == 5:                               # 구성 A 3건, B 의 H1 다음
            raise BAD_KEY

    world.before_ask = stop_in_b
    assert world.run("--confirm-calls", "6", configs="A,B")[0] == run_eval.EXIT_STOPPED
    world.before_ask, world.asked = None, []
    assert world.run("--resume", str(world.path), "--confirm-calls", "2", configs="A,B")[0] == 0
    assert world.asked == ["H2", "H3"]                    # A 의 H2 는 시간 초과였지만 다시 묻지 않는다
    assert done_ids(world.record()) == [(c, q) for c in "AB" for q in ("H1", "H2", "H3")]


@pytest.mark.parametrize("stop_at", range(1, 7))
def test_a_resumed_run_ends_with_the_same_results_as_an_uninterrupted_one(tmp_path, monkeypatch, stop_at):
    """어느 자리에서 멈췄다 이어도, 한 번에 돌린 것과 채점이 같다 (걸린 시간만 다르다)."""
    def strip(record):
        return [{k: v for k, v in r.items() if k != "elapsed_ms"} for r in record["results"]]

    whole, parts = World(tmp_path / "a", monkeypatch), None
    whole.tmp.mkdir()
    whole.questions("H1", "H2", "H3")
    whole.model["H2"] = timeout_error()
    assert whole.run("--confirm-calls", "12", configs="A,D")[0] == 0

    parts = World(tmp_path / "b", monkeypatch)
    parts.tmp.mkdir()
    parts.questions("H1", "H2", "H3")
    parts.model["H2"] = timeout_error()

    def stop():
        if len(parts.asked) == stop_at:
            raise NO_CREDIT

    parts.before_ask = stop
    assert parts.run("--confirm-calls", "12", configs="A,D")[0] == run_eval.EXIT_STOPPED
    parts.before_ask = None
    left = 12 - sum(1 if c == "A" else 3 for c, _ in done_ids(parts.record()))
    assert parts.run("--resume", str(parts.path), "--confirm-calls", str(left), configs="A,D")[0] == 0
    assert strip(parts.record()) == strip(whole.record()) and len(strip(parts.record())) == 6


def test_resume_after_a_crash_records_the_unknown_calls(world):
    world.model["H2"] = KeyboardInterrupt()
    world.run("--confirm-calls", "3")
    world.model = {}
    assert world.run("--resume", str(world.path), "--confirm-calls", "2")[0] == 0
    assert world.record()["interruptions"] == [{"config": "A", "id": "H2", "reason": "프로그램이 도중에 꺼짐", "llm_calls": None}]


def test_questions_blocked_by_the_call_cap_can_be_resumed(world):
    """호출 상한으로 못 물은 문항은 모델에 보인 적이 없다. 끝난 문항이 아니므로 이어서 돌릴 수 있다."""
    world.run("--confirm-calls", "3", "--max-calls", "1")
    assert [r["failure"] for r in world.record()["results"]][1:] == [grading.FAIL_CALL_LIMIT] * 2 and world.record()["status"] == "멈춤"
    assert world.run("--resume", str(world.path), "--confirm-calls", "2")[0] == 0
    record = world.record()
    assert world.asked == ["H1", "H2", "H3"] and all(r["passed"] for r in record["results"]) and len(record["results"]) == 3
    assert record["stopped_by_call_limit"] is False


def test_a_finished_run_cannot_be_resumed(world):
    world.run("--confirm-calls", "3")
    world.asked = []
    code, text = world.run("--resume", str(world.path), "--confirm-calls", "3")
    assert code == run_eval.EXIT_REFUSED and "이미 끝났다" in text and world.asked == []


def fake_files(world, monkeypatch):
    """진짜 코드와 시맨틱 레이어를 건드리지 않고 "바뀌었다"를 만들기 위한 사본."""
    for folder, name in (("eval", "grading.py"), ("app", "text2sql.py"), ("semantic", "semantic_layer.yaml"), ("semantic", "schema_profile.json")):
        (world.tmp / folder).mkdir(exist_ok=True)
        (world.tmp / folder / name).write_text("처음\n", encoding="utf-8", newline="")
    monkeypatch.setattr(checkpoint, "ROOT", world.tmp)
    monkeypatch.setattr(exposure, "SEMANTIC_PATH", world.tmp / "semantic" / "semantic_layer.yaml")
    monkeypatch.setattr(exposure, "PROFILE_PATH", world.tmp / "semantic" / "schema_profile.json")


@pytest.mark.parametrize("changed, word", [
    ("q.yaml", "질문 파일"), ("semantic/semantic_layer.yaml", "semantic_layer.yaml"), ("semantic/schema_profile.json", "schema_profile.json"),
    ("eval/grading.py", "평가 코드"), ("eval/new.py", "평가 코드"), ("app/text2sql.py", "앱 코드"), (None, "모델 이름"),
])
def test_resume_is_refused_when_a_condition_changed(world, monkeypatch, changed, word):
    fake_files(world, monkeypatch)
    stop_at_h2(world)
    before, env = world.path.read_bytes(), ENV
    if changed:
        with open(world.tmp / changed, "a", encoding="utf-8") as f:
            f.write("# 고침\n")
    else:
        env = {**ENV, "FANLOG_MODEL": "other-model"}
    for extra in ([], ["--confirm-calls", "2"]):
        code, text = world.run("--resume", str(world.path), *extra, env=env)
        assert code == run_eval.EXIT_REFUSED and word in text.split("달라진 것이", 1)[1]
    assert world.asked == [] and world.path.read_bytes() == before


def test_line_ending_changes_alone_do_not_block_a_resume(world, monkeypatch):
    fake_files(world, monkeypatch)
    stop_at_h2(world)
    (world.tmp / "eval" / "grading.py").write_bytes("처음\r\n".encode("utf-8"))
    assert world.run("--resume", str(world.path), "--confirm-calls", "2")[0] == 0


@pytest.mark.parametrize("configs, extra, word", [("B", [], "구성"), ("A", ["--ids", "H1,H2"], "고른 문항")])
def test_resume_needs_the_same_selection(world, configs, extra, word):
    stop_at_h2(world)
    code, text = world.run("--resume", str(world.path), *extra, configs=configs)
    assert code == run_eval.EXIT_REFUSED and word in text


@pytest.mark.parametrize("content", [None, "{깨짐", "[]", '{"run_id": "x", "results": []}'])
def test_unusable_resume_files_are_refused(world, content):
    path = world.tmp / "old.json"
    if content is not None:
        path.write_text(content, encoding="utf-8")
    code, text = world.run("--resume", str(path), "--confirm-calls", "3")
    assert code == run_eval.EXIT_REFUSED and "중단" in text and world.nothing_started()


# ---------- 3. 시작 전 점검과 실행 중 DB 연결 오류 ----------
def test_no_db_means_no_openai_call_and_no_files(world):
    world.preflight_error = db_error()
    code, text = world.run("--confirm-calls", "3")
    assert code == run_eval.EXIT_REFUSED and "OpenAI 호출 0회" in text and "OperationalError" in text
    assert "hunter2" not in text and world.nothing_started()


def test_the_default_preflight_reads_through_the_guard_and_the_read_only_connection(monkeypatch):
    from app import db
    seen = []
    monkeypatch.setattr(db, "run_query", lambda sql: (seen.append(sql), (["n"], [[1500]]))[1])
    run_eval.default_preflight()
    assert "dim_user" in seen[0] and "LIMIT" in seen[0].upper()
    monkeypatch.setattr(db, "run_query", lambda sql: (["n"], [[0]]))   # 붙었지만 데이터가 없는 DB
    with pytest.raises(RuntimeError):
        run_eval.default_preflight()


def test_a_lost_db_connection_stops_without_saving_the_question(world):
    world.before_ask = lambda: setattr(world, "db_error", db_error() if len(world.asked) == 2 else None)
    code, text = world.run("--confirm-calls", "9", configs="D")
    record = world.record()
    assert code == run_eval.EXIT_STOPPED and "DB 연결 오류" in text and world.asked == ["H1", "H2"]
    assert done_ids(record) == [("D", "H1")] and record["calls_used"] == 2 and len(world.logged) == 2
    assert record["interruptions"] == [{"config": "D", "id": "H2", "reason": "DB 연결 오류 (OperationalError)", "llm_calls": 1}]
    assert "hunter2" not in text + world.path.read_text(encoding="utf-8")


def test_a_connection_lost_before_the_reference_sql_costs_no_call(world):
    world.reference_error = db_error()
    code, _ = world.run("--confirm-calls", "3")
    assert code == run_eval.EXIT_STOPPED and world.asked == [] and world.record()["results"] == [] and world.registry() == {}


@pytest.mark.parametrize("error, stops", [
    (db_error(None), True), (db_error("08006"), True), (db_error("28P01"), True), (db_error("57P01"), True), (db_error("53300"), True),
    (db_error(None, InterfaceError), True),
    (db_error("57014"), False),                           # 5초 시간 초과: SQL 이 느린 것이다
    (db_error("42703", ProgrammingError), False), (db_error("54001"), False),
    (db_error("21000", ProgrammingError), False),         # 앱은 "접속 문제"라고 적지만 SQL 이 틀린 것이다
    (ValueError(SECRET), False),
])
def test_only_real_connection_errors_stop_the_run(world, error, stops):
    assert stop_rules.is_connection_failure(error) is stops
    world.db_error = error
    code, _ = world.run("--confirm-calls", "3")
    assert (code == run_eval.EXIT_STOPPED) is stops and len(world.asked) == (1 if stops else 3)
    if not stops:
        assert {r["failure"] for r in world.record()["results"]} == {grading.FAIL_DB}


# ---------- 4. OpenAI 오류의 멈춤 조건 ----------
@pytest.mark.parametrize("error", [
    BAD_KEY, NO_CREDIT, api_error(openai.PermissionDeniedError, 403), api_error(openai.NotFoundError, 404, "model_not_found"),
    api_error(openai.BadRequestError, 400, "unsupported_parameter"), api_error(openai.RateLimitError, 429, "billing_not_active"),
    api_error(openai.RateLimitError, 429, "rate_limit_exceeded"), api_error(openai.RateLimitError, 429),
    openai.OpenAIError("api_key 가 없다"), openai.APIConnectionError(request=httpx.Request("POST", "https://example.test")),
])
def test_errors_that_would_fail_every_question_stop_the_run(world, error):
    world.model["H2"] = error
    code, text = world.run("--confirm-calls", "3")
    record = world.record()
    assert code == run_eval.EXIT_STOPPED and world.asked == ["H1", "H2"] and type(error).__name__ in text
    assert done_ids(record) == [("A", "H1")] and record["status"] == "멈춤" and record["interruptions"][0]["id"] == "H2"
    assert record["calls_used"] == 2 and len(world.logged) == 2         # 멈춘 호출도 일일 합계에 남는다
    assert "SECRET" not in text + world.path.read_text(encoding="utf-8")


@pytest.mark.parametrize("error", [
    timeout_error(), api_error(openai.InternalServerError, 500),
    api_error(openai.BadRequestError, 400, "context_length_exceeded"),
    text2sql.OutputLimitError(),
])
def test_other_openai_errors_count_as_wrong_and_the_run_goes_on(world, error):
    world.model["H2"] = error
    code, _ = world.run("--confirm-calls", "3")
    row = world.record()["results"][1]
    assert code == 0 and world.asked == ["H1", "H2", "H3"]
    assert row["passed"] is False and row["failure"] == grading.FAIL_LLM and row["llm_error"] == type(error).__name__


def test_a_timeout_is_a_kind_of_connection_error_in_the_sdk_but_is_judged_differently():
    """SDK 에서 시간 초과는 연결 오류의 하위 종류다. 순서를 잘못 쓰면 시간 초과에서도 멈춘다."""
    assert issubclass(openai.APITimeoutError, openai.APIConnectionError)
    no_network = openai.APIConnectionError(request=httpx.Request("POST", "https://example.test"))
    assert stop_rules.fatal_llm_reason(timeout_error()) is None
    assert "연결 오류" in stop_rules.fatal_llm_reason(no_network)


def test_a_rate_limit_and_an_empty_balance_stop_for_different_reasons():
    minute = stop_rules.fatal_llm_reason(api_error(openai.RateLimitError, 429, "rate_limit_exceeded"))
    assert "한도 초과" in minute and "기다린 뒤" in minute and "크레딧 부족" in stop_rules.fatal_llm_reason(NO_CREDIT)


def test_a_rate_limited_run_continues_with_resume(world):
    world.model["H2"] = api_error(openai.RateLimitError, 429, "rate_limit_exceeded")
    assert world.run("--confirm-calls", "3")[0] == run_eval.EXIT_STOPPED
    world.model, world.asked = {}, []
    assert world.run("--resume", str(world.path), "--confirm-calls", "2")[0] == 0
    assert world.asked == ["H2", "H3"] and all(r["passed"] for r in world.record()["results"])


# ---------- 문항 사이 대기 ----------
def test_the_run_rests_two_seconds_between_questions_and_not_before_the_first(world):
    assert world.run("--confirm-calls", "6", configs="A,B")[0] == 0
    assert world.slept == [2.0] * 5                       # 6번 묻는 사이의 다섯 번. 구성이 바뀔 때도 쉰다


def test_the_rest_can_be_changed_and_is_not_in_the_response_time(world):
    questions = load_questions(world.tmp / "q.yaml")
    now, slept = [0.0], []

    def sleep(seconds):
        slept.append(seconds)
        now[0] += seconds

    outcome = run_eval.run(questions, ["A"], 9, reference_fn=world.reference, log_fn=lambda out: None, clock=lambda: now[0],
                           pause=5, sleep_fn=sleep)
    assert slept == [5, 5] and [r["elapsed_ms"] for r in outcome["results"]] == [0, 0, 0]
    world.run("--confirm-calls", "3", "--pause", "0")
    assert world.slept == []


@pytest.mark.parametrize("value", ["-1", "nan", "inf"])
def test_a_bad_rest_value_is_refused(world, value):
    code, text = world.run("--confirm-calls", "3", f"--pause={value}")
    assert code == run_eval.EXIT_REFUSED and "--pause" in text and world.nothing_started()


# ---------- 평가는 한 번만: 이미 노출된 문항의 새 실행 ----------
def test_a_new_run_is_refused_once_a_heldout_question_was_exposed(world):
    stop_at_h2(world)
    before = world.path.read_bytes()
    code, text = world.run("--confirm-calls", "3")
    assert code == run_eval.EXIT_REFUSED and "H1, H2" in text and "--resume" in text and "OpenAI 호출 0회" in text
    assert world.asked == [] and world.path.read_bytes() == before      # 새 결과 파일도 생기지 않는다
    code, text = world.run()
    assert code == 0 and "이미 모델에 보인 보류 문항이 2개" in text       # dry-run 에서도 미리 알려준다


def test_changing_the_result_folder_does_not_get_around_the_refusal(world, monkeypatch):
    stop_at_h2(world)
    monkeypatch.setattr(run_eval, "DEFAULT_OUT", world.tmp / "results")
    code, text = world.run("--confirm-calls", "3", "--out", str(world.tmp / "other"))
    assert code == run_eval.EXIT_REFUSED and "이미 모델에 보인" in text and world.asked == [] and not (world.tmp / "other").exists()


def test_a_deliberate_rerun_needs_its_own_option_and_is_marked_in_the_report(world):
    world.run("--confirm-calls", "3")
    first = world.path
    assert "첫 실행이 아니다" not in report.build_report(world.record(), world.registry())
    assert world.run("--confirm-calls", "3", "--rerun-exposed")[0] == 0
    second = max((world.tmp / "results").glob("run_*.json"))
    record = json.loads(second.read_text(encoding="utf-8"))
    assert second != first and record["already_exposed"] == ["H1", "H2", "H3"] and world.registry()["H1"]["runs"] == 2
    for registry in (world.registry(), {}):               # 노출 기록 파일이 없어도 표시된다
        assert "첫 실행이 아니다" in section(report.build_report(record, registry), "경고")


def test_the_rerun_option_on_a_first_run_does_not_mark_it(world):
    world.run("--confirm-calls", "3", "--rerun-exposed")
    assert world.record()["already_exposed"] == [] and "첫 실행이 아니다" not in report.build_report(world.record(), world.registry())


def test_dev_questions_can_be_run_again(world):
    world.questions("D1", split="dev")
    assert world.run("--confirm-calls", "1")[0] == 0 and world.run("--confirm-calls", "1")[0] == 0


def test_a_missing_api_key_raises_the_error_the_rule_expects(monkeypatch):
    """SDK 가 키 없이 만들 때 내는 오류의 모양을 확인한다 (네트워크 없음)."""
    for name in ("OPENAI_API_KEY", "OPENAI_ADMIN_KEY"):
        monkeypatch.delenv(name, raising=False)
    offline = httpx.Client(transport=httpx.MockTransport(lambda request: httpx.Response(401, json={})))   # 요청이 나가도 네트워크에 닿지 않는다
    with pytest.raises(openai.OpenAIError) as e:
        openai.OpenAI(max_retries=0, http_client=offline).chat.completions.create(model="m", messages=[])
    assert stop_rules.fatal_llm_reason(e.value)


def test_watching_leaves_the_app_as_it_was(world):
    before = text2sql.complete, text2sql.run_query
    with pytest.raises(RuntimeError), stop_rules.watch():
        raise RuntimeError
    assert (text2sql.complete, text2sql.run_query) == before


# ---------- 리포트 ----------
def section(text, title):
    return text.split(f"## {title}", 1)[1].split("\n## ", 1)[0]


def test_the_report_marks_an_unfinished_run_and_then_a_resumed_run(world):
    world.model["H1"] = timeout_error()
    world.model["H2"] = NO_CREDIT
    world.run("--confirm-calls", "3")
    text = report.build_report(world.record(), world.registry())
    assert "실행이 끝나지 않았다: 1/3건" in section(text, "경고") and "이어서 돌린 실행" not in text
    world.model = {}
    world.run("--resume", str(world.path), "--confirm-calls", "2")
    text = report.build_report(world.record(), world.registry())
    assert "**이어서 돌린 실행이다**: 2번에" in text and "끝나지 않았다" not in text and "첫 실행이 아니다" not in text
    assert "| A | H2 | OpenAI 크레딧 부족 또는 결제 문제 (RateLimitError) | 1 |" in section(text, "실행 이력")
    assert "| A | 1 | APITimeoutError 1 |" in section(text, "OpenAI 오류로 오답이 된 수")
    assert "| 보류 | 2/3" in section(text, "정확도")          # 시간 초과는 분모에 남는다


def test_a_single_clean_run_has_no_history_section(world):
    world.run("--confirm-calls", "3")
    text = report.build_report(world.record(), world.registry())
    assert "## 실행 이력" not in text and "| A | 0 | - |" in section(text, "OpenAI 오류로 오답이 된 수")


# ---------- 5. Q31 은 퍼센트를 받지 않는다 ----------
@pytest.mark.parametrize("value, passed", [(0.4505, True), (0.450456, True), (45.05, False), (45.0456, False), (0.45, False)])
def test_q31_accepts_only_a_ratio(value, passed):
    q31 = next(q for q in load_questions(run_eval.EVAL_DIR / "heldout_v1.yaml") if q.id == "Q31")
    out = {"sql": "SELECT 1 FROM mart_commerce_funnel", "columns": ["r"], "rows": [[value]], "error": None, "usage": {"llm_calls": 1}}
    assert grading.grade(q31, out, (["r"], [[0.4505]]))["passed"] is passed

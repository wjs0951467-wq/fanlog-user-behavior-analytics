"""첫 평가 파일(eval/heldout_v1.yaml), 정답 노출 표시, refusal_check.sql 의 검사. DB 와 LLM 을 쓰지 않는다."""
import json
import re
from collections import Counter
from pathlib import Path

import pytest
import sqlglot
import yaml
from sqlglot import exp

from app import text2sql
from app.sql_guard import ALLOWED_TABLES
from eval import ablation, answer_exposure, grading, run_eval
from eval import questions as Q

EVAL = Path(__file__).resolve().parent.parent / "eval"
V1 = EVAL / "heldout_v1.yaml"
CANDIDATES = {c["id"]: c for c in yaml.safe_load((EVAL / "candidates.yaml").read_text(encoding="utf-8"))["candidates"]}
REFUSALS = ["Q36", "Q37", "Q38", "Q39", "Q40"]
AS_IS, DERIVABLE = ["Q02", "Q05", "Q07", "Q19"], ["Q22", "Q31"]


def raw(path):
    return yaml.safe_load(path.read_text(encoding="utf-8"))["questions"]


# ---------- 평가 파일 ----------
def test_v1_holds_exactly_the_verified_candidates_as_heldout():
    questions = Q.load_questions(V1)
    assert [q.id for q in questions] == [qid for qid, c in CANDIDATES.items() if c["verified"]] and len(questions) == 22
    assert {q.split for q in questions} == {"heldout"}
    Q.require_verified(questions)
    assert [q.id for q in questions if q.expected_kind == "refusal"] == REFUSALS
    assert run_eval.worst_case_calls(questions, list(ablation.CONFIGS)) == 132


@pytest.mark.parametrize("entry", raw(V1), ids=lambda e: e["id"])
def test_every_field_equals_the_candidate_file(entry):
    """평가 파일은 사본이다. 한쪽만 고쳐서 사람이 확인한 것과 다른 질문을 평가하는 일을 막는다."""
    c = CANDIDATES[entry["id"]]
    for key in set(entry) - {"split"}:
        assert entry[key] == c[key], key
    for key in ("tolerance", "ordered", "verification"):
        assert (key in entry) is (key in c), key


# ---------- 정답 노출 표시 ----------
def test_answer_exposure_labels():
    labels = answer_exposure.load_for(V1)
    assert list(labels) == [q.id for q in Q.load_questions(V1) if q.id not in REFUSALS]   # 거절은 표시하지 않는다
    assert [q for q, v in labels.items() if v == answer_exposure.AS_IS] == AS_IS
    assert [q for q, v in labels.items() if v == answer_exposure.DERIVABLE] == DERIVABLE
    assert Counter(labels.values())[answer_exposure.NONE] == 11
    assert answer_exposure.missing_ids(labels, Q.load_questions(V1)) == []


def test_question_files_without_labels_have_none():
    assert answer_exposure.load_for(EVAL / "questions.yaml") == {}


@pytest.mark.parametrize("text", ["answer_exposure: []", "{}", "answer_exposure: {Q1: 없음}", "answer_exposure: {Q1: {level: 없음}}",
                                  "answer_exposure: {Q1: {level: 아마도, where: x}}", "answer_exposure: {Q1: {level: 없음, where: ' '}}"])
def test_broken_label_files_are_rejected(tmp_path, text):
    (tmp_path / "x_answer_exposure.yaml").write_text(text, encoding="utf-8")
    with pytest.raises(answer_exposure.AnswerExposureError):
        answer_exposure.load_for(tmp_path / "x.yaml")


def test_the_model_receives_only_the_question_text(monkeypatch):
    """실제 ask() 를 구성 A~D 로 돌려서, 모델에 가는 글에 노출 표시, 정답 SQL, 확인 기록이 없는지 본다 (LLM 과 DB 는 가짜)."""
    seen = []

    def fake_complete(system, messages, json_mode=False):
        seen.append((system, [dict(m) for m in messages]))
        return {"text": json.dumps({"sql": "SELECT COUNT(*) AS n FROM dim_user", "assumptions": []}), "tokens": 1}

    monkeypatch.setattr(text2sql, "load_profile", lambda: {t: {"kind": "table", "row_count": 1, "columns": {"c": {"type": "text"}}}
                                                           for t in sorted(ALLOWED_TABLES)})
    text2sql.build_system_prompt.cache_clear()
    monkeypatch.setattr(text2sql, "complete", fake_complete)
    monkeypatch.setattr(text2sql, "run_query", lambda sql: (["n"], [[1]]))
    questions = Q.load_questions(V1)
    try:
        baseline = text2sql.build_system_prompt()
        run_eval.run(questions, list(ablation.CONFIGS), 22 * 6, run_eval.default_ask, lambda sql: (["n"], [[1]]), lambda out: None)
    finally:
        text2sql.build_system_prompt.cache_clear()   # 가짜 프로파일로 만든 프롬프트가 다른 테스트에 남지 않게 한다
    assert len(seen) == 22 * 4
    assert [m for _, m in seen] == [[{"role": "user", "content": q.question}] for _ in ablation.CONFIGS for q in questions]
    assert {system for system, _ in seen[22 * 2:]} == {baseline}      # C, D 는 앱의 프롬프트 그대로다
    entries = yaml.safe_load(answer_exposure.path_for(V1).read_text(encoding="utf-8"))["answer_exposure"].values()
    secrets = {e["where"] for e in entries} | {answer_exposure.AS_IS, answer_exposure.DERIVABLE, "answer_exposure"}
    secrets |= {q.reference_sql for q in questions if q.reference_sql} | {q.verification["method"] for q in questions}
    everything = "\n".join(system + messages[0]["content"] for system, messages in seen)
    assert [s for s in secrets if s in everything] == []


# ---------- 구성 A~C 에서 거절이 "거짓 거절"로 끝나는 경우 (지금 코드의 동작을 기록한다) ----------
@pytest.mark.parametrize("config, missing, passed", [
    ("C", ["dim_user.gender"], True), ("D", ["dim_user.gender"], True),
    ("C", ["dim_user"], False),        # 있는 테이블 이름을 적으면 교정 대상인데, A~C 는 다시 물을 호출이 없다
    ("D", ["dim_user"], True),         # D 는 한 번 교정한 뒤에도 거절하면 정상 거절이다
])
def test_how_refusals_are_graded_per_config(monkeypatch, config, missing, passed):
    monkeypatch.setattr(text2sql, "complete", lambda *a, **k: {"tokens": 1, "text": json.dumps(
        {"sql": None, "cannot_answer": "성별 정보가 없습니다", "missing": missing}, ensure_ascii=False)})
    monkeypatch.setattr(text2sql, "load_profile", lambda: {"dim_user": {"columns": {"user_id": {"type": "text"}}}})
    monkeypatch.setattr(text2sql, "build_system_prompt", lambda: "JSON")
    question = next(q for q in Q.load_questions(V1) if q.id == "Q36")
    with ablation.applied(config):
        result = grading.grade(question, run_eval.default_ask(question.question))
    assert result["passed"] is passed and result["failure"] == (None if passed else grading.FAIL_FALSE_REFUSAL)


# ---------- verify/refusal_check.sql ----------
REFUSAL_SQL = (EVAL / "verify" / "refusal_check.sql").read_text(encoding="utf-8")


def test_refusal_check_is_one_select_on_the_allowed_tables():
    statements = [s for s in sqlglot.parse(REFUSAL_SQL, read="postgres") if s is not None]
    assert len(statements) == 1 and isinstance(statements[0], exp.Select)
    ctes = {c.alias for c in statements[0].find_all(exp.CTE)}
    used = {f"{t.db}.{t.name}".lstrip(".") for t in statements[0].find_all(exp.Table)} - ctes
    assert used - {"information_schema.columns"} <= ALLOWED_TABLES and "information_schema.columns" in used
    listed = re.findall(r"\('(\w+)'\)", REFUSAL_SQL.split("cols AS")[0])
    assert sorted(listed) == sorted(ALLOWED_TABLES)       # 15개를 빠짐없이 본다
    assert "user_id" not in REFUSAL_SQL
    body = REFUSAL_SQL.replace("\r\n", "\n").split("\nWITH ", 1)[1].rstrip()
    assert "\n\n" not in body                             # DBeaver 는 빈 줄을 문장 끝으로 볼 수 있다


def test_refusal_check_covers_every_refusal_question_with_the_current_wording():
    for qid in REFUSALS:
        assert f"[{qid}] {CANDIDATES[qid]['question']}" in REFUSAL_SQL
        assert REFUSAL_SQL.count(f"('{qid}', ") == 2      # 이름 패턴 한 줄, 글자 검색 한 줄

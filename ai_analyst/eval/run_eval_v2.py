"""두 번째 평가(v2) 실행기. 구성 D(지금 앱 그대로)만 돌린다. 채점하지 않고 답을 그대로 저장한다. 판정은 사람이 한다 (v2_review.py).

기본은 dry-run 이다: OpenAI 도 DB 도 부르지 않는다.
    python -m eval.run_eval_v2
실제 실행은 v1 과 같은 조건(FANLOG_EVAL_ALLOW=1, --confirm-calls 정확히, 전부 verified, FANLOG_MODEL, DB 확인)에 두 가지가 더 필요하다.
  - 질문 파일의 open_decisions 가 비어 있다 (결과를 본 뒤에 기준을 정하지 않기 위해)
  - 사람이 확인한 정답 값(verify/v2_check_results.tsv)이 모든 해석에 있다
답변을 모두 저장한 뒤에 비교용 SQL 을 실행한다. 비교가 실패해도 답변은 남고, 비교만 다시 할 수 있다 (v2_recompare.py, OpenAI 호출 0회).
중간 저장, 이어하기, 노출 기록, 재실행 거부, 멈춤 조건은 v1 의 모듈(checkpoint, exposure, stop_rules)을 그대로 쓴다.

v1 과 다른 점
- 답변 문장을 저장해야 해서 요약을 켠다: 질문당 최대 호출이 3회가 아니라 4회(SQL 3 + 요약 1)다.
- 결과 파일에 결과 값이 들어간다. 사용자 ID 는 가리고, 파일은 git 에서 제외된다 (eval/results/*).
- 노출 기록은 heldout_exposure_v2.json 에 따로 쓴다. v1 의 기록은 건드리지 않는다.
"""
import argparse
import math
import os
import sys
import time
from datetime import datetime
from pathlib import Path

from app.safety import mask_deep, mask_ids

from . import ablation, checkpoint, exposure, grading, stop_rules, v2_questions, v2_recompare, v2_reference
from .files import write_json
from .run_eval import (ALLOW_ENV, DEFAULT_OUT, DEFAULT_PAUSE, EXIT_OK, EXIT_REFUSED, EXIT_STOPPED, default_log, default_preflight)

CONFIG = "D"
CALLS_PER_QUESTION = ablation.calls_per_question(CONFIG) + 1   # 마지막 1회는 답변 문장(요약)
REGISTRY_NAME = "heldout_exposure_v2.json"
REFUSAL_PREFIX = "CANNOT_ANSWER:"


def default_ask(question: str) -> dict:
    from app.text2sql import ask
    return ask(question, summarize_result=True)


def to_row(question, out: dict, elapsed_ms: int, llm_error) -> dict:
    """사람이 판정하는 데 필요한 것을 모두 담는다. ID 는 ask() 가 이미 가리지만 저장하기 직전에 한 번 더 가린다."""
    status, usage, error = grading.classify(out), out.get("usage") or {}, mask_ids(out.get("error") or "")
    answered = status in (grading.ANSWERED, grading.REFUSED)
    return {"id": question.id, "config": CONFIG, "status": status, "failure": None if answered else status,
            "sql": mask_ids(out["sql"]) if out.get("sql") else None,
            "columns": mask_deep([str(c) for c in out.get("columns") or []]), "rows": grading.normalize_rows(out.get("rows")),
            "row_count": int(out.get("row_count") or 0), "truncated": bool(out.get("truncated") or out.get("row_cap_note")),
            "answer": mask_ids(out["summary"]) if out.get("summary") else None,
            "assumptions": [mask_ids(a) for a in out.get("assumptions") or []],
            "refusal": error.removeprefix(REFUSAL_PREFIX).strip() if status == grading.REFUSED else None,
            "error": error if error and status != grading.REFUSED else None,
            "attempt_types": [a.get("error_type") for a in out.get("attempts") or []],
            "llm_calls": int(usage.get("llm_calls", 0)), "tokens": int(usage.get("tokens", 0)), "elapsed_ms": elapsed_ms, "llm_error": llm_error}


# ---------- 조건과 기록 ----------
def fingerprint(questions_path, model) -> dict:
    """v1 의 지문에 비교용 SQL 을 더한다. 이어하기 때 하나라도 다르면 거부한다."""
    return {**checkpoint.fingerprint(questions_path, model), "v2_check.sql": checkpoint._digest([v2_reference.SQL_PATH]),
            "v2_check_results.tsv": checkpoint._digest([v2_reference.ANSWERS_PATH])}


def exposed_ids(questions, folder) -> list:
    """이미 모델에 보인 문항. 결과 폴더를 바꿔 피해 가지 못하게 기본 폴더의 기록도 같이 본다."""
    seen = set()
    for f in {Path(folder).resolve(), DEFAULT_OUT.resolve()}:
        seen |= set(exposure.load_registry(f / REGISTRY_NAME))
    return [q.id for q in questions if q.id in seen]


def new_record(questions, now, model, prints, questions_path, already_exposed) -> dict:
    return {"run_id": f"v2_run_{now:%Y%m%d_%H%M%S}", "eval": "v2", "started_at": now.isoformat(timespec="seconds"), "status": checkpoint.RUNNING,
            "model": model, "configs": [CONFIG], "question_ids": [q.id for q in questions], "questions_file": Path(questions_path).name,
            "semantic_sha256": exposure.file_sha256(exposure.SEMANTIC_PATH), "fingerprint": prints,
            "answer_exposure": {},                 # v1 의 이어하기 코드가 요구하는 자리. v2 에는 정답 노출 표시가 없다
            "already_exposed": already_exposed,
            "calls_used": 0, "hard_cap": 0, "stopped_by_call_limit": False, "sessions": [], "interruptions": [], "in_flight": None,
            "asked_heldout": [], "results": []}


# ---------- 실행 ----------
def run_and_save(record, path, questions, session_cap, now, ask_fn=default_ask, log_fn=default_log, pause=0.0,
                 sleep_fn=time.sleep, clock=time.perf_counter):
    """남은 문항을 묻고 하나가 끝날 때마다 저장한다. 멈춤 오류면 그 사유를 돌려주고, 끝까지 갔으면 None."""
    checkpoint.close_in_flight(record)
    done, before, used = {k[1] for k in checkpoint.finished_keys(record)}, record["calls_used"], 0
    session = {"started_at": now.isoformat(timespec="seconds"), "already_done": len(done), "calls": 0, "ended": None}
    record["sessions"].append(session)
    record.update(status=checkpoint.RUNNING, hard_cap=before + session_cap, stopped_by_call_limit=False)
    write_json(path, record)
    stopped, asked_before = None, False

    def close(status):
        record["status"] = session["ended"] = status
        write_json(path, record)

    with ablation.applied(CONFIG):
        for q in questions:
            if q.id in done:
                continue
            if used + CALLS_PER_QUESTION > session_cap:   # 다음 질문이 상한을 넘을 수 있으면 시작하지 않는다
                record["stopped_by_call_limit"] = True
                break
            if asked_before and pause > 0:
                sleep_fn(pause)
            asked_before = True
            if q.id not in record["asked_heldout"]:       # 노출 기록이 모델 호출보다 먼저다
                exposure.record_exposure(path.parent / REGISTRY_NAME, [q.id], record["semantic_sha256"], record["run_id"])
                record["asked_heldout"].append(q.id)
            record["in_flight"] = {"config": CONFIG, "id": q.id}
            write_json(path, record)
            started = clock()
            with stop_rules.watch() as seen:
                out = ask_fn(q.question)
            elapsed_ms = int((clock() - started) * 1000)
            calls = int((out.get("usage") or {}).get("llm_calls", 0))
            used += calls
            try:
                log_fn(out)
            except Exception:  # 로그 실패로 평가를 버리지 않는다 (v1 과 같다)
                pass
            reason = seen.stop_reason()
            record["in_flight"], session["calls"], record["calls_used"] = None, used, before + used
            if reason:  # 이 문항은 저장하지 않는다. 이어하기 때 다시 묻는다
                stopped = {"config": CONFIG, "id": q.id, "reason": reason, "llm_calls": calls}
                record["interruptions"].append(stopped)
                break
            record["results"].append(to_row(q, out, elapsed_ms, seen.llm_error_name()))
            write_json(path, record)
    close(checkpoint.STOPPED if stopped or record["stopped_by_call_limit"] else checkpoint.DONE)
    return stopped


# ---------- 명령줄 ----------
def build_parser():
    p = argparse.ArgumentParser(prog="python -m eval.run_eval_v2", description="FANLOG 두 번째 평가 실행기 (구성 D, 기본은 dry-run)")
    p.add_argument("--questions", default=str(v2_questions.DEFAULT_QUESTIONS))
    p.add_argument("--confirm-calls", type=int, default=None, help="dry-run 이 알려준 예상 최대 호출 수. 실제 실행에 필요")
    p.add_argument("--max-calls", type=int, default=None, help="하드 상한. 기본은 --confirm-calls 값")
    p.add_argument("--out", default=str(DEFAULT_OUT))
    p.add_argument("--pause", type=float, default=DEFAULT_PAUSE, help="문항 사이에 쉬는 초 (기본 2)")
    p.add_argument("--rerun-exposed", action="store_true", help="이미 모델에 보인 문항을 일부러 새로 돌린다. 멈춘 실행에는 --resume 을 쓴다")
    p.add_argument("--resume", default=None, help="멈춘 실행의 결과 파일. 끝난 문항을 건너뛰고 이어서 실행한다")
    return p


def plan_text(questions, left, decisions, total, pause) -> str:
    lines = ["[dry-run] OpenAI 호출 0회, DB 접속 0회. 아래는 계획이다.", "",
             f"v2 문항 {len(questions)}개, 구성 {CONFIG} 만, 남은 문항 {left}개, 미검증 {sum(not q.verified for q in questions)}개"]
    lines += [f"  {q.id}  {'검증됨' if q.verified else '미검증'}  {q.question}" for q in questions]
    lines += ["", f"아직 정하지 않은 기준 {len(decisions)}개" + (" (비어야 실행된다)" if decisions else "")]
    lines += [f"  {d['id']} ({', '.join(d['questions'])}) {d['what']}" for d in decisions]
    lines += ["", f"질문당 최대 {CALLS_PER_QUESTION}회 (SQL {CALLS_PER_QUESTION - 1} + 답변 문장 1) x {left}문항. 문항 사이에 {pause:g}초씩 쉰다",
              f"예상 최대 호출 수: {total}회", f"실제로 실행하려면: 환경변수 {ALLOW_ENV}=1 을 설정하고 --confirm-calls {total} 을 붙인다."]
    return "\n".join(lines)


def main(argv=None, env=None, out=None, now=None, preflight_fn=default_preflight, query_fn=v2_recompare.default_query, **deps) -> int:
    """종료 코드: 0 완료나 dry-run, 2 실행 거부, 3 도중에 멈춤. 뒤의 인자들은 테스트가 가짜로 바꾸는 자리다."""
    env, out = os.environ if env is None else env, sys.stdout if out is None else out

    def say(text):
        print(text, file=out)

    args = build_parser().parse_args(argv)
    try:
        questions, decisions = v2_questions.load(args.questions)
        if not math.isfinite(args.pause) or args.pause < 0:
            raise ValueError("--pause 는 0 이상의 숫자여야 한다")
        exposed = exposed_ids(questions, Path(args.resume).parent if args.resume else args.out)
        prints = fingerprint(args.questions, env.get("FANLOG_MODEL"))
        record, done = None, set()
        if args.resume:
            record = checkpoint.load_for_resume(args.resume)
            if record.get("eval") != "v2":
                raise checkpoint.ResumeError("v2 의 결과 파일이 아니다")
            checkpoint.check_same_conditions(record, [CONFIG], [q.id for q in questions], prints)
            done = checkpoint.finished_keys(record)
            if len(done) == len(questions):
                raise checkpoint.ResumeError("모든 문항이 이미 끝났다. 끝난 문항은 다시 돌리지 않는다")
    except ValueError as e:
        say(f"[중단] {e}")
        return EXIT_REFUSED
    left = len(questions) - len(done)
    total = left * CALLS_PER_QUESTION

    if args.confirm_calls is None:
        say(plan_text(questions, left, decisions, total, args.pause))
        if exposed and not args.resume:
            say(f"[주의] 이미 모델에 보인 문항이 {len(exposed)}개 있다. 새 실행은 거부된다. 멈춘 실행이라면 --resume 을 쓴다.")
        return EXIT_OK

    problems = []
    if env.get(ALLOW_ENV) != "1":
        problems.append(f"환경변수 {ALLOW_ENV}=1 이 없다")
    if args.confirm_calls != total:
        problems.append(f"--confirm-calls {args.confirm_calls} 이 예상 최대 호출 수 {total} 과 다르다 (dry-run 을 다시 확인할 것)")
    if args.max_calls is not None and args.max_calls < 1:
        problems.append("--max-calls 는 1 이상이어야 한다")
    unverified = [q.id for q in questions if not q.verified]
    if unverified:
        problems.append(f"사람이 확인하지 않은 문항이 있다: {', '.join(unverified)}")
    if decisions:
        problems.append(f"아직 정하지 않은 기준이 있다: {', '.join(d['id'] for d in decisions)}")
    try:
        no_answer = v2_reference.missing_answers(questions, v2_reference.load_answers())
        if no_answer:
            problems.append(f"정답 값이 없는 해석이 있다: {', '.join(no_answer)}")
    except v2_reference.ReferenceValueError as e:
        problems.append(str(e))
    if exposed and not args.resume and not args.rerun_exposed:
        problems.append(f"이미 모델에 보인 문항이 있다: {', '.join(exposed)}. 평가는 한 번만 실행한다. "
                        "멈춘 실행이라면 --resume 으로 잇고, 일부러 다시 돌릴 때만 --rerun-exposed 를 붙인다")
    if not env.get("FANLOG_MODEL"):
        problems.append("환경변수 FANLOG_MODEL 이 없다")
    if problems:
        say("[실행 거부] OpenAI 호출 0회.\n- " + "\n- ".join(problems))
        return EXIT_REFUSED

    now = now or datetime.now()
    try:
        preflight_fn()
    except Exception as e:  # 오류 원문에는 접속 정보가 섞일 수 있어 종류 이름만 알린다
        say(f"[실행 거부] OpenAI 호출 0회.\n- 읽기 전용 DB 확인에 실패했다 ({type(e).__name__}). DB 가 켜져 있는지 확인할 것")
        return EXIT_REFUSED

    if record is None:
        record = new_record(questions, now, env.get("FANLOG_MODEL"), prints, args.questions, exposed)
        path = Path(args.out) / f"{record['run_id']}.json"
        if path.exists():
            say(f"[중단] 같은 이름의 결과 파일이 이미 있다: {path}")
            return EXIT_REFUSED
    else:
        path = Path(args.resume)
    cap = min(args.confirm_calls, args.max_calls) if args.max_calls is not None else args.confirm_calls
    say(f"[{'이어하기' if args.resume else '실행'}] 남은 문항 {left}개, 하드 상한 {cap}회\n결과 파일: {path}")
    how = f"고친 뒤 --confirm-calls 를 빼고 --resume \"{path}\" 를 붙이면 남은 호출 수를 알려준다."
    try:
        stopped = run_and_save(record, path, questions, cap, now, pause=args.pause, **deps)
    except KeyboardInterrupt:
        say(f"[멈춤] 사용자가 중단했다. 끝난 문항은 저장돼 있다. {how}")
        return EXIT_STOPPED
    finished = f"끝난 것 {len(record['results'])}/{len(questions)}, 전체 호출 {record['calls_used']}회"
    if stopped:
        say(f"[멈춤] {stopped['reason']}. 문항 {stopped['id']} 은 저장하지 않았다. {finished}. {how}")
        return EXIT_STOPPED
    if record["stopped_by_call_limit"]:
        say(f"[멈춤] 호출 상한에 닿았다. {finished}. {how}")
        return EXIT_STOPPED
    say(f"[완료] {finished}. 답변은 모두 저장했다.")
    # 여기부터는 실패해도 답변에 영향이 없다. 결과 파일을 다시 쓰지 않고 비교 파일을 따로 만든다
    try:
        say(v2_recompare.run(path, query_fn))
    except (Exception, KeyboardInterrupt) as e:
        say(f"[주의] 자동 비교를 끝내지 못했다 ({type(e).__name__}). 답변은 그대로 있다. 비교만 다시 하기 (OpenAI 호출 0회):\n"
            f"  python -m eval.v2_recompare \"{path}\"")
        return EXIT_OK
    say(f"판정표 만들기: python -m eval.v2_review \"{path}\"")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())

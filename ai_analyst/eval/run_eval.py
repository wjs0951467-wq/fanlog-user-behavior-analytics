"""평가 실행기.

기본은 dry-run 이다: OpenAI 도 DB 도 부르지 않고, 질문 목록과 예상 최대 호출 수만 출력한다.
    python -m eval.run_eval                         (dry-run)
    python -m eval.run_eval --split dev --configs A,B,C,D   (dry-run)

실제 실행은 아래가 모두 맞을 때만 한다 (공용 크레딧 보호. 하나라도 빠지면 호출 0회로 끝난다).
  1) 환경변수 FANLOG_EVAL_ALLOW=1
  2) --confirm-calls N : N 이 dry-run 이 알려준 "예상 최대 호출 수"와 정확히 같아야 한다 (dry-run 을 먼저 봤다는 확인)
  3) 고른 문항이 전부 verified: true (사람이 정답 SQL 을 확인한 문항만)
  4) 환경변수 FANLOG_MODEL 이 설정돼 있음
실행 중에는 --max-calls(주지 않으면 N)를 하드 상한으로 쓴다. 다음 질문의 최대 사용량을 더하면 상한을 넘는 순간 즉시 멈추고,
실행하지 못한 문항은 "호출 상한 초과"로 기록한다. 그래서 실제 호출 수는 상한을 넘지 않는다.

첫 OpenAI 호출 전에 읽기 전용 DB 연결을 확인한다. 결과는 문항 x 구성 하나가 끝날 때마다 저장한다 (checkpoint.py).
인증 오류, 크레딧 부족, 한도 초과, OpenAI 와 DB 의 연결 오류는 그 문항을 저장하지 않고 즉시 멈춘다 (stop_rules.py). 멈춘 실행은 같은 명령에 --resume 을 붙여 잇는다.
    python -m eval.run_eval (처음과 같은 옵션) --resume eval/results/run_....json                     (남은 문항과 호출 수만 보기)
    python -m eval.run_eval (처음과 같은 옵션) --resume eval/results/run_....json --confirm-calls N   (이어서 실행)
평가는 한 번만 실행한다. 이미 모델에 보인 보류 문항이 있으면 --resume 없는 새 실행을 거부한다 (일부러 다시 돌릴 때만 --rerun-exposed).

평가 호출도 화면의 "오늘 전체 호출"에 들어간다: 질문마다 app.agent.write_ask_log(out, "eval") 로 기존 로그에 한 줄을 남긴다.
정답 SQL 은 가드레일을 거쳐 읽기 전용 계정으로 실행한다 (LLM 호출이 아니다).
"""
import argparse
import math
import os
import sys
import time
from datetime import datetime
from pathlib import Path

from . import ablation, answer_exposure, checkpoint, exposure, grading, stop_rules
from .files import write_json
from .questions import UnverifiedQuestionError, load_questions, require_verified, select

EVAL_DIR = Path(__file__).resolve().parent
DEFAULT_QUESTIONS = EVAL_DIR / "questions.yaml"
DEFAULT_OUT = EVAL_DIR / "results"
ALLOW_ENV = "FANLOG_EVAL_ALLOW"
LOG_SOURCE = "eval"
DEFAULT_PAUSE = 2.0   # 문항 사이에 쉬는 초. 분당 호출 한도에 걸리지 않게 한다

EXIT_OK, EXIT_REFUSED, EXIT_STOPPED = 0, 2, 3   # 3: 실행을 시작했지만 도중에 멈췄다 (이어하기 가능)
# DB 에 닿는지, 계정이 테이블을 읽을 수 있는지, 데이터가 들어 있는지를 한 번에 본다
PREFLIGHT_SQL = "SELECT COUNT(*) AS n FROM dim_user"


# ---------- 계획 (호출 없음) ----------
def worst_case_calls(questions, configs, done=frozenset()) -> int:
    """예상 최대 LLM 호출 수: 구성마다 (문항 수 x 그 구성의 질문당 최대 호출 수). 요약은 끄므로 SQL 생성 호출만 센다.

    done: 이미 끝난 (구성, 문항 id). 이어하기에서는 남은 것만 센다.
    """
    return sum(ablation.calls_per_question(c) for c in configs for q in questions if (c, q.id) not in done)


def parse_configs(text: str) -> list:
    configs = [c.strip().upper() for c in text.split(",") if c.strip()]
    if not configs:
        raise ValueError("구성을 하나 이상 지정해야 한다")
    for c in configs:
        ablation.calls_per_question(c)  # 모르는 구성이면 여기서 ValueError
    if len(set(configs)) != len(configs):
        raise ValueError("같은 구성을 두 번 지정했다")
    return configs


def plan_text(questions, configs, done=frozenset(), pause: float = 0) -> str:
    lines = ["[dry-run] OpenAI 호출 0회, DB 접속 0회. 아래는 계획이다.", "",
             f"문항 {len(questions)}개 (개발용 {sum(q.split == 'dev' for q in questions)}, "
             f"보류 {sum(q.split == 'heldout' for q in questions)}, 미검증 {sum(not q.verified for q in questions)})"]
    for q in questions:
        lines.append(f"  {q.id:<6} {q.split:<8} {q.category:<6} {q.expected_kind:<8} "
                     f"{'검증됨' if q.verified else '미검증'}  {q.question}")
    lines.append("")
    for c in configs:
        per, left = ablation.calls_per_question(c), sum((c, q.id) not in done for q in questions)
        lines.append(f"구성 {c} ({ablation.DESCRIPTIONS[c]}): 질문당 최대 {per}회 x {left}문항 = 최대 {per * left}회")
    total = worst_case_calls(questions, configs, done)
    if done:
        lines.append(f"이어하기: 끝난 {len(done)}건은 건너뛰고 남은 {len(configs) * len(questions) - len(done)}건만 실행한다")
    waits = max(0, len(configs) * len(questions) - len(done) - 1)
    lines.append(f"문항 사이에 {pause:g}초씩 쉰다 (모두 합쳐 약 {waits * pause / 60:.1f}분)")
    lines += [f"예상 최대 호출 수: {total}회 (실제는 이보다 적을 수 있다. 첫 시도에 성공하면 질문당 1회다)", "",
              f"실제로 실행하려면: 환경변수 {ALLOW_ENV}=1 을 설정하고 --confirm-calls {total} 을 붙인다.",
              "평가 호출은 logs/ 의 오늘 합계에 들어가므로 화면의 일일 한도(FANLOG_DAILY_CALL_LIMIT)에 영향을 준다."]
    return "\n".join(lines)


# ---------- 실행 ----------
def default_ask(question: str) -> dict:
    from app.text2sql import ask
    return ask(question, summarize_result=False)  # 채점에는 숫자만 필요하다: 요약 호출을 아낀다


def default_reference(sql: str):
    """정답 SQL 을 가드레일을 거쳐 읽기 전용으로 실행한다. (컬럼, 행)"""
    from app.db import run_query
    from app.sql_guard import validate_sql
    return run_query(validate_sql(sql))


def default_log(out: dict) -> None:
    from app.agent import write_ask_log  # 기존 로그 기록 함수를 그대로 쓴다: 화면의 일일 합계가 이 호출도 센다
    write_ask_log(out, LOG_SOURCE)


def default_preflight() -> None:
    """첫 OpenAI 호출 전에 읽기 전용 계정으로 DB 를 한 번 읽어 본다. 문제가 있으면 예외를 낸다."""
    _, rows = default_reference(PREFLIGHT_SQL)
    if not rows or not rows[0][0]:
        raise RuntimeError("dim_user 가 비어 있다")


def run(questions, configs, hard_cap: int, ask_fn=default_ask, reference_fn=default_reference, log_fn=default_log,
        clock=time.perf_counter, done=frozenset(), on_start=None, on_result=None,
        pause: float = 0, sleep_fn=time.sleep) -> dict:
    """문항을 구성별로 실행하고 채점한다. 돌려주는 값에는 행 값이 없다 (행 수와 요약값만).

    하드 상한: 다음 질문을 실행하기 전에 "지금까지 쓴 호출 + 그 질문의 최대 호출"이 상한을 넘으면 멈춘다.
    그래서 어떤 경우에도 실제 호출 수가 상한을 넘지 않는다. 멈춘 뒤의 문항은 모두 "호출 상한 초과"로 기록한다.

    done: 이미 끝난 (구성, 문항 id). 다시 묻지 않는다.
    on_start(구성, 문항): 모델에 묻기 직전에 부른다 (노출 기록). on_result(채점, 쓴 호출 수): 하나가 끝날 때마다 부른다 (중간 저장).
    pause: 문항과 문항 사이에 쉬는 초. 응답 시간에는 넣지 않는다.
    stopped: 계속해도 소용없는 오류로 멈췄으면 그 사유. 그 문항의 채점은 results 에 없다.
    """
    used, capped, results, asked_heldout, references = 0, False, [], [], {}
    asked_before = False

    def outcome(stopped=None):
        return {"results": results, "calls_used": used, "hard_cap": hard_cap, "stopped_by_call_limit": capped,
                "asked_heldout": asked_heldout, "stopped": stopped}

    for config in configs:
        per_question = ablation.calls_per_question(config)
        with ablation.applied(config):  # 나갈 때(예외가 나도) 앱을 원래대로 되돌린다
            for q in questions:
                if (config, q.id) in done:
                    continue
                if capped or used + per_question > hard_cap:
                    capped = True
                    results.append({**grading.not_run(q), "config": config, "elapsed_ms": 0})
                    continue
                # 정답 SQL 을 모델에 묻기 전에 실행한다: DB 가 끊겼다면 OpenAI 호출을 쓰기 전에 알 수 있다
                if q.reference_sql and q.id not in references:  # 문항당 한 번만 실행한다 (구성과 무관하다)
                    try:
                        references[q.id] = (reference_fn(q.reference_sql), None)
                    except Exception as e:  # 오류 원문에는 접속 정보가 섞일 수 있어 종류 이름만 남긴다
                        if stop_rules.is_connection_failure(e):
                            return outcome({"config": config, "id": q.id, "reason": stop_rules.connection_reason(e), "llm_calls": 0})
                        references[q.id] = (None, type(e).__name__)
                reference, reference_error = references.get(q.id, (None, None))
                if asked_before and pause > 0:
                    sleep_fn(pause)
                asked_before = True
                if on_start:
                    on_start(config, q)
                if q.split == "heldout" and q.id not in asked_heldout:
                    asked_heldout.append(q.id)
                started = clock()
                with stop_rules.watch() as seen:
                    out = ask_fn(q.question)
                elapsed_ms = int((clock() - started) * 1000)
                calls = int((out.get("usage") or {}).get("llm_calls", 0))
                used += calls
                try:
                    log_fn(out)
                except Exception:  # 로그 실패로 평가를 버리지 않는다 (그 호출은 일일 합계에서 빠진다)
                    pass
                reason = seen.stop_reason()
                if reason:  # 이 문항은 완료로 저장하지 않는다. 쓴 호출 수만 남긴다
                    return outcome({"config": config, "id": q.id, "reason": reason, "llm_calls": calls})
                row = {**grading.grade(q, out, reference, reference_error), "config": config, "elapsed_ms": elapsed_ms,
                       "llm_error": seen.llm_error_name()}
                results.append(row)
                if on_result:
                    on_result(row, used)
                if used > hard_cap:  # 질문 하나가 예상보다 많이 썼다면(있어서는 안 된다) 더 진행하지 않는다
                    capped = True
    return outcome()


def exposed_ids(questions, out_dir) -> list:
    """이미 모델에 보인 보류 문항. 결과 폴더를 바꿔 피해 가지 못하게 기본 폴더의 기록도 같이 본다."""
    seen = set()
    for folder in {Path(out_dir).resolve(), DEFAULT_OUT.resolve()}:
        seen |= set(exposure.load_registry(folder / exposure.REGISTRY_NAME))
    return [q.id for q in questions if q.split == "heldout" and q.id in seen]


def new_record(questions, configs, now: datetime, model, prints: dict, questions_path, answer_labels: dict,
               already_exposed: list) -> dict:
    """결과 파일의 첫 모양. 첫 호출 전에 저장하고, 실행하면서 채워 간다."""
    return {"run_id": f"run_{now:%Y%m%d_%H%M%S}", "started_at": now.isoformat(timespec="seconds"), "status": checkpoint.RUNNING,
            "model": model,  # 모델 이름은 비밀이 아니고 결과를 재현하려면 필요하다
            "configs": list(configs), "question_count": len(questions), "question_ids": [q.id for q in questions],
            "semantic_sha256": exposure.file_sha256(exposure.SEMANTIC_PATH),
            "profile_sha256": exposure.file_sha256(exposure.PROFILE_PATH),
            "questions_sha256": exposure.file_sha256(questions_path), "questions_file": Path(questions_path).name,
            "fingerprint": prints,
            # 정답 노출 표시를 실행 시점의 것으로 저장한다: 결과를 본 뒤 표시 파일을 고쳐도 이 실행의 집계는 바뀌지 않는다
            "answer_exposure": {q.id: answer_labels[q.id] for q in questions if q.id in answer_labels},
            "already_exposed": already_exposed,   # 비어 있지 않으면 첫 실행이 아니다 (--rerun-exposed 로 다시 돌린 것)
            "calls_used": 0, "hard_cap": 0, "stopped_by_call_limit": False,
            "sessions": [],        # 실행을 시작한 기록. 두 개 이상이면 이어서 돌린 실행이다
            "interruptions": [],   # 묻다가 완료하지 못한 문항 (멈춤 오류, 프로그램 꺼짐)
            "in_flight": None,     # 지금 묻고 있는 문항. 프로그램이 꺼지면 이 값이 남는다
            "asked_heldout": [], "results": []}


def run_and_save(record: dict, path: Path, questions, configs, session_cap: int, now: datetime, **deps) -> dict:
    """실행하면서 record 를 path 에 계속 저장한다. 새 실행과 이어하기가 같은 길을 쓴다."""
    checkpoint.close_in_flight(record)
    record["results"] = checkpoint.finished_rows(record)
    done, before = checkpoint.finished_keys(record), record["calls_used"]
    session = {"started_at": now.isoformat(timespec="seconds"), "already_done": len(done), "calls": 0, "ended": None}
    record["sessions"].append(session)
    # 상한은 "이전까지 쓴 호출 + 이번에 허락받은 호출"이다
    record.update(status=checkpoint.RUNNING, hard_cap=before + session_cap, stopped_by_call_limit=False)
    write_json(path, record)

    def on_start(config, q):
        if q.split == "heldout" and q.id not in record["asked_heldout"]:  # 노출 기록이 모델 호출보다 먼저다
            exposure.record_exposure(path.parent / exposure.REGISTRY_NAME, [q.id], record["semantic_sha256"], record["run_id"])
            record["asked_heldout"].append(q.id)
        record["in_flight"] = {"config": config, "id": q.id}
        write_json(path, record)

    def on_result(row, used):
        record["results"].append(row)
        record["in_flight"], session["calls"], record["calls_used"] = None, used, before + used
        write_json(path, record)

    outcome = run(questions, configs, session_cap, done=done, on_start=on_start, on_result=on_result, **deps)
    record["in_flight"], session["calls"], record["calls_used"] = None, outcome["calls_used"], before + outcome["calls_used"]
    if outcome["stopped"]:
        record["interruptions"].append(outcome["stopped"])
        record["status"] = session["ended"] = checkpoint.STOPPED
    else:
        record["results"] += [r for r in outcome["results"] if r["failure"] == grading.FAIL_CALL_LIMIT]
        record["stopped_by_call_limit"] = outcome["stopped_by_call_limit"]
        record["status"] = session["ended"] = checkpoint.STOPPED if outcome["stopped_by_call_limit"] else checkpoint.DONE
    write_json(path, record)
    return outcome


# ---------- 명령줄 ----------
def build_parser() -> argparse.ArgumentParser:
    p = argparse.ArgumentParser(prog="python -m eval.run_eval", description="FANLOG 평가 실행기 (기본은 dry-run)")
    p.add_argument("--questions", default=str(DEFAULT_QUESTIONS), help="질문 파일 (기본: eval/questions.yaml)")
    p.add_argument("--split", default="all", choices=("dev", "heldout", "all"))
    p.add_argument("--ids", default="", help="쉼표로 구분한 문항 id (비우면 전부)")
    p.add_argument("--configs", default="D", help="비교 실험 구성. 쉼표로 구분 (A,B,C,D). 기본은 D(지금 앱 그대로)")
    p.add_argument("--confirm-calls", type=int, default=None, help="dry-run 이 알려준 예상 최대 호출 수. 실제 실행에 필요")
    p.add_argument("--max-calls", type=int, default=None, help="하드 상한. 기본은 --confirm-calls 값")
    p.add_argument("--out", default=str(DEFAULT_OUT), help="결과 폴더 (기본: eval/results)")
    p.add_argument("--pause", type=float, default=DEFAULT_PAUSE, help="문항 사이에 쉬는 초 (기본 2). 0 이면 쉬지 않는다")
    p.add_argument("--rerun-exposed", action="store_true",
                   help="이미 모델에 보인 보류 문항을 일부러 새로 돌린다. 리포트에 '첫 실행이 아니다'라고 나온다. 멈춘 실행에는 --resume 을 쓴다")
    p.add_argument("--resume", default=None, help="멈춘 실행의 결과 파일. 처음과 같은 옵션을 주면 끝난 문항을 건너뛰고 이어서 실행한다")
    return p


def main(argv=None, env=None, out=None, **deps) -> int:
    """돌려주는 값은 종료 코드다. deps 는 테스트가 ask_fn, reference_fn, log_fn, preflight_fn, sleep_fn, now 를 바꿔 끼우는 자리다."""
    env = os.environ if env is None else env
    out = sys.stdout if out is None else out

    def say(text):
        print(text, file=out)

    args = build_parser().parse_args(argv)
    try:
        configs = parse_configs(args.configs)
        ids = [i.strip() for i in args.ids.split(",") if i.strip()]
        questions = select(load_questions(args.questions), args.split, ids or None)
        answer_labels = answer_exposure.load_for(args.questions)
        if not math.isfinite(args.pause) or args.pause < 0:
            raise ValueError("--pause 는 0 이상의 숫자여야 한다")
        exposed = exposed_ids(questions, Path(args.resume).parent if args.resume else args.out)
        prints = checkpoint.fingerprint(args.questions, env.get("FANLOG_MODEL"))
        record, done = None, set()
        if args.resume:
            record = checkpoint.load_for_resume(args.resume)
            checkpoint.check_same_conditions(record, configs, [q.id for q in questions], prints)
            done = checkpoint.finished_keys(record)
            if len(done) == len(configs) * len(questions):
                raise checkpoint.ResumeError("모든 문항이 이미 끝났다. 끝난 문항은 오답이어도 다시 돌리지 않는다")
    except ValueError as e:  # 질문 파일 오류, 노출 표시 파일 오류, 없는 id, 모르는 구성, 깨진 노출 기록, 이어하기 조건이 다름
        say(f"[중단] {e}")
        return EXIT_REFUSED
    total = worst_case_calls(questions, configs, done)

    if args.confirm_calls is None:  # dry-run: 여기서 끝난다. 어떤 호출도 하지 않는다
        say(plan_text(questions, configs, done, args.pause))
        if exposed and not args.resume:
            say(f"[주의] 이미 모델에 보인 보류 문항이 {len(exposed)}개 있다. 새 실행은 거부된다. 멈춘 실행이라면 --resume 을 쓴다.")
        if env.get(ALLOW_ENV) == "1":
            say(f"({ALLOW_ENV}=1 이 설정돼 있지만 --confirm-calls 가 없어서 실행하지 않았다.)")
        return EXIT_OK

    # 여기부터 실제 실행 요청이다. 조건을 하나씩 확인하고, 하나라도 안 맞으면 호출 0회로 끝낸다.
    problems = []
    if env.get(ALLOW_ENV) != "1":
        problems.append(f"환경변수 {ALLOW_ENV}=1 이 없다")
    if args.confirm_calls != total:
        problems.append(f"--confirm-calls {args.confirm_calls} 이 예상 최대 호출 수 {total} 과 다르다 (dry-run 을 다시 확인할 것)")
    if args.max_calls is not None and args.max_calls < 1:
        problems.append("--max-calls 는 1 이상이어야 한다")
    if not questions:
        problems.append("고른 문항이 없다")
    try:
        require_verified(questions)
    except UnverifiedQuestionError as e:
        problems.append(str(e))
    unlabeled = answer_exposure.missing_ids(answer_labels, questions)
    if unlabeled:
        problems.append("정답 노출 표시가 없는 문항이 있다: " + ", ".join(unlabeled))
    if exposed and not args.resume and not args.rerun_exposed:
        problems.append(f"이미 모델에 보인 보류 문항이 있다: {', '.join(exposed)}. 평가는 한 번만 실행한다. "
                        "멈춘 실행이라면 --resume 으로 잇고, 일부러 다시 돌릴 때만 --rerun-exposed 를 붙인다")
    if not env.get("FANLOG_MODEL"):
        problems.append("환경변수 FANLOG_MODEL 이 없다 (모델 없이 실행하면 질문마다 오류만 쌓인다)")
    if problems:
        say("[실행 거부] OpenAI 호출 0회.\n- " + "\n- ".join(problems))
        return EXIT_REFUSED

    session_cap = min(args.confirm_calls, args.max_calls) if args.max_calls is not None else args.confirm_calls
    now = deps.pop("now", None) or datetime.now()
    try:
        deps.pop("preflight_fn", default_preflight)()
    except Exception as e:  # 오류 원문에는 접속 정보가 섞일 수 있어 종류 이름만 알린다
        say(f"[실행 거부] OpenAI 호출 0회.\n- 읽기 전용 DB 확인에 실패했다 ({type(e).__name__}). DB 가 켜져 있는지 확인할 것")
        return EXIT_REFUSED

    if record is None:
        record = new_record(questions, configs, now, env.get("FANLOG_MODEL"), prints, args.questions, answer_labels, exposed)
        path = Path(args.out) / f"{record['run_id']}.json"
        if path.exists():  # 이미 있는 결과를 덮어쓰지 않는다
            say(f"[중단] 같은 이름의 결과 파일이 이미 있다: {path}")
            return EXIT_REFUSED
    else:
        path = Path(args.resume)
    say(f"[{'이어하기' if args.resume else '실행'}] 문항 {len(questions)}개, 구성 {','.join(configs)}, "
        f"끝난 것 {len(done)}건, 하드 상한 {session_cap}회\n결과 파일: {path}")
    how_to_resume = f"고친 뒤 같은 명령에서 --confirm-calls 를 빼고 --resume \"{path}\" 를 붙이면 남은 호출 수를 알려준다."
    try:
        outcome = run_and_save(record, path, questions, configs, session_cap, now, pause=args.pause, **deps)
    except KeyboardInterrupt:
        say(f"[멈춤] 사용자가 중단했다. 끝난 문항은 저장돼 있다. {how_to_resume}")
        return EXIT_STOPPED
    if outcome["stopped"]:
        s, finished = outcome["stopped"], len(checkpoint.finished_rows(record))
        say(f"[멈춤] {s['reason']}. 구성 {s['config']} 문항 {s['id']} 은 완료로 저장하지 않았다.\n"
            f"끝난 것 {finished}/{len(configs) * len(questions)}건, 이번 호출 {outcome['calls_used']}회. {how_to_resume}")
        return EXIT_STOPPED
    say(f"[완료] 호출 {outcome['calls_used']}회 / 상한 {session_cap}회 (전체 {record['calls_used']}회), 결과 파일: {path}")
    for config in configs:  # 거절 문항은 합치지 않는다 (README.md "결과를 보기 전에 고정한 규칙")
        rows = [r for r in record["results"] if r["config"] == config]
        answerable, refusal = ([r for r in rows if (r["expected_kind"] == "refusal") is flag] for flag in (False, True))
        text = f"구성 {config}: 답할 수 있는 문항 통과 {sum(r['passed'] for r in answerable)}/{len(answerable)}"
        say(text + (f", 거절 문항 통과 {sum(r['passed'] for r in refusal)}/{len(refusal)}" if refusal else ""))
    if outcome["stopped_by_call_limit"]:
        say("[주의] 호출 상한에 닿아 일부 문항을 실행하지 못했다 (실패 분류: 호출 상한 초과). "
            "실행하지 못한 문항은 --resume 으로 이어서 돌릴 수 있다.")
    return EXIT_OK


if __name__ == "__main__":
    sys.exit(main())

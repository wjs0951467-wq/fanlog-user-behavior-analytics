"""v2 의 비교용 값을 구해 결과 파일 옆에 저장한다. OpenAI 를 부르지 않고, 결과 파일(모델의 답변)을 고치지 않는다.

    python -m eval.v2_recompare eval/results/v2_run_YYYYMMDD_HHMMSS.json
실행기가 답변을 모두 저장한 뒤에 한 번 부른다. DB 가 꺼져 있었거나 시간 초과가 났으면 위 명령으로 비교만 다시 한다.
이미 구한 값은 그대로 두고 빠진 것만 구한다. 기본값은 사람이 확인한 파일에서 오므로 DB 가 없어도 비교 파일은 만들어진다.
"""
import argparse
import json
import sys
from pathlib import Path

from . import checkpoint, stop_rules, v2_reference
from .files import write_json


def default_query(sql: str):
    """비교용 고정 SQL 을 읽기 전용 계정으로 실행한다. 가드레일을 거치지 않는 이유는 v2_reference.py 에 있다."""
    from app.db import run_query
    return run_query(sql)


def path_for(run_path) -> Path:
    run_path = Path(run_path)
    return run_path.with_name(f"{run_path.stem}_compare.json")


def load_run(path) -> dict:
    """v2 의 결과 파일. 아니면 ValueError."""
    try:
        record = json.loads(Path(path).read_text(encoding="utf-8"))
    except (OSError, ValueError) as e:
        raise ValueError(f"결과 파일을 읽을 수 없다: {path} ({type(e).__name__})") from None
    if not isinstance(record, dict) or record.get("eval") != "v2":
        raise ValueError(f"v2 의 결과 파일이 아니다: {path}")
    return record


def load_compare(run_path):
    """비교 파일. 없거나 다른 실행의 것이면 None."""
    try:
        data = json.loads(path_for(run_path).read_text(encoding="utf-8"))
    except (OSError, ValueError):
        return None
    return data if isinstance(data, dict) and data.get("run_id") == load_run(run_path)["run_id"] and "values" in data else None


def sources() -> str:
    """비교용 값이 나온 두 파일의 요약값. 바뀌었으면 전에 구한 값을 쓰지 않는다."""
    return checkpoint._digest([v2_reference.SQL_PATH, v2_reference.ANSWERS_PATH])


def run(run_path, query_fn=default_query) -> str:
    """비교용 값을 구해 저장하고, 화면에 보여 줄 설명을 돌려준다."""
    record, before = load_run(run_path), load_compare(run_path)
    known = before["values"] if before and before["sources"] == sources() else None
    found = v2_reference.collect(record["question_ids"], query_fn, known, stop_rules.is_connection_failure)
    write_json(path_for(run_path), {"run_id": record["run_id"], "sources": sources(), **found})
    lines = [f"비교 파일: {path_for(run_path)}"]
    if found["skipped"]:
        lines.append(f"[주의] 구하지 못한 값 {len(found['skipped'])}개 (기본 비교는 된다): {'; '.join(found['skipped'][:5])}"
                     + (" ..." if len(found["skipped"]) > 5 else "")
                     + f"\n  비교만 다시 하기 (OpenAI 호출 0회): python -m eval.v2_recompare \"{run_path}\"")
    if found["base_differs"]:
        lines.append(f"[주의] 지금 DB 의 값이 사람이 확인한 값과 다르다: {', '.join(found['base_differs'])}. 데이터가 바뀌었는지 확인할 것")
    return "\n".join(lines)


def main(argv=None, out=None, query_fn=default_query) -> int:
    out = sys.stdout if out is None else out
    p = argparse.ArgumentParser(prog="python -m eval.v2_recompare", description="v2 의 비교만 다시 한다 (OpenAI 호출 0회)")
    p.add_argument("run_file")
    try:
        print(run(p.parse_args(argv).run_file, query_fn), file=out)
    except ValueError as e:   # ReferenceValueError 도 여기에 든다
        print(f"[중단] {e}", file=out)
        return 2
    return 0


if __name__ == "__main__":
    sys.exit(main())

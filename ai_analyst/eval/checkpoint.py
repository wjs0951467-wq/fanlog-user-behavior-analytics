"""중간 저장과 이어하기.

- 결과 파일은 문항 x 구성 하나가 끝날 때마다 다시 쓴다. 중간에 꺼져도 끝난 문항은 남는다.
- 이어하기는 끝난 문항을 건너뛰고 남은 문항만 실행한다. 끝난 문항은 오답이어도 다시 돌리지 않는다.
- 처음 실행할 때 입력과 코드의 지문을 저장해 두고, 하나라도 달라졌으면 이어하기를 거부한다.
  결과의 앞부분과 뒷부분이 서로 다른 조건에서 나오면 한 번의 평가라고 할 수 없기 때문이다.
"""
import hashlib
import json
from pathlib import Path

from . import answer_exposure, exposure, grading

ROOT = Path(__file__).resolve().parent.parent
RUNNING, STOPPED, DONE = "실행 중", "멈춤", "완료"
REQUIRED_KEYS = {"run_id", "configs", "question_ids", "fingerprint", "results", "calls_used", "asked_heldout", "sessions",
                 "interruptions", "in_flight", "answer_exposure"}


class ResumeError(ValueError):
    """이어하기를 할 수 없다."""


# ---------- 지문 ----------
def _digest(paths) -> str | None:
    """파일들의 이름과 내용의 sha256. 줄바꿈(CRLF/LF)만 다른 것은 같게 본다: Git 이 커밋이나 체크아웃 때 바꿀 수 있다."""
    h = hashlib.sha256()
    for path in sorted(Path(p) for p in paths):
        if not path.is_file():
            return None
        h.update(path.name.encode("utf-8") + b"\0" + path.read_bytes().replace(b"\r\n", b"\n") + b"\0")
    return h.hexdigest()


def fingerprint(questions_path, model: str) -> dict:
    """이 실행의 조건. 이어하기 때 하나라도 다르면 거부한다.

    앱 코드와 schema_profile.json 도 넣는다: 모델이 받는 프롬프트와 SQL 검사가 여기서 나오므로, 바뀌면 다른 시스템을 평가하는 것이다.
    """
    return {"질문 파일": _digest([questions_path]),
            "정답 노출 표시": _digest([answer_exposure.path_for(questions_path)]),
            "semantic_layer.yaml": _digest([exposure.SEMANTIC_PATH]),
            "schema_profile.json": _digest([exposure.PROFILE_PATH]),
            "모델 이름": model,
            "평가 코드 (eval/*.py)": _digest((ROOT / "eval").glob("*.py")),
            "앱 코드 (app/*.py)": _digest((ROOT / "app").glob("*.py"))}


# ---------- 이어하기 ----------
def load_for_resume(path) -> dict:
    path = Path(path)
    if not path.is_file():
        raise ResumeError(f"이어서 실행할 결과 파일이 없다: {path}")
    try:
        record = json.loads(path.read_text(encoding="utf-8"))
    except ValueError:
        raise ResumeError(f"결과 파일을 읽을 수 없다 (JSON 이 아니다): {path}") from None
    missing = REQUIRED_KEYS - set(record) if isinstance(record, dict) else REQUIRED_KEYS
    if missing:
        raise ResumeError(f"이어하기에 필요한 항목이 결과 파일에 없다: {', '.join(sorted(missing))}")
    return record


def check_same_conditions(record: dict, configs, question_ids, current: dict) -> None:
    """처음 실행과 조건이 같은지 본다. 다른 것을 전부 모아 알려준다."""
    saved = record["fingerprint"]
    changed = [name for name in {**saved, **current} if saved.get(name) != current.get(name)]
    if list(configs) != record["configs"]:
        changed.append(f"구성 (처음: {','.join(record['configs'])})")
    if list(question_ids) != record["question_ids"]:
        changed.append("고른 문항")
    if changed:
        raise ResumeError("처음 실행할 때와 달라진 것이 있어 이어서 실행할 수 없다: " + ", ".join(changed))


def finished_rows(record: dict) -> list:
    """끝난 채점. 호출 상한 때문에 묻지 못한 문항은 모델에 보인 적이 없으므로 끝난 것으로 보지 않는다."""
    return [r for r in record["results"] if r["failure"] != grading.FAIL_CALL_LIMIT]


def finished_keys(record: dict) -> set:
    return {(r["config"], r["id"]) for r in finished_rows(record)}


def close_in_flight(record: dict) -> None:
    """질문하는 도중에 프로그램이 꺼졌다면 그 사실을 적는다. 호출을 몇 번 썼는지는 알 수 없어 비워 둔다."""
    if record["in_flight"]:
        record["interruptions"].append({**record["in_flight"], "reason": "프로그램이 도중에 꺼짐", "llm_calls": None})
        record["in_flight"] = None

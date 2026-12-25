"""정답 노출 표시: 문항의 정답 숫자가 프롬프트나 개발용 답에 이미 있는가.

왜 필요한가
  값 프로파일(schema_profile.json)에는 열의 값별 개수가 들어 있어서, 어떤 문항은 정답 숫자가 프롬프트에 그대로 있다.
  그런 문항을 맞힌 것은 "SQL 을 잘 썼다"는 증거로 약하다. 그래서 노출이 없는 문항만의 정답률을 따로 적는다.

exposure.py 와 다르다: 그쪽은 "보류 질문을 모델에 보인 적이 있는가"를 기록하고, 이쪽은 "정답이 모델에게 보이는가"를 표시한다.

왜 질문 파일이 아니라 따로 두는가
  questions.py 의 로더는 모르는 키를 거부한다. 그 엄격함을 풀지 않으려고 질문 파일 옆에 "<질문 파일 이름>_answer_exposure.yaml" 로 둔다.
  모델에는 질문 문장만 전달되므로 이 표시는 모델에 가지 않는다 (tests/test_eval_heldout_v1.py 가 확인한다).
"""
from pathlib import Path

import yaml

AS_IS, DERIVABLE, NONE = "그대로 있음", "유도 가능", "없음"
LEVELS = (AS_IS, DERIVABLE, NONE)
SUFFIX = "_answer_exposure.yaml"


class AnswerExposureError(ValueError):
    """노출 표시 파일이 잘못됐거나 질문 파일과 맞지 않는다."""


def path_for(questions_path) -> Path:
    path = Path(questions_path)
    return path.with_name(path.stem + SUFFIX)


def load_for(questions_path) -> dict:
    """질문 파일 옆의 표시를 {문항 id: 단계} 로 읽는다. 파일이 없으면 빈 dict (개발용 질문 파일에는 표시가 없다)."""
    path = path_for(questions_path)
    if not path.is_file():
        return {}
    data = yaml.safe_load(path.read_text(encoding="utf-8"))
    entries = data.get("answer_exposure") if isinstance(data, dict) else None
    if not isinstance(entries, dict) or not entries:
        raise AnswerExposureError(f"{path.name}: 맨 위에 answer_exposure 매핑이 있어야 한다")
    problems = []
    for qid, entry in entries.items():
        if not isinstance(entry, dict) or set(entry) != {"level", "where"}:
            problems.append(f"{qid}: level 과 where 만 있어야 한다")
        elif entry["level"] not in LEVELS:
            problems.append(f"{qid}: level 은 {LEVELS} 중 하나여야 한다")
        elif not isinstance(entry["where"], str) or not entry["where"].strip():
            problems.append(f"{qid}: where(근거)가 비어 있다")
    if problems:
        raise AnswerExposureError(f"{path.name} 오류: " + "; ".join(problems))
    return {qid: entry["level"] for qid, entry in entries.items()}


def missing_ids(labels: dict, questions) -> list:
    """표시가 빠진 문항. 거절 문항은 정답 숫자가 없어서 표시하지 않는다. 표시 파일이 아예 없으면 검사하지 않는다."""
    if not labels:
        return []
    return [q.id for q in questions if q.expected_kind != "refusal" and q.id not in labels]

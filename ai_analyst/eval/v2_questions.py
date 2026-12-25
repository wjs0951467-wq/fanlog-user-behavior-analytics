"""두 번째 평가(v2)의 질문 파일(candidates_v2.yaml)을 읽는다.

v1 의 로더(questions.py)를 쓰지 않는 이유: v2 는 한 문항에 인정되는 해석이 여러 개이고, 되묻기나 전제 바로잡기가 정답일 수 있다.
정답 SQL 하나를 요구하는 v1 형식에 맞추면 이 기준을 적을 자리가 없다.
"""
from dataclasses import dataclass, field
from pathlib import Path

import yaml

EVAL_DIR = Path(__file__).resolve().parent
DEFAULT_QUESTIONS = EVAL_DIR / "candidates_v2.yaml"
REFUSAL_MEANINGS = ("되묻기", "데이터에 없음")   # 이 말로 시작하는 해석은 "답하지 않는 것이 답"이라 값으로 비교하지 않는다
VERIFICATION_KEYS = ("verified_by", "verified_on", "method", "result_value", "independent_check")


class V2QuestionError(ValueError):
    """v2 질문 파일이 잘못됐다."""


@dataclass(frozen=True)
class V2Question:
    id: str
    question: str
    intent: str
    interpretations: dict          # {키: 뜻}
    intent_keys: tuple             # 사용자의 의도에 맞는 해석
    accept_keys: tuple             # 인정하는 해석
    clarify: bool                  # 되묻거나 답할 수 없다고 한 답을 인정하는가
    must_state: dict = field(default_factory=dict)   # {키: 답변이나 가정에 밝혀야 하는 것}
    if_declined: tuple = ()        # 3월 매출이 실제로 줄었을 때만 인정하는 해석 (H20)
    conclusion: str = ""           # 숫자만 맞아서는 안 되고 답에 있어야 하는 결론
    rule: str = ""
    separate: str = ""             # 점수에 넣지 않고 따로 표시하는 것 (H12)
    answers: dict = field(default_factory=dict)      # {키: 확인한 값(글자)}. 사람이 판정할 때 보는 용도다
    verified: bool = False
    split: str = "heldout"         # v2 는 전부 보류 질문이다 (노출 기록과 재실행 거부의 대상)

    @property
    def refusal_key(self):
        """되묻기나 '데이터에 없음'을 뜻하는 해석의 키. 없으면 None."""
        return next((k for k, m in self.interpretations.items() if m.startswith(REFUSAL_MEANINGS)), None)


def _question(item: dict, problems: list) -> V2Question | None:
    where = item.get("id") or "(id 없음)"
    try:
        meanings = {i["key"]: i["meaning"] for i in item["interpretations"]}
        accept = item["accept"]
        q = V2Question(id=item["id"], question=item["question"], intent=item["intent"], interpretations=meanings,
                       intent_keys=tuple(i["key"] for i in item["interpretations"] if i["matches_intent"]),
                       accept_keys=tuple(accept["keys"]), clarify=accept["clarify"], must_state=dict(accept.get("must_state") or {}),
                       if_declined=tuple(accept.get("if_declined") or ()), conclusion=accept.get("conclusion") or "",
                       rule=accept.get("rule") or "", separate=accept.get("separate") or "", answers=dict(item.get("answers") or {}), verified=item["verified"])
    except (KeyError, TypeError) as e:
        problems.append(f"{where}: 필요한 항목이 없거나 모양이 다르다 ({e})")
        return None
    unknown = (set(q.accept_keys) | set(q.must_state) | set(q.if_declined) | set(q.answers)) - set(meanings)
    if unknown:
        problems.append(f"{where}: interpretations 에 없는 해석 {sorted(unknown)}")
    if not isinstance(q.clarify, bool) or not isinstance(q.verified, bool):
        problems.append(f"{where}: clarify 와 verified 는 true 나 false 여야 한다")
    if not q.accept_keys and not q.clarify:
        problems.append(f"{where}: 인정하는 답이 하나도 없다")
    if q.verified:  # 근거 없는 verified: true 를 막는다 (v1 과 같은 이유)
        proof = item.get("verification") or {}
        blank = [k for k in VERIFICATION_KEYS if not str(proof.get(k) or "").strip()] if isinstance(proof, dict) else list(VERIFICATION_KEYS)
        if blank:
            problems.append(f"{where}: verified: true 인데 verification 의 {', '.join(blank)} 가 없다")
    return q


def load(path=DEFAULT_QUESTIONS) -> tuple:
    """(문항 목록, 아직 정하지 않은 기준 목록). 잘못된 곳을 전부 모아 한 번에 알린다."""
    try:
        data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    except (OSError, yaml.YAMLError) as e:
        raise V2QuestionError(f"v2 질문 파일을 읽을 수 없다: {path} ({type(e).__name__})") from None
    if not isinstance(data, dict) or not isinstance(data.get("candidates_v2"), list) or "open_decisions" not in data:
        raise V2QuestionError("맨 위에 candidates_v2 목록과 open_decisions 가 있어야 한다")
    problems = []
    questions = [q for q in (_question(i, problems) for i in data["candidates_v2"] if isinstance(i, dict)) if q]
    ids = [q.id for q in questions]
    if len(set(ids)) != len(ids):
        problems.append("문항 id 가 겹친다")
    if problems:
        raise V2QuestionError("v2 질문 파일에 문제가 있다:\n- " + "\n- ".join(problems))
    return questions, list(data["open_decisions"] or [])


def known_exposure(path=DEFAULT_QUESTIONS) -> dict:
    """{문항: 설명}. 앱이 평소에 모델에게 주는 값에 정답이 이미 들어 있는 문항. 리포트의 한계에 적는다."""
    return dict(yaml.safe_load(Path(path).read_text(encoding="utf-8")).get("known_exposure") or {})

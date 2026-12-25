"""보조 지표: "값은 맞지만 형식 때문에 오답"인 문항을 사람이 표시한 파일을 읽는다.

주 지표(엄격한 채점의 정답률)는 이 표시로 바뀌지 않는다. 채점 코드가 형식 오답을 자동으로 구제하면, 결과를 본 뒤 규칙을 느슨하게 하는 것과 같아진다.
결과 파일에는 행 값이 없으므로, 사람이 결과 파일의 generated_sql 을 DBeaver 에서 실행해 보고 판단한다.

파일 모양
    run_id: run_20260101_090000        # 어느 실행을 봤는가 (결과 파일의 run_id 와 같아야 한다)
    reviewed_by: 담당자(사람)
    reviewed_on: "2026-01-01"
    items:                             # 해당하는 것이 없으면 []
      - {config: D, id: Q13, reason: 추가 열}
"""
from pathlib import Path

import yaml

from . import grading

REASONS = ("추가 열", "합계 행", "글자 형식")
KEYS = {"run_id", "reviewed_by", "reviewed_on", "items"}


class FormatReviewError(ValueError):
    """표시 파일이 잘못됐거나 이 실행과 맞지 않는다."""


def load(path, run: dict) -> dict:
    """{(구성, 문항 id): 이유}. "값 불일치"로 떨어진 답할 수 있는 문항만 표시할 수 있다.

    상수 SQL, 거절, 오류로 끝난 문항은 형식 문제가 아니므로 받지 않는다. 이미 통과한 문항도 받지 않는다.
    """
    data = yaml.safe_load(Path(path).read_text(encoding="utf-8"))
    if not isinstance(data, dict) or set(data) != KEYS or not isinstance(data["items"], list):
        raise FormatReviewError(f"표시 파일에는 {sorted(KEYS)} 가 있어야 하고 items 는 목록이어야 한다")
    if data["run_id"] != run.get("run_id"):
        raise FormatReviewError(f"표시 파일의 run_id({data['run_id']})가 결과 파일의 run_id({run.get('run_id')})와 다르다")
    if not str(data["reviewed_by"] or "").strip() or not str(data["reviewed_on"] or "").strip():
        raise FormatReviewError("reviewed_by 와 reviewed_on 을 적어야 한다 (사람이 판단한 기록이다)")
    eligible = {(r.get("config"), r["id"]) for r in run.get("results") or []
                if r["failure"] == grading.FAIL_VALUE and r["expected_kind"] != "refusal"}
    marks, problems = {}, []
    for item in data["items"]:
        if not isinstance(item, dict) or set(item) != {"config", "id", "reason"}:
            problems.append(f"{item}: config, id, reason 만 있어야 한다")
            continue
        key = (item["config"], item["id"])
        if item["reason"] not in REASONS:
            problems.append(f"{key}: reason 은 {REASONS} 중 하나여야 한다")
        if key not in eligible:
            problems.append(f"{key}: 이 실행에서 '{grading.FAIL_VALUE}'로 떨어진 문항이 아니다")
        if key in marks:
            problems.append(f"{key}: 두 번 적었다")
        marks[key] = item["reason"]
    if problems:
        raise FormatReviewError("표시 파일 오류: " + "; ".join(problems))
    return marks

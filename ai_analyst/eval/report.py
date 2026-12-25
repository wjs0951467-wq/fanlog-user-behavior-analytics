"""평가 리포트(마크다운). run_eval 이 저장한 결과 파일(JSON)을 읽어 글로 만든다. 호출도 DB 접속도 없다.

    python -m eval.report eval/results/run_YYYYMMDD_HHMMSS.json            (화면에 출력)
    python -m eval.report eval/results/run_....json --out eval/report.md   (파일로 저장)
    python -m eval.report eval/results/run_....json --review 표시파일.yaml  (사람이 표시한 "형식 때문에 오답"을 보조 지표로 더한다)

읽는 법 (리포트에도 같은 문장이 들어간다)
- 개발용(dev) 정확도와 보류(heldout) 정확도를 따로 적는다. 일반화의 근거는 보류 정확도뿐이다.
  개발용 문항은 시맨틱 레이어의 정의를 그 질문에 맞춰 고쳤으므로 높게 나오는 것이 당연하다.
- 문항 수가 적어서 정확도의 신뢰구간이 넓다. 그래서 점 하나(예: 80%)가 아니라 Wilson 95% 구간을 같이 적는다.
- 주 지표는 엄격한 채점의 정답률이다. 보류 문항 전체와 "정답 노출 없음" 문항을 나란히 적고, 거절 문항은 따로 적어 합치지 않는다.
- 호출 상한 때문에 실행하지 못한 문항과 정답 SQL 을 실행하지 못한 문항도 분모에 넣고 실패로 센다 (빼면 정확도가 부풀려진다).
"""
import argparse
import itertools
import json
import math
import sys
from collections import Counter
from pathlib import Path

from . import ablation, answer_exposure, exposure, format_review, grading
from .questions import CATEGORIES

SPLIT_NAMES = (("dev", "개발용"), ("heldout", "보류"))
Z_95 = 1.959963984540054  # 표준정규분포의 97.5% 분위수


def wilson_interval(passed: int, total: int, z: float = Z_95) -> tuple | None:
    """Wilson 점수 구간 (하한, 상한). 표본이 작거나 비율이 0, 1 에 가까워도 0~1 을 벗어나지 않는다.

    정규 근사 구간(p ± z*sqrt(p(1-p)/n))은 5문항 중 5개 통과면 구간 폭이 0 이 되어 "확실히 100%"처럼 보인다.
    Wilson 구간은 그 경우에도 하한이 1 보다 작게 나온다.
    """
    if total <= 0:
        return None
    if not 0 <= passed <= total:
        raise ValueError("통과 수는 0 이상 전체 이하여야 한다")
    p = passed / total
    denom = 1 + z * z / total
    center = (p + z * z / (2 * total)) / denom
    half = z * math.sqrt(p * (1 - p) / total + z * z / (4 * total * total)) / denom
    # 통과 0개(또는 전부)일 때 이론값은 정확히 0(또는 1)인데 부동소수점 오차로 1e-17 만큼 어긋난다. 구간이 비율을 벗어나지 않게 맞춘다.
    return min(p, max(0.0, center - half)), max(p, min(1.0, center + half))


def accuracy_text(passed: int, total: int) -> str:
    if total == 0:
        return "문항 없음"
    low, high = wilson_interval(passed, total)
    return f"{passed}/{total} = {passed / total:.1%} (95% 구간 {low:.1%} ~ {high:.1%})"


def _mean(values) -> str:
    values = list(values)
    return f"{sum(values) / len(values):.2f}" if values else "-"


def _table(header: list, rows: list) -> list:
    lines = ["| " + " | ".join(header) + " |", "|" + "---|" * len(header)]
    return lines + ["| " + " | ".join(str(c) for c in row) + " |" for row in rows]


def _of(results, config=None, split=None, category=None, refusal=None, ids=None) -> list:
    return [r for r in results
            if (config is None or r.get("config") == config) and (split is None or r["split"] == split)
            and (category is None or r["category"] == category)
            and (refusal is None or (r["expected_kind"] == "refusal") is refusal)
            and (ids is None or r["id"] in ids)]


def _accuracy(rows) -> str:
    return accuracy_text(_passed(rows), len(rows))


def compare_intervals(first, second) -> str:
    """두 구성의 Wilson 구간이 겹치는가. "겹침"이면 우열을 말하지 않는다."""
    if not first or not second:
        return "문항 없음"
    a, b = (wilson_interval(_passed(rows), len(rows)) for rows in (first, second))
    if a[0] <= b[1] and b[0] <= a[1]:
        return "겹침"
    return "안 겹침 (앞이 높음)" if a[0] > b[1] else "안 겹침 (뒤가 높음)"


def _passed(rows) -> int:
    return sum(bool(r["passed"]) for r in rows)


def build_report(run: dict, registry: dict | None = None, current_semantic_sha: str | None = None,
                 review: dict | None = None) -> str:
    """결과 dict 를 마크다운 문자열로 만든다.

    registry: 보류 질문 노출 기록(heldout_exposure.json). current_semantic_sha: 지금 semantic_layer.yaml 의 sha256.
    둘 다 주면 "보류 질문 노출 후 시맨틱 레이어가 바뀜" 경고를 판단한다.
    review: 사람이 표시한 "값은 맞지만 형식 때문에 오답" {(구성, 문항 id): 이유}. 보조 지표에만 쓰고 정답률은 바꾸지 않는다.
    """
    results = run.get("results") or []
    sessions, interruptions = run.get("sessions") or [], run.get("interruptions") or []
    configs = run.get("configs") or sorted({r.get("config", "D") for r in results})
    main_config = "D" if "D" in configs else (configs[-1] if configs else "D")
    labels = run.get("answer_exposure") or {}   # 실행 시점에 저장된 정답 노출 표시
    clean = {qid for qid, level in labels.items() if level == answer_exposure.NONE}
    lines = ["# FANLOG 평가 리포트", "",
             f"- 실행: {run.get('run_id', '?')} / 모델: {run.get('model') or '(기록 없음)'} / 구성: {', '.join(configs)}",
             f"- LLM 호출: {run.get('calls_used', '?')}회 (하드 상한 {run.get('hard_cap', '?')}회)",
             *([f"- **이어서 돌린 실행이다**: {len(sessions)}번에 나눠 실행했다 (아래 '실행 이력')"] if len(sessions) > 1 else []),
             f"- 시맨틱 레이어 sha256: {(run.get('semantic_sha256') or '(기록 없음)')[:16]}", ""]

    # ---------- 경고 ----------
    warnings = []
    planned = len(configs) * run.get("question_count", 0)
    if planned > len(results):  # 멈춘 실행. 빠진 문항은 분모에도 없어서 정확도가 결과처럼 보이면 안 된다
        warnings.append(f"**실행이 끝나지 않았다: {len(results)}/{planned}건.** 빠진 문항은 아래 정확도의 분모에도 없다. "
                        "이어하기로 끝낸 뒤의 리포트만 결과로 쓴다.")
    registry = registry or {}
    changed = set(exposure.contaminated_ids(registry, current_semantic_sha)) if registry and current_semantic_sha else set()
    run_sha = run.get("semantic_sha256")
    if registry and run_sha:  # 이 실행 자체가 "처음 보인 때와 다른 레이어"로 돌았는가
        changed |= {r["id"] for r in results if r["split"] == "heldout" and r["id"] in registry
                    and registry[r["id"]].get("semantic_sha256") != run_sha and r["failure"] != grading.FAIL_CALL_LIMIT}
    if changed:
        warnings.append(f"**{exposure.WARNING}** (문항: {', '.join(sorted(changed))}). "
                        "이 문항들의 결과는 일반화의 근거로 쓸 수 없다.")
    if current_semantic_sha and run_sha and current_semantic_sha != run_sha:
        warnings.append("이 실행 뒤에 semantic_layer.yaml 이 바뀌었다. 아래 수치는 지금의 시맨틱 레이어가 아니라 실행 당시의 것이다.")
    if run.get("stopped_by_call_limit"):
        n = sum(r["failure"] == grading.FAIL_CALL_LIMIT for r in results)
        warnings.append(f"호출 상한에 닿아 {n}건을 실행하지 못했다. 실행하지 못한 문항은 실패로 셌다.")
    n_ref = sum(r["failure"] == grading.FAIL_REFERENCE for r in results)
    if n_ref:
        warnings.append(f"정답 SQL 을 실행하지 못한 채점이 {n_ref}건 있다. 모델이 아니라 평가셋의 문제이며, 실패로 셌다.")
    n_llm = sum(r["failure"] == grading.FAIL_LLM for r in results)
    if n_llm:
        warnings.append(f"OpenAI 오류(시간 초과 포함)로 끝난 채점이 {n_llm}건 있다. 규칙대로 다시 실행하지 않고 오답으로 셌다.")
    # 노출 기록 파일이 없어도 알 수 있게, 실행할 때 저장해 둔 목록(already_exposed)도 본다
    again = sorted({r["id"] for r in results if r["id"] in registry and registry[r["id"]].get("first_run") != run.get("run_id")}
                   | set(run.get("already_exposed") or []))
    if again:
        warnings.append("이 실행은 첫 실행이 아니다. 이미 모델에 보인 보류 문항이 있다 "
                        f"(문항: {', '.join(again)}). 주 지표는 첫 실행의 결과다.")
    unlabeled = sorted({r["id"] for r in _of(results, split="heldout", refusal=False)} - set(labels)) if labels else []
    if unlabeled:
        warnings.append(f"정답 노출 표시가 없는 보류 문항이 있다 (문항: {', '.join(unlabeled)}). '노출 없음'에 넣지 않았다.")
    if warnings:
        lines += ["## 경고", ""] + [f"- {w}" for w in warnings] + [""]

    # ---------- 정확도 ----------
    lines += [f"## 정확도 (구성 {main_config}: {ablation.DESCRIPTIONS.get(main_config, '')})", ""]
    rows = []
    for split, name in SPLIT_NAMES:
        rows.append([name, _accuracy(_of(results, main_config, split, refusal=False))])
        if split == "heldout" and labels:
            rows.append(["보류 중 정답 노출 없음", _accuracy(_of(results, main_config, split, refusal=False, ids=clean))])
    for split, name in SPLIT_NAMES:
        refusals = _of(results, main_config, split, refusal=True)
        if refusals:
            rows.append([f"{name} 거절 문항 (따로 본다)", _accuracy(refusals)])
    lines += _table(["구분", "정확도"], rows) + [
        "",
        "- 주 지표는 엄격한 채점의 정답률이다. 거절 문항은 재는 것이 달라서 위 정확도에 합치지 않았다.",
        "- 정답 노출 없음: 정답 숫자가 프롬프트나 개발용 답에 없는 문항. 노출된 문항을 맞힌 것은 약한 증거라서 나란히 적는다."
        if labels else "- 이 실행에는 정답 노출 표시가 없다.",
        "- 일반화의 근거는 **보류 정확도뿐**이다. 개발용 문항은 시맨틱 레이어의 정의를 그 질문에 맞춰 고쳤으므로 높게 나오는 것이 당연하다.",
        "- 문항 수가 적은 소표본이라 **구간이 넓다**. 정확도는 한 숫자가 아니라 95% 구간(Wilson)으로 읽는다. "
        "구간이 겹치는 두 값은 차이가 있다고 말할 수 없다.", ""]

    # ---------- 카테고리별 ----------
    lines += ["## 카테고리별", ""]
    rows = []
    for category in CATEGORIES:
        dev, held = _of(results, main_config, "dev", category), _of(results, main_config, "heldout", category)
        if dev or held:
            rows.append([category, f"{_passed(dev)}/{len(dev)}" if dev else "-", f"{_passed(held)}/{len(held)}" if held else "-"])
    lines += _table(["카테고리", "개발용 (통과/문항)", "보류 (통과/문항)"], rows or [["(결과 없음)", "-", "-"]])
    lines += ["", "- 카테고리 하나의 문항 수는 더 적다. 이 표는 어디서 틀리는지 보는 용도이고, 카테고리 간 우열의 근거가 아니다.", ""]

    # ---------- 실패 분류 ----------
    lines += ["## 실패 분류", ""]
    picked = _of(results, main_config)
    counts = Counter(r["failure"] for r in picked if not r["passed"])
    rows = [[name, sum(1 for r in picked if r["failure"] == name and r["split"] == "dev"),
             sum(1 for r in picked if r["failure"] == name and r["split"] == "heldout")]
            for name in grading.FAILURE_CLASSES if counts.get(name)]
    lines += _table(["분류", "개발용", "보류"], rows or [["(실패 없음)", 0, 0]]) + [""]

    # ---------- OpenAI 오류 ----------
    lines += ["## OpenAI 오류로 오답이 된 수", ""]
    kinds = Counter((r.get("config"), r.get("llm_error") or "(종류 기록 없음)") for r in results if r["failure"] == grading.FAIL_LLM)
    rows = [[config, len([r for r in _of(results, config) if r["failure"] == grading.FAIL_LLM]),
             ", ".join(f"{kind} {n}" for (c, kind), n in sorted(kinds.items()) if c == config) or "-"] for config in configs]
    lines += _table(["구성", "합계", "종류 (시간 초과는 APITimeoutError)"], rows)
    lines += ["", "- 모델의 실력과 무관한 오답이다. 다시 실행하지 않았고 위 정확도의 분모에 들어 있다.", ""]

    # ---------- 실행 이력 ----------
    if len(sessions) > 1 or interruptions:
        lines += ["## 실행 이력", ""]
        rows = [[n, s["started_at"], s["already_done"], s["calls"], s["ended"] or "프로그램이 도중에 꺼짐"]
                for n, s in enumerate(sessions, 1)]
        lines += _table(["번째", "시작", "그때까지 끝난 건수", "이번 호출", "끝난 모양"], rows) + [""]
        if interruptions:
            rows = [[i["config"], i["id"], i["reason"], "모름" if i["llm_calls"] is None else i["llm_calls"]] for i in interruptions]
            lines += ["완료로 저장하지 않은 시도", "", *_table(["구성", "문항", "사유", "쓴 호출"], rows), ""]
        lines += ["- 이어하기는 끝난 문항을 다시 돌리지 않는다. 질문 파일, 시맨틱 레이어, 모델 이름, 코드가 처음과 같을 때만 허용한다.",
                  "- 멈춘 문항은 이어하기에서 처음부터 다시 물었다. 쓴 호출이 '모름'이면 전체 호출 수에 들어 있지 않다.", ""]

    # ---------- 보조 지표 ----------
    lines += ["## 보조 지표: 값은 맞지만 형식 때문에 오답", ""]
    if review is None:
        lines += ["- 아직 사람이 표시하지 않았다. 후보는 '값 불일치'로 떨어진 아래 문항이다 (generated_sql 을 실행해 보고 판단한다).", ""]
        rows = [[r.get("config"), r["id"], r["detail"]] for r in _of(results, refusal=False) if r["failure"] == grading.FAIL_VALUE]
        lines += _table(["구성", "문항", "채점 설명"], rows or [["-", "(후보 없음)", "-"]]) + [""]
    else:
        rows = []
        for config in configs:
            held = {r["id"] for r in _of(results, config, "heldout", refusal=False)}
            marked = {qid: reason for (c, qid), reason in review.items() if c == config}
            counts = Counter(marked.values())
            rows.append([config, len(marked), *(counts.get(reason, 0) for reason in format_review.REASONS),
                         len(set(marked) & held & clean) if labels else "-"])
        lines += _table(["구성", "합계", *format_review.REASONS, "그중 정답 노출 없음"], rows)
        lines += ["", "- 사람이 표시한 수다. 위의 정확도는 이 표시로 바뀌지 않는다.", ""]

    # ---------- 호출 수와 응답 시간 ----------
    lines += ["## 평균 호출 수와 응답 시간", ""]
    rows = []
    for config in configs:
        ran = [r for r in _of(results, config) if r["failure"] != grading.FAIL_CALL_LIMIT]
        rows.append([config, ablation.DESCRIPTIONS.get(config, ""), len(ran), _mean(r["llm_calls"] for r in ran),
                     _mean(r.get("elapsed_ms", 0) / 1000 for r in ran)])
    lines += _table(["구성", "설명", "실행한 문항", "평균 LLM 호출", "평균 응답 시간(초)"], rows)
    lines += ["", "- 평균은 실제로 실행한 문항만으로 낸다 (호출 상한으로 실행하지 못한 문항 제외). 응답 시간에는 DB 실행 시간이 포함된다.", ""]

    # ---------- 비교 실험 ----------
    if len(configs) > 1:
        lines += ["## 비교 실험 (구성별)", ""]
        rows = []
        for config in configs:
            rows.append([config, ablation.DESCRIPTIONS.get(config, ""), _accuracy(_of(results, config, "dev", refusal=False)),
                         _accuracy(_of(results, config, "heldout", refusal=False)),
                         _accuracy(_of(results, config, "heldout", refusal=False, ids=clean)) if labels else "표시 없음",
                         _accuracy(_of(results, config, "heldout", refusal=True))])
        lines += _table(["구성", "설명", "개발용 정확도", "보류 정확도", "보류 중 정답 노출 없음", "보류 거절 문항"], rows)
        rows = []
        for first, second in itertools.combinations(configs, 2):
            whole, unexposed = (compare_intervals(*(_of(results, c, "heldout", refusal=False, ids=ids) for c in (first, second)))
                                for ids in (None, clean))
            # B~D 의 프롬프트에는 값 프로파일(정답 노출)이 있고 A 에는 없다. A 와의 차이는 노출 없는 문항에서도 같은 방향이어야 말한다
            enough = whole.startswith("안 겹침") and (first != "A" or not labels or unexposed == whole)
            rows.append([f"{first} - {second}", whole, unexposed if labels else "표시 없음",
                         "차이가 있다" if enough else "우열을 말하지 않는다"])
        lines += ["", "95% 구간 비교 (보류 문항, 거절 제외)", ""]
        lines += _table(["구성", "보류 전체", "정답 노출 없음", "말할 수 있는 것"], rows)
        lines += ["", "- 구성 간 개선의 근거는 보류 정확도를 우선한다. 구간이 겹치면 '나아졌다'고 쓰지 않는다.",
                  "- 구성 A 의 프롬프트에는 값 프로파일이 없고 B~D 에는 있다. 그래서 A 와의 차이는 정답 노출 없는 문항에서도 같을 때만 말한다.",
                  "- 재시도와 거짓 거절 교정은 같은 반복문이라 따로 떼어 보지 못했다 (구성 D 가 둘을 함께 켠다).", ""]

    lines += ["## 이 리포트에 없는 것", "",
              "- 행 값은 저장하지 않았다. 문항별 결과에는 행 수와 요약값(해시)만 있다.",
              "- 요약(summary)과 가정(assumptions)의 품질은 채점하지 않았다. SQL 실행 결과만 정답과 비교했다.", ""]
    return "\n".join(lines)


def main(argv=None, out=None) -> int:
    out = sys.stdout if out is None else out
    p = argparse.ArgumentParser(prog="python -m eval.report", description="평가 결과 파일로 마크다운 리포트를 만든다 (호출 없음)")
    p.add_argument("result_file", help="run_eval 이 저장한 결과 JSON")
    p.add_argument("--review", default=None, help="사람이 표시한 '값은 맞지만 형식 때문에 오답' 파일 (YAML)")
    p.add_argument("--out", default=None, help="저장할 마크다운 파일 (없으면 화면에 출력)")
    args = p.parse_args(argv)
    path = Path(args.result_file)
    run = json.loads(path.read_text(encoding="utf-8"))
    registry = exposure.load_registry(path.parent / exposure.REGISTRY_NAME)
    try:
        review = format_review.load(args.review, run) if args.review else None
    except format_review.FormatReviewError as e:
        print(f"[중단] {e}", file=out)
        return 2
    text = build_report(run, registry, exposure.file_sha256(exposure.SEMANTIC_PATH), review)
    if args.out:
        Path(args.out).write_text(text, encoding="utf-8")
        print(f"리포트를 저장했다: {args.out}", file=out)
    else:
        print(text, file=out)
    return 0


if __name__ == "__main__":
    sys.exit(main())

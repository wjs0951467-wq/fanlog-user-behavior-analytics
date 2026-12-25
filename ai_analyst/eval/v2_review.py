"""v2 의 판정표를 만든다 (OpenAI 와 DB 를 부르지 않는다).

    python -m eval.v2_review eval/results/v2_run_YYYYMMDD_HHMMSS.json
결과 파일 옆에 두 개를 만든다. 둘 다 결과 값이 들어 있어 git 에서 제외되는 폴더에만 둔다.
- ..._review.csv : 사람이 채우는 표 (엑셀). 판정과 이유 칸이 비어 있다. 판정 칸에는 "의도 일치", "다른 해석 인정", "오답" 중 하나를 적는다.
- ..._review.md  : 같은 내용을 읽기 좋게 펼친 것
이미 있으면 덮어쓰지 않는다: 사람이 적은 판정이 지워지면 되돌릴 수 없다.
판정을 모두 채운 뒤 v2_report.py 로 리포트를 만든다.
"""
import argparse
import csv
import io
import sys
from pathlib import Path

from . import checkpoint, grading, v2_compare, v2_questions, v2_recompare

INTENT, OTHER, WRONG = "의도 일치", "다른 해석 인정", "오답"
VERDICTS = (INTENT, OTHER, WRONG)
VERDICT, REASON, SEPARATE = f"판정 ({' / '.join(VERDICTS)})", "이유", "따로 표시 (점수에 넣지 않음)"
HEADER = ["문항", "질문", "의도", "인정 기준", "확인한 값", "답변", "가정", "SQL", "결과 값", "자동 비교 결과 (후보)", VERDICT, REASON, SEPARATE]
MAX_ROWS_SHOWN = 40


def criteria(q) -> str:
    accepted = [f"해석 {', '.join(q.accept_keys)}"] if q.accept_keys else []
    if q.clarify:
        accepted.append("되묻기나 답할 수 없다는 답")
    by_text = {}
    for k, v in q.must_state.items():
        by_text.setdefault(v, []).append(k)
    stated = [f"{', '.join(ks)} 는 밝혀야 함: {v}" for v, ks in by_text.items()]
    conclusion = [f"결론: {q.conclusion}"] if q.conclusion else []
    return ". ".join(s.rstrip(".") for s in ["인정: " + " / ".join(accepted), *stated, *conclusion, *([q.rule] if q.rule else [])]) + "."


def answers_text(q) -> str:
    """판정하는 사람이 보는 정답 값. 인정하지 않는 해석도 적는다 (그 값이 나왔을 때 알아볼 수 있게)."""
    return "\n".join(f"{k}{'' if k in q.accept_keys or k == q.refusal_key else ' (인정하지 않음)'}. {q.interpretations[k]}: {v}" for k, v in q.answers.items())


def answer_text(row) -> str:
    if row["status"] == grading.REFUSED:
        return f"(답하지 않음) {row['refusal']}"
    if row["status"] != grading.ANSWERED:
        return f"(실패) {row['status']}: {row['error'] or ''}"
    return row["answer"] or "(답변 문장 없음: 요약 호출이 실패함)"


def values_text(row) -> str:
    if row["status"] != grading.ANSWERED:
        return ""
    shown = [" | ".join(row["columns"])] + [" | ".join("" if c is None else str(c) for c in r) for r in row["rows"][:MAX_ROWS_SHOWN]]
    if len(row["rows"]) > MAX_ROWS_SHOWN:
        shown.append(f"... 모두 {row['row_count']}행 (나머지는 결과 파일에 있다)")
    return "\n".join(shown)


def table(record: dict, questions, values: dict) -> list:
    """문항마다 한 줄 (HEADER 순서). 묻지 못한 문항도 빠뜨리지 않고 적는다."""
    rows, lines = {r["id"]: r for r in record["results"]}, []
    for q in questions:
        row = rows.get(q.id)
        if row is None:
            lines.append([q.id, q.question, q.intent, criteria(q), answers_text(q), "(아직 묻지 않음)"] + [""] * 7)
            continue
        auto = v2_compare.to_text(v2_compare.compare(q, row, values[q.id]))
        lines.append([q.id, q.question, q.intent, criteria(q), answers_text(q), answer_text(row), "\n".join(f"• {a}" for a in row["assumptions"]),
                      row["sql"] or "", values_text(row), auto, "", "", f"{q.separate}: " if q.separate else ""])
    return lines


def _cell(text: str) -> str:
    # 엑셀은 = + - @ 로 시작하는 칸을 수식으로 읽는다. 모델이 쓴 글자가 수식으로 실행되지 않게 앞에 ' 를 붙인다
    return "'" + text if text[:1] in ("=", "+", "-", "@") else text


def to_csv(lines) -> str:
    buffer = io.StringIO()
    csv.writer(buffer, lineterminator="\r\n").writerows([HEADER] + [[_cell(c) for c in line] for line in lines])
    return buffer.getvalue()


def to_markdown(record, lines, skipped=()) -> str:
    parts = [f"# v2 판정용 자료: {record['run_id']}", "",
             f"모델 {record['model']}, 구성 D, 상태 {record['status']}, 호출 {record['calls_used']}회, 답 {len(record['results'])}/{len(lines)}개.",
             "자동 비교는 후보일 뿐이다. 정답과 오답은 사람이 정한다. 판정은 같은 이름의 CSV 에 적는다."]
    if record["already_exposed"]:
        parts.append(f"**첫 실행이 아니다**: 이미 모델에 보인 문항 {', '.join(record['already_exposed'])}")
    if skipped:
        parts.append(f"자동 비교에 쓰지 못한 값 {len(skipped)}개: " + "; ".join(skipped))
    for q, question, intent, rule, checked, answer, assumptions, sql, values, auto, *_ in lines:
        parts += ["", f"## {q}. {question}", "", f"- 의도: {intent}", f"- {rule}", "", "**확인한 값**", "", *[f"- {c}" for c in checked.splitlines()], "", f"**답변**: {answer}", "", "**가정**", "", assumptions or "없음", "",
                  "**자동 비교 (후보)**", "", *([f"- {a}" for a in auto.splitlines()] or ["없음"])]
        for name, lang, body in (("결과 값", "text", values), ("SQL", "sql", sql)):
            if body:
                parts += ["", f"**{name}**", "", f"````{lang}", body, "````"]
    return "\n".join(parts) + "\n"


def criteria_unchanged(record, questions_path) -> bool:
    return checkpoint._digest([questions_path]) == record["fingerprint"]["질문 파일"]


def main(argv=None, out=None) -> int:
    out = sys.stdout if out is None else out
    p = argparse.ArgumentParser(prog="python -m eval.v2_review", description="v2 판정표 만들기 (호출 0회)")
    p.add_argument("run_file")
    p.add_argument("--questions", default=str(v2_questions.DEFAULT_QUESTIONS))
    args = p.parse_args(argv)
    path = Path(args.run_file)
    try:
        record, compared = v2_recompare.load_run(path), v2_recompare.load_compare(path)
        if compared is None:  # 표는 한 번 만들면 덮어쓰지 않으므로 비교 없이 만들지 않는다
            raise ValueError(f"자동 비교를 아직 하지 않았다. 먼저 실행할 것 (OpenAI 호출 0회): python -m eval.v2_recompare \"{path}\"")
        # 기준이 실행 뒤에 바뀌었으면 알려야 한다: 결과를 보고 기준을 고친 것일 수 있다
        same = criteria_unchanged(record, args.questions)
        questions = [q for q in v2_questions.load(args.questions)[0] if q.id in record["question_ids"]]
    except (OSError, ValueError, KeyError) as e:
        print(f"[중단] {e}", file=out)
        return 2
    targets = [path.with_name(f"{path.stem}_review.{ext}") for ext in ("csv", "md")]
    existing = [t for t in targets if t.exists()]
    if existing:
        print(f"[중단] 이미 있다: {existing[0]}. 판정이 적혀 있을 수 있어 덮어쓰지 않는다. 다시 만들려면 파일 이름을 바꿔 둘 것", file=out)
        return 2
    lines = table(record, questions, compared["values"])
    warning = "" if same else "\n**주의: 질문 파일(판정 기준)이 실행한 뒤에 바뀌었다.**\n"
    targets[0].write_text(to_csv(lines), encoding="utf-8-sig", newline="")
    targets[1].write_text(to_markdown(record, lines, compared["skipped"]) + warning, encoding="utf-8")
    print(f"만든 파일:\n  {targets[0]}\n  {targets[1]}{warning}", file=out)
    if compared["skipped"]:
        print(f"[주의] 비교용 값 {len(compared['skipped'])}개를 구하지 못한 채로 만들었다. 비교를 다시 한 뒤 새로 만들려면 위 두 파일의 이름을 바꿔 둘 것", file=out)
    print(f"'{VERDICT}' 칸을 모두 채운 뒤: python -m eval.v2_report \"{path}\"", file=out)
    return 0


if __name__ == "__main__":
    sys.exit(main())

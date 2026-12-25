"""사람이 채운 v2 판정표로 리포트를 만든다 (OpenAI 와 DB 를 부르지 않는다).

    python -m eval.v2_report eval/results/v2_run_YYYYMMDD_HHMMSS.json
- 의도 일치 수와 타당한 해석 인정 수(의도 일치 + 다른 해석 인정)를 나란히 적고 Wilson 95% 구간을 붙인다.
- 판정 칸이 하나라도 비었거나 정해 둔 말이 아니면 점수를 내지 않는다: 남은 문항이 빠진 점수는 실제보다 좋아 보일 수 있다.
- v1 의 점수와 합치거나 비교하지 않는다. 질문과 채점 방법이 다르다.
"""
import argparse
import csv
import io
import sys
from pathlib import Path

from . import checkpoint, grading, v2_questions, v2_recompare
from .report import accuracy_text
from .v2_review import INTENT, OTHER, REASON, SEPARATE, VERDICT, VERDICTS, WRONG, criteria_unchanged


class ReportError(ValueError):
    """점수를 낼 수 없다."""


def read_table(path) -> list:
    """판정표를 읽는다. 엑셀은 저장할 때 글자 인코딩(cp949)이나 구분 글자(탭, 세미콜론)를 바꿀 수 있어 함께 받아 준다."""
    try:
        raw = Path(path).read_bytes()
    except OSError as e:
        raise ReportError(f"판정표를 읽을 수 없다: {path} ({type(e).__name__})") from None
    for encoding in ("utf-8-sig", "cp949"):
        try:
            text = raw.decode(encoding)
            break
        except UnicodeDecodeError:
            continue
    else:
        raise ReportError("판정표의 글자 인코딩을 알 수 없다. 엑셀에서 'CSV UTF-8' 로 저장할 것")
    for delimiter in ",\t;":
        rows = list(csv.DictReader(io.StringIO(text, newline=""), delimiter=delimiter))
        if rows and {"문항", "질문", VERDICT, REASON} <= set(rows[0]):
            return rows
    raise ReportError(f"판정표에 필요한 열이 없다: 문항, 질문, {VERDICT}, {REASON}")


def check(record, questions, rows) -> dict:
    """{문항: (판정, 이유, 따로 표시)}. 문제가 하나라도 있으면 전부 모아 알리고 점수를 내지 않는다."""
    results, problems = {r["id"]: r for r in record["results"]}, []
    if record["status"] != checkpoint.DONE:
        problems.append(f"실행이 끝나지 않았다 (상태: {record['status']}). --resume 으로 남은 문항을 먼저 실행할 것")
    ids = [(r["문항"] or "").strip() for r in rows]
    if sorted(ids) != sorted(record["question_ids"]):
        problems.append("판정표의 문항이 실행한 문항과 다르다 (빠졌거나 겹쳤거나 다른 실행의 표다)")
    text, found, blank = {q.id: q.question for q in questions}, {}, []
    for qid, r in zip(ids, rows):
        verdict = (r[VERDICT] or "").strip()
        if qid in text and " ".join((r["질문"] or "").split()) != " ".join(text[qid].split()):
            problems.append(f"{qid}: 질문 문장이 다르다 (줄이 밀렸는지 확인할 것)")
        if not verdict:
            blank.append(qid)
        elif verdict not in VERDICTS:
            problems.append(f"{qid}: 판정 '{verdict}' 은 {', '.join(VERDICTS)} 중 하나가 아니다")
        elif verdict != WRONG and qid in results and results[qid]["status"] not in (grading.ANSWERED, grading.REFUSED):
            problems.append(f"{qid}: 답을 내지 못한 문항({results[qid]['status']})은 '{WRONG}' 이어야 한다")
        found[qid] = (verdict, (r[REASON] or "").strip(), (r.get(SEPARATE) or "").strip())
    if blank:
        problems.append(f"판정 칸이 비어 있다: {', '.join(blank)}")
    if problems:
        raise ReportError("점수를 내지 않는다.\n- " + "\n- ".join(problems))
    return found


def _cell(text: str) -> str:
    return " ".join(str(text).split()).replace("|", "\\|")


def build(record, questions, verdicts, compared, exposure_notes: dict, unchanged: bool) -> str:
    total, results = len(verdicts), {r["id"]: r for r in record["results"]}
    count = {v: sum(x[0] == v for x in verdicts.values()) for v in VERDICTS}
    lines = [f"# v2 평가 리포트: {record['run_id']}", "",
             f"사람이 쓴 자연스러운 질문 {total}개에 지금 앱(구성 D)이 낸 답을 사람이 판정했다. 모델 {record['model']}, 실행 시작 {record['started_at']}.", ""]
    if record["already_exposed"]:
        lines += [f"**첫 실행이 아니다**: 이미 모델에 보인 문항 {', '.join(record['already_exposed'])}", ""]
    if not unchanged:
        lines += ["**주의: 질문 파일(판정 기준)이 실행한 뒤에 바뀌었다. 결과를 보고 기준을 고쳤는지 확인해야 한다.**", ""]
    lines += ["## 결과", "", "| 의도 일치 | 타당한 해석 인정 (의도 일치 포함) |", "|---|---|",
              f"| {accuracy_text(count[INTENT], total)} | {accuracy_text(count[INTENT] + count[OTHER], total)} |", "",
              f"- 의도 일치 {count[INTENT]}, 다른 해석 인정 {count[OTHER]}, 오답 {count[WRONG]}. 구간은 Wilson 95% 구간이다.",
              "- 두 수는 같은 답을 다른 엄격함으로 센 것이다. 어느 한쪽만 인용하지 않는다.",
              "- v1 의 점수와 합치거나 비교하지 않는다. 질문과 채점 방법이 다르다.", "",
              "## 문항별 판정", "", "| 문항 | 판정 | 이유 |", "|---|---|---|"]
    lines += [f"| {q.id} | {verdicts[q.id][0]} | {_cell(verdicts[q.id][1]) or '(적지 않음)'} |" for q in questions]
    separate = [q for q in questions if q.separate]
    if separate:
        lines += ["", "## 점수에 넣지 않은 표시", ""] + [f"- {q.id}: {_cell(verdicts[q.id][2]) or q.separate + ': (적지 않음)'}" for q in separate]
    failed = [r["id"] for r in results.values() if r["failure"]]
    no_sentence = [r["id"] for r in results.values() if r["status"] == grading.ANSWERED and not r["answer"]]
    lines += ["", "## 실행 기록", "", f"- LLM 호출 {record['calls_used']}회. 답을 내지 못한 문항: {', '.join(failed) or '없음'}. 답변 문장이 없는 문항: {', '.join(no_sentence) or '없음'}.",
              f"- 이어서 돌린 횟수 {len(record['sessions']) - 1}회, 멈춘 기록 {len(record['interruptions'])}건."]
    if compared and compared["base_differs"]:
        lines.append(f"- 실행 때의 DB 값이 사람이 확인한 값과 다른 문항: {', '.join(compared['base_differs'])}")
    lines += ["", "## 한계", "", f"- 문항이 {total}개라 구간이 넓다. 가상 데이터, 모델 1개, 실행 1회, 구성 D 하나다.",
              "- 사람이 판정했다. 판정 기준은 정답 값을 확인한 뒤, 모델에 묻기 전에 정했다.",
              "- 정답 SQL 은 AI 가 썼고 사람이 실행해 확인했다. H05 와 H12 는 독립 확인이 약하다."]
    lines += [f"- {qid} 는 정답 값이 프롬프트에 이미 있다: {_cell(note)}" for qid, note in exposure_notes.items() if qid in verdicts]
    return "\n".join(lines) + "\n"


def main(argv=None, out=None) -> int:
    out = sys.stdout if out is None else out
    p = argparse.ArgumentParser(prog="python -m eval.v2_report", description="사람이 채운 판정표로 v2 리포트를 만든다 (호출 0회)")
    p.add_argument("run_file")
    p.add_argument("--review", default=None, help="채운 판정표 (기본: 결과 파일 옆의 _review.csv)")
    p.add_argument("--questions", default=str(v2_questions.DEFAULT_QUESTIONS))
    p.add_argument("--out", default=None, help="리포트 파일 (기본: 결과 파일 옆의 _report.md)")
    args = p.parse_args(argv)
    path = Path(args.run_file)
    try:
        record = v2_recompare.load_run(path)
        questions = [q for q in v2_questions.load(args.questions)[0] if q.id in record["question_ids"]]
        verdicts = check(record, questions, read_table(args.review or path.with_name(f"{path.stem}_review.csv")))
        text = build(record, questions, verdicts, v2_recompare.load_compare(path), v2_questions.known_exposure(args.questions),
                     criteria_unchanged(record, args.questions))
    except ValueError as e:
        print(f"[중단] {e}", file=out)
        return 2
    target = Path(args.out) if args.out else path.with_name(f"{path.stem}_report.md")
    target.write_text(text, encoding="utf-8")
    print(f"리포트: {target}", file=out)
    return 0


if __name__ == "__main__":
    sys.exit(main())

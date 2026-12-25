"""v2 의 자동 비교: 답의 결과 값이 어떤 해석의 값과 맞는지 "후보"만 표시한다. 정답과 오답은 정하지 않는다.

- 열이나 행이 더 있어도 그 해석에 꼭 필요한 값이 있으면 후보다. v1 의 엄격한 채점과 다르다: v2 는 사람이 답변 문장까지 읽고 판정한다.
- 이름이 있는 값(아티스트, 상품)은 이름과 값이 같은 행에 있어야 한다. 숫자만 보면 우연히 맞는 일이 많다.
- 맞는 해석이 없다고 오답이 아니다: 비교용 값은 자주 나올 해석만 구해 두었다. 인정되는 다른 계산은 사람이 SQL 을 보고 판단한다.
- 반대로 후보라고 정답도 아니다: 작은 숫자는 우연히 같을 수 있고, 답변 문장의 결론은 보지 않는다.
"""
import re

from . import grading
from .v2_reference import BASE

VALUE_MATCH, NAME_ONLY = "값 일치", "이름만 일치"
LISTED, NOT_LISTED = "인정 목록에 있음", "인정 목록에 없음"   # "정답"이라는 뜻이 아니다. 판정은 사람이 한다
SMALL = 10   # 이보다 작은 숫자 하나로 맞은 것은 우연일 수 있다고 적는다
# 순서나 달을 적은 열의 숫자(1, 2, 3)는 답의 값이 아니다. 작은 정답과 우연히 같아지지 않게 뺀다
LABEL_COLUMN = re.compile(r"(month|mon|month_num|month_number|rank|rn|ranking|year|월|순위|연도)", re.IGNORECASE)


# ---------- 값 하나 비교 ----------
def _decimals(x: float) -> int:
    text = repr(round(float(x), 10))
    return len(text.split(".")[1]) if "." in text and "e" not in text and not text.endswith(".0") else 0


class Rounded(float):
    """결과 표의 숫자와, 그 열에서 가장 긴 소수 자릿수.

    자릿수를 열에서 보는 이유: ROUND(x, 1) 의 13.0 은 저장하면 13 과 구별되지 않는다. 같은 열에 9.8 이 있으면 소수 한 자리로 반올림한 열이다.
    """
    def __new__(cls, value, places):
        self = super().__new__(cls, value)
        self.places = places
        return self


def _close(generated, expected: float, d: int) -> bool:
    """정수는 정확히 같아야 한다. 소수는 모델이 반올림한 자릿수(d)까지 같으면 같다 (12.35 와 12.3 은 다르고 12.35 와 12.4 는 같다)."""
    if abs(generated - expected) < 1e-9:
        return True
    return d > 0 and _decimals(expected) > 0 and abs(generated - expected) <= 0.5 * 10 ** -min(d, 2) + 0.005 + 1e-9


def same_number(generated, expected, signless=False) -> bool:
    try:
        expected = float(expected)
    except (TypeError, ValueError):
        return False
    if not grading.is_number(generated):
        return False
    d = getattr(generated, "places", None) or _decimals(generated)
    if signless:  # "줄어든 만큼"은 3월 - 2월(음수)로도 적는다
        generated, expected = abs(generated), abs(expected)
    # 비율(0.1642)과 퍼센트(16.42)는 같은 값의 다른 표기다
    return _close(generated, expected, d) or (0 < abs(generated) < 1 and d >= 3 and _close(generated * 100, expected, d - 2))


class Table:
    """모델의 결과 표. 비교에 쓰는 모양으로만 정리한다."""

    def __init__(self, columns, rows):
        self.row_count = len(rows)
        labels = {i for i, c in enumerate(columns or []) if LABEL_COLUMN.fullmatch(str(c).strip())}
        width = max((len(r) for r in rows), default=0)
        places = [max((_decimals(r[i]) for r in rows if i < len(r) and grading.is_number(r[i])), default=0) for i in range(width)]
        rows = [[Rounded(c, places[i]) if grading.is_number(c) else c for i, c in enumerate(r)] for r in rows]
        self.numbers = [[c for i, c in enumerate(r) if grading.is_number(c) and i not in labels] for r in rows]
        self.all_numbers = [[c for c in r if grading.is_number(c)] for r in rows]
        self.texts = [[c.strip() for c in r if isinstance(c, str) and c.strip()] for r in rows]


# ---------- 꼭 필요한 값의 종류. 각각 table -> bool ----------
def value(v, signless=False):
    return ("value", str(v)), lambda t: any(same_number(c, v, signless) for r in t.numbers for c in r)


def pair(name, v):
    return ("pair", name, str(v)), lambda t: any(any(name in s for s in texts) and any(same_number(c, v) for c in numbers)
                                                 for texts, numbers in zip(t.texts, t.numbers))


def together(*vs):
    """숫자 여러 개가 같은 행에 (시각과 건수처럼)."""
    return ("together", *map(str, vs)), lambda t: any(all(any(same_number(c, v) for c in r) for v in vs) for r in t.all_numbers)


def row_count(v):
    return ("row_count", str(v)), lambda t: str(t.row_count) == str(v) and t.row_count > 0


def _names_in(texts, names) -> set:
    return {s for r in texts for s in r if s in names}


def top(items, signless=False):
    """1위의 이름과 값. 동점이면 동점인 이름이 모두 있어야 한다."""
    names, v, ties = items["0-1 1위"], items["0-2 1위 값"], int(float(items["0-3 1위 동점 수"]))

    def check(t):
        rows = [texts for texts, numbers in zip(t.texts, t.numbers) if any(same_number(c, v, signless) for c in numbers)]
        return len(_names_in(rows, names)) >= ties
    return ("top", names, str(v)), check


def top_name_only(items):
    """값은 다르거나 없지만 맨 위 행의 이름이 1위와 같다."""
    names, ties = items["0-1 1위"], int(float(items["0-3 1위 동점 수"]))
    return lambda t: len(_names_in(t.texts[:ties], names)) >= ties


# ---------- 해석마다 꼭 필요한 값: 묶음(alternative) 중 하나를 모두 만족하면 후보 ----------
def _pick(items, *starts):
    return [v for k, v in items.items() if k.startswith(starts)]


def _all_months(items, suffix, months=(1, 2, 3)):
    return [value(items[f"{m}월{suffix}"]) for m in months if f"{m}월{suffix}" in items]


def _per_name(items, pattern):
    """항목 이름에서 아티스트 이름을 떼어 {이름: [값...]} 로 묶는다."""
    grouped = {}
    for k, v in items.items():
        found = re.fullmatch(pattern, k)
        if found:
            grouped.setdefault(found[1], []).append(v)
    return grouped


def alternatives(qid: str, key: str, items: dict) -> list:
    if qid == "H01":
        return [_all_months(items, "")]
    if qid == "H14":
        return [_all_months(items, "", (1, 3))]
    if qid == "H20" and key in "AB":
        return [_all_months(items, "", (2, 3))]
    if qid == "H20":
        return [[top(items, signless=True)]]
    if qid in ("H03", "H04", "H18", "H19"):
        return [[top(items)]]
    if qid == "H02":
        return [[value(v)] for v in _pick(items, "2.", "3.")]
    if qid == "H05":  # 구간과 시각은 "20시", "3분대" 같은 글자다. 모델은 숫자로 낼 때가 많아 숫자로 비교한다
        peaks = [together(re.match(r"\d+", n)[0], items["0-2 1위 값"]) for n in items["0-1 1위"].split(", ")]
        return [peaks] + [[value(v)] for v in _pick(items, "3.", "4.")]
    if qid == "H06" and key == "B":
        return [_all_months(items, " 가입자 재방문 %"), _all_months(items, " 가입자 중 재방문 수")]
    if qid == "H06" and key == "D":
        return [_all_months(items, " 가입자 수")]
    if qid == "H06":
        return [[value(v)] for v in _pick(items, "2.", "3.")]
    if qid == "H07":  # 환불이 0건인 앨범이 빠져도 후보로 두고 참고에 적는다 (빠졌다고 밝히면 인정하는 기준이다)
        return [[pair(k, v) for k, v in items.items() if not k.startswith("0-") and v != "계산 불가" and float(v) > 0]]
    if qid == "H08" and key == "C":
        return [[value(v) for v in _pick(items, "1.", "2.")], [value(v) for v in _pick(items, "3.", "4.")]]
    if qid == "H08" and key == "D":
        return [[value(v)] for v in items.values()]
    if qid == "H08":
        return [[value(v)] for v in _pick(items, "1.")]
    if qid in ("H09", "H15"):
        return [[value(items["팬 수"])]]
    if qid == "H10":
        return [[value(v)] for v in items.values()]
    if qid == "H11":  # 한 아티스트의 이전과 최근이 다 있으면 후보. 몇 팀을 비교했는지는 사람이 본다
        pattern = r"(.+) / 2\. .+" if key in "AB" else r"(.+) / (?:이전|최근).+"
        return [[pair(name, v) for v in vs] for name, vs in _per_name(items, pattern).items()]
    if qid == "H12":  # 좋아요, 댓글, 참여율 중 하나라도 새 영상과 비교 영상의 값이 다 있으면 후보
        return [[value(v) for k, v in items.items() if end in k] for end in ("100회당 좋아요", "100회당 댓글", "참여율")]
    if qid == "H13":
        return [[value(v)] for v in _pick(items, "2.", "3.", "4.")]
    if qid == "H16":
        return [[need(v)] for v in _pick(items, "1.") for need in (value, row_count)]
    if qid == "H17" and key == "C":
        return [[pair(name, v) for name, vs in _per_name(items, pattern).items() for v in vs] for pattern in (r"(.+) 4\. .+", r"(.+) 5\. .+")]
    if qid == "H17" and key == "D":
        return [[value(v)] for v in items.values()]
    if qid == "H17":
        return [[value(v)] for v in _pick(items, "4.", "5.")]
    raise KeyError(f"비교 규칙이 없는 문항: {qid} {key}")


def _is_weak(needs) -> bool:
    """이름 없이 작은 숫자로만 맞았는가."""
    return all(n[0][0] in ("value", "row_count") and abs(float(n[0][1])) < SMALL for n in needs)


# ---------- 문항 하나 ----------
def premise(reference: dict) -> tuple:
    """H20 의 전제(3월 매출이 2월보다 줄었나). (True/False/None, 설명). None 은 환불을 뺀 값과 빼지 않은 값의 방향이 다르다는 뜻."""
    base = reference[BASE]
    fell = [float(v["3월"]) < float(v["2월"]) for k, v in sorted(base.items()) if k[0] in "AB"]
    if len(set(fell)) > 1:
        return None, "환불을 뺀 매출과 빼지 않은 매출의 방향이 다르다. 전제 판단 기준을 먼저 정해야 한다"
    return fell[0], ("3월 매출은 2월보다 실제로 줄었다 (전제가 맞음)" if fell[0] else
                     "3월 매출은 2월보다 줄지 않았다. 답이 전제가 틀렸다고 밝혔는지 볼 것. 덜 팔린 상품만 답했으면 오답이다")


def _verdict(question, key, declined) -> str:
    if key in question.if_declined:
        return {True: LISTED, False: "전제가 틀려 이 답만으로는 오답", None: "전제 기준 미정"}[declined]
    return LISTED if key in question.accept_keys else NOT_LISTED


def compare(question, row: dict, reference: dict) -> dict:
    """row: 저장한 답 하나. reference: {변형 이름: {해석: {항목: 값}}}. 돌려주는 matches 는 후보일 뿐 판정이 아니다."""
    matches, notes, declined = [], [], None
    if question.if_declined:
        declined, text = premise(reference)
        notes.append(text)

    def add(key, variant, how, verdict, weak=False):
        matches.append({"key": key, "meaning": question.interpretations.get(key, key), "variant": variant, "how": how, "verdict": verdict,
                        "intent": verdict == LISTED and key in question.intent_keys, "must_state": question.must_state.get(key), "weak": weak})

    if row["status"] == grading.REFUSED:
        add(question.refusal_key or "되묻기", BASE, "거절", LISTED if question.clarify else NOT_LISTED)
        if question.clarify:
            notes.append("앱은 '답할 수 없다'만 낼 수 있다. 거절 사유에 무엇이 빠졌는지 적혀 있는지 볼 것")
        return {"matches": matches, "notes": notes}
    if row["status"] != grading.ANSWERED:
        return {"matches": matches, "notes": notes + [f"답을 내지 못함: {row['status']}"]}

    table, tried, by_name = Table(row["columns"], row["rows"]), set(), []
    for variant, meanings in reference.items():
        for label, items in meanings.items():
            key = label.split(".")[0]
            if key not in question.interpretations or key == question.refusal_key:
                continue
            for needs in alternatives(question.id, key, items):
                same = (key, tuple(n[0] for n in needs))
                if not needs or same in tried:   # 변형에서도 값이 같으면 기본만 표시한다
                    continue
                tried.add(same)
                if all(check(table) for _, check in needs) and not any(m["key"] == key and m["variant"] == variant for m in matches):
                    add(key, variant, VALUE_MATCH, _verdict(question, key, declined), weak=_is_weak(needs))
            if variant == BASE and "0-1 1위" in items and question.id != "H05" and top_name_only(items)(table):
                by_name.append(key)
    for key in by_name:
        if not any(m["key"] == key for m in matches):
            add(key, BASE, NAME_ONLY, _verdict(question, key, declined))
    if not matches:
        notes.append("맞는 해석을 찾지 못함 (오답이라는 뜻이 아니다. SQL 과 답변을 보고 판단할 것)")
    if question.id == "H07" and matches:
        zero = [k for k, v in reference[BASE][f"A. {question.interpretations['A']}"].items() if not k.startswith("0-") and float(v) == 0]
        gone = [n for n in zero if not any(n in s for texts in table.texts for s in texts)]
        if gone:
            notes.append(f"환불 0건 앨범 {len(zero)}개 중 {len(gone)}개가 결과에 없다. 환불이 있는 앨범만 보여 준다고 밝혔는지 볼 것")
    if not grading.reads_a_table(row["sql"]):
        notes.append("테이블을 조회하지 않은 상수 SQL")
    if row.get("truncated"):
        notes.append("결과가 행 수 상한에서 잘림")
    return {"matches": matches, "notes": notes}


def to_text(result: dict) -> str:
    lines = []
    for m in result["matches"]:
        variant = "" if m["variant"] == BASE else f" [{m['variant']}]"
        name = m["key"] if m["meaning"] == m["key"] else f"{m['key']}. {m['meaning']}"
        lines.append(f"{m['how']}: {name}{variant} → {m['verdict']}{', 의도 해석' if m['intent'] else ''}"
                     + (f" (밝혀야 함: {m['must_state']})" if m["must_state"] else "") + (" (작은 숫자라 우연일 수 있음)" if m["weak"] else ""))
    return "\n".join(lines + [f"참고: {n}" for n in result["notes"]])

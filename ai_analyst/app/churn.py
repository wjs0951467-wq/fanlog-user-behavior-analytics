"""이탈 위험 점수와 세그먼트 (Day 3). LLM 을 호출하지 않는다.

예측 문제: 기준일 t 에 active 인 팬이, t+1 ~ t+14일 동안 핵심 활동을 한 번도 하지 않는가 (churn_14d = 1).
          = "지금 활동 중인 팬이 14일 뒤 이탈 위험(at_risk) 상태로 넘어가는가"

이 파일의 원칙
- 특징(feature)은 기준일 t "이하"의 정보만 쓴다. 라벨(label)은 t "이후" 정보만 쓴다. (정보 누수 방지)
- 팔로우/구독/탈퇴처럼 "지금 상태"를 담은 컬럼은 기준일 시점으로 다시 계산한다. 누구를 대상에 넣을지(모집단)도 마찬가지다.
- 계산은 DataFrame 을 받는 순수 함수로 만든다. DB 없이 작은 가짜 표로 테스트할 수 있게 하기 위해서다.
"""
import numpy as np
import pandas as pd
from sklearn.linear_model import LogisticRegression
from sklearn.metrics import average_precision_score, roc_auc_score
from sklearn.pipeline import make_pipeline
from sklearn.preprocessing import StandardScaler

from .db import run_query
from .sql_guard import validate_sql

LABEL_DAYS = 14        # 라벨: 기준일 다음 날부터 14일
LOOKBACK_DAYS = 14     # 특징: 기준일 포함 최근 14일 고정 창 (기준일마다 같은 길이를 봐야 비교가 공정하다)
MIN_TENURE_DAYS = 14   # 가입 14일 미만은 제외 (최근 14일 특징이 불완전하고, 온보딩 이탈은 다른 문제다)
GAP_DAYS = 14          # 학습 마지막 기준일과 평가 첫 기준일 사이 간격 (= 라벨이 미래를 보는 길이)

FIRST_REF_DATE = "2026-01-15"  # 분석 시작(01-01) + 14일: 최근 14일 창이 처음으로 꽉 차는 다음 날
REF_STEP_DAYS = 7              # 매일을 기준일로 쓰면 같은 사용자의 거의 같은 행이 반복돼 표본 수가 부풀려진다
N_REF_DATES = 9                # 01-15 ~ 03-12. 마지막 기준일 + 14일 = 03-26 으로 분석 종료(03-31) 안에 든다
N_TRAIN_DATES = 5              # 학습 01-15 ~ 02-12 / 02-19 는 간격으로 버림 / 평가 02-26 ~ 03-12

# 가드레일의 기본 LIMIT 1000 으로는 mart_user_daily(약 13만 행)를 못 가져온다.
# 여기 SQL 은 모델이 만든 것이 아니라 코드에 고정된 것이므로, sql_guard.py 를 고치지 않고
# validate_sql 의 max_rows 인자만 크게 준다. SELECT 전용/허용 테이블 검사는 그대로 받는다.
LOAD_MAX_ROWS = 200_000

# 필요한 컬럼만 고른다 (5초 타임아웃 안에 끝나도록).
LOAD_SQL = {
    "daily": """
        SELECT user_id, activity_date_kst, had_core_activity, had_purchase,
               days_since_last_core_activity, activity_status
        FROM mart_user_daily""",
    # 탈퇴 시각은 KST 로 바꾸지 않고 그대로 가져온다. 자정 경계를 DB 없이 테스트하려고 변환을 deleted_by 에서 한다
    "users": "SELECT user_id, signup_date_kst, is_deleted, deleted_at_utc FROM dim_user",
    # 팔로우/구독 시각은 UTC 라서 KST 날짜로 바꿔 온다 (시맨틱 레이어 규칙: 날짜 분석은 KST)
    "follows": """
        SELECT user_id, artist_id,
               (followed_at_utc AT TIME ZONE 'Asia/Seoul')::date AS start_date_kst,
               (unfollowed_at_utc AT TIME ZONE 'Asia/Seoul')::date AS end_date_kst
        FROM bridge_user_artist_follow""",
    "subs": """
        SELECT user_id, artist_id,
               (started_at_utc AT TIME ZONE 'Asia/Seoul')::date AS start_date_kst,
               (ended_at_utc AT TIME ZONE 'Asia/Seoul')::date AS end_date_kst
        FROM fact_message_subscription""",
    "artist_daily": "SELECT artist_id, activity_date_kst, days_since_last_communication FROM mart_artist_daily",
}
DATE_COLUMNS = ("activity_date_kst", "signup_date_kst", "start_date_kst", "end_date_kst")

# 특징 묶음.
# 활동 기반: mart_user_daily 에서 나오며 분석 기간 내내 같은 방식으로 관측된다.
ACTIVITY_FEATURES = ["days_since_last_core_activity", "active_days_7", "active_days_14", "activity_change",
                     "purchased_14d"]
# 관계 기반: 팔로우 이력이 2026-01-01 부터만 있어서 이른 기준일일수록 "팔로우 없음"이 많다(학습 52% vs 평가 19%).
# 실제 관계보다 "기준일이 얼마나 이른가"를 나타내는 날짜 대리변수가 될 수 있어 주 모델에서 뺀다.
RELATION_FEATURES = ["n_following", "no_follow", "is_subscribed"]
# 소통 공백: 아티스트가 3팀뿐이라 이것도 날짜에 따라 움직인다. README 가설 H-02 와 연결되는 비교용.
GAP_FEATURES = ["min_comm_gap", "no_follow"]

# M0 은 모델이 아니라 규칙 기준선(마지막 핵심 활동 후 일수가 긴 순서)이다.
# 대표 성능은 M1. M2/M3 는 "특징을 추가했을 때 달라지는가"를 보는 비교다.
MODEL_FEATURES = {
    "M1": ACTIVITY_FEATURES,
    "M2": ACTIVITY_FEATURES + RELATION_FEATURES,
    "M3": ACTIVITY_FEATURES + GAP_FEATURES,
}
ALL_FEATURES = ACTIVITY_FEATURES + RELATION_FEATURES + ["min_comm_gap"]

LOGISTIC_C = 1.0   # 정규화 강도. scikit-learn 기본값으로 고정하고 평가 구간 결과를 보고 조정하지 않는다
TOP_N = 100        # precision@N 의 N (기준일별 상위 100명)
N_BOOTSTRAP = 1000
BOOTSTRAP_SEED = 0

# 위험 군: 점수 "순위"로 나눈다. 10% / 20% 라는 경계는 데이터 근거가 없는 운영 가정이다.
# 이름을 "고/중/저위험"으로 붙이지 않는 이유: 주 모델의 최대 예측 확률이 17% 정도이고 상위 100명의
# 실제 비율도 전체의 약 2배 수준이라, "고위험"이라는 말이 실제보다 강한 인상을 주기 때문이다.
TIERS = ["상위 10%군", "11~30%군", "나머지"]
TIER_CUTS = (0.10, 0.30)
GAP_LONG_DAYS = 4   # 체감 소통 공백이 4일 이상이면 "공백 김" (README 발견 1 의 기준)
MIN_CELL = 20       # 세그먼트 칸 인원이 이보다 적으면 해석을 보류한다
PURCHASE_LABELS = {1: "기간 내 구매 경험 있음", 0: "기간 내 구매 경험 없음"}  # 2026-01-01 이후 구매만 데이터에 있다
# 팔로우가 없는 팬은 공백 값 자체가 없다. "공백이 짧은 팬"과 섞으면 뜻이 다른 집단이 한 칸에 들어가므로 따로 둔다.
GAP_GROUPS = ["공백 4일 이상", "공백 4일 미만", "팔로우 없음"]
NOT_SEPARABLE = "구분 안 됨 (구간 겹침)"
SEPARABLE = "구분됨 (구간 안 겹침)"
HOLD_NOTE = "해석 보류 (20명 미만)"
CAVEAT = ("이 결과는 가상 데이터에서 가정한 생성 규칙의 탐지 결과이며 인과가 아니다. "
          "군은 '이탈할 팬'이 아니라 '이탈 위험 순위가 높은 팬'을 뜻한다.")


# ---------- 데이터 로딩 ----------
def prepare(data: dict) -> dict:
    """날짜 컬럼을 pandas 날짜형으로 통일한다. (DB 는 date 객체, 테스트는 문자열로 주기 때문)"""
    out = {}
    for name, df in data.items():
        df = df.copy()
        for col in DATE_COLUMNS:
            if col in df.columns:
                df[col] = pd.to_datetime(df[col])
        if "deleted_at_utc" in df.columns:  # 날짜가 아니라 시각이라 시간대를 잃지 않게 UTC 로 통일한다
            df["deleted_at_utc"] = pd.to_datetime(df["deleted_at_utc"], utc=True)
        out[name] = df
    return out


def load_data() -> dict:
    """읽기 전용 계정으로 필요한 표 5개를 읽어 {이름: DataFrame} 으로 돌려준다."""
    data = {}
    for name, sql in LOAD_SQL.items():
        # run_query 도 기본 1000행에서 자르므로, 가드레일과 같은 상한을 함께 넘긴다
        columns, rows = run_query(validate_sql(sql, max_rows=LOAD_MAX_ROWS), max_rows=LOAD_MAX_ROWS)
        # LIMIT 에 걸렸거나 run_query 가 잘랐으면, 조용히 잘린 데이터로 모델을 만들지 않는다
        if len(rows) >= LOAD_MAX_ROWS or getattr(rows, "truncated", False):
            raise RuntimeError(f"{name}: 행 수가 상한({LOAD_MAX_ROWS:,})에 닿았습니다. 데이터가 잘렸을 수 있습니다.")
        data[name] = pd.DataFrame(rows, columns=columns)
    return prepare(data)


# ---------- 기준일과 분할 ----------
def reference_dates(first: str = FIRST_REF_DATE, n: int = N_REF_DATES, step_days: int = REF_STEP_DAYS) -> list:
    return list(pd.date_range(first, periods=n, freq=f"{step_days}D"))


def split_dates(ref_dates: list, n_train: int = N_TRAIN_DATES, gap_days: int = GAP_DAYS) -> tuple:
    """기준일을 (학습, 버림, 평가)로 나눈다. 시간순 분할이며 무작위로 섞지 않는다.

    학습 마지막 기준일의 라벨은 그 뒤 14일을 본다. 평가가 그 14일 안에서 시작하면
    학습 라벨이 평가 구간의 활동을 미리 본 셈이 되므로, 간격 안의 기준일은 버린다.
    """
    ref_dates = sorted(ref_dates)
    train = ref_dates[:n_train]
    first_test = train[-1] + pd.Timedelta(days=gap_days)
    dropped = [d for d in ref_dates[n_train:] if d < first_test]
    test = [d for d in ref_dates[n_train:] if d >= first_test]
    return train, dropped, test


# ---------- 라벨 ----------
def _wide(daily: pd.DataFrame, column: str) -> pd.DataFrame:
    """(사용자 x 날짜) 표로 펼친다. 값은 True/False. 가입 전이라 행이 없는 칸은 False."""
    wide = daily.pivot(index="user_id", columns="activity_date_kst", values=column)
    return wide.eq(True).sort_index(axis=1)


def make_labels(daily: pd.DataFrame, t) -> pd.Series:
    """churn_14d: t+1 ~ t+14일 동안 핵심 활동이 한 번도 없으면 1.

    데이터가 t+14일까지 없으면 정답을 알 수 없으므로 에러를 낸다 (조용히 0/1 을 만들지 않는다).
    """
    t = pd.Timestamp(t)
    last = t + pd.Timedelta(days=LABEL_DAYS)
    if last > daily["activity_date_kst"].max():
        raise ValueError(f"{t.date()} 는 이후 {LABEL_DAYS}일 데이터가 없어 라벨을 만들 수 없습니다.")
    future = _wide(daily, "had_core_activity").loc[:, t + pd.Timedelta(days=1): last]
    return (~future.any(axis=1)).astype(int).rename("label")


# ---------- 모집단 ----------
def deleted_by(users: pd.DataFrame, t) -> pd.Series:
    """기준일 t 까지 탈퇴했는가: 탈퇴일(KST)이 t 이하이면 True. 당일 탈퇴도 True.

    is_deleted 만 보면 안 되는 이유: 그 값은 t 이후의 탈퇴까지 반영한 최종 상태라서,
    "나중에 탈퇴할 사람"을 미리 알고 빼는 셈이 된다(미래 정보).
    """
    if (users["is_deleted"].astype(bool) & users["deleted_at_utc"].isna()).any():
        raise ValueError("is_deleted 인데 탈퇴 시각이 없는 사용자가 있어 기준일 시점의 탈퇴 여부를 알 수 없습니다.")
    next_midnight_kst = pd.Timestamp(t).tz_localize("Asia/Seoul") + pd.Timedelta(days=1)
    return users["deleted_at_utc"] < next_midnight_kst  # 탈퇴하지 않은 사용자(빈 값)는 False


def select_population(data: dict, t) -> pd.Index:
    """기준일 t 의 예측 대상 user_id.

    1) t 에 active 인 사용자만: 이미 at_risk/dormant 인 사용자는 "계속 비활동인가"라는 다른 질문이 된다.
    2) t 까지 탈퇴한 사용자 제외 (deleted_by). t 이후에 탈퇴한 사용자는 t 에는 알 수 없으므로 포함한다.
       (활동 상태 집계의 is_deleted 기준과 다르다. DESIGN.md Day 3 참고)
    3) 가입 14일 미만 제외: 최근 14일 특징이 불완전하다.
    """
    t = pd.Timestamp(t)
    daily, users = data["daily"], data["users"]
    active = daily.loc[(daily["activity_date_kst"] == t) & (daily["activity_status"] == "active"), "user_id"]
    oldest_signup = t - pd.Timedelta(days=MIN_TENURE_DAYS - 1)  # 가입일 포함 14일째가 t
    ok = users.loc[~deleted_by(users, t) & (users["signup_date_kst"] <= oldest_signup), "user_id"]
    return pd.Index(sorted(set(active) & set(ok)), name="user_id")


# ---------- 특징 ----------
def _active_on(spans: pd.DataFrame, t) -> pd.DataFrame:
    """기간 표(팔로우/구독)에서 기준일 t 에 유효한 행만 고른다.

    "end_date_kst IS NULL"(지금도 유지 중)로 고르면 오늘 기준 상태라서 미래 정보가 섞인다.
    t 시점 기준으로 "t 이전에 시작했고, 아직 안 끝났거나 t 이후에 끝난" 행을 고른다.
    끝난 당일은 유지 중으로 본다 (mart_artist_daily 의 active_follow_days 와 같은 규칙).
    """
    started = spans["start_date_kst"] <= t
    not_ended = spans["end_date_kst"].isna() | (spans["end_date_kst"] >= t)
    return spans[started & not_ended]


def make_features(data: dict, t) -> pd.DataFrame:
    """기준일 t 의 사용자별 특징 표 (index = user_id). t 이후 데이터는 한 줄도 쓰지 않는다."""
    t = pd.Timestamp(t)
    daily = data["daily"]
    window_start = t - pd.Timedelta(days=LOOKBACK_DAYS - 1)
    if window_start < daily["activity_date_kst"].min():
        raise ValueError(f"{t.date()} 는 최근 {LOOKBACK_DAYS}일 데이터가 다 없어 특징을 만들 수 없습니다.")
    week_start = t - pd.Timedelta(days=6)

    core = _wide(daily, "had_core_activity")
    purchase = _wide(daily, "had_purchase")
    today = daily[daily["activity_date_kst"] == t].set_index("user_id")

    f = pd.DataFrame(index=core.index)
    f["days_since_last_core_activity"] = today["days_since_last_core_activity"]
    f["active_days_7"] = core.loc[:, week_start:t].sum(axis=1)
    f["active_days_14"] = core.loc[:, window_start:t].sum(axis=1)
    # 직전 주 대비 변화 = 최근 7일 활동일수 - 그 앞 7일 활동일수 (음수면 활동이 줄어드는 중)
    f["activity_change"] = f["active_days_7"] - (f["active_days_14"] - f["active_days_7"])
    f["purchased_14d"] = purchase.loc[:, window_start:t].any(axis=1).astype(int)
    # 세그먼트용(모델에는 넣지 않음): 누적 값이라 기준일이 늦을수록 커져서 학습/평가 구간의 분포가 달라진다
    f["purchased_in_period"] = purchase.loc[:, :t].any(axis=1).astype(int)

    follows = _active_on(data["follows"], t)
    f["n_following"] = follows.groupby("user_id")["artist_id"].nunique()
    f["n_following"] = f["n_following"].fillna(0).astype(int)
    f["is_subscribed"] = f.index.isin(_active_on(data["subs"], t)["user_id"]).astype(int)

    # 체감 소통 공백: 팔로우 중인 아티스트들의 소통 공백 중 최솟값 (README 발견 1 과 같은 정의).
    # "한 팀이라도 최근에 소통했으면 팬은 공백을 덜 느낀다"는 가정이다.
    artist = data["artist_daily"]
    gaps = artist.loc[artist["activity_date_kst"] == t, ["artist_id", "days_since_last_communication"]]
    f["min_comm_gap"] = follows.merge(gaps, on="artist_id").groupby("user_id")["days_since_last_communication"].min()
    # 팔로우가 없으면 공백 값이 없다. 0 으로 채우되 "팔로우 없음" 표시를 따로 둬서 모델이 구분할 수 있게 한다.
    f["no_follow"] = f["min_comm_gap"].isna().astype(int)
    f["min_comm_gap"] = f["min_comm_gap"].fillna(0)
    return f


def build_snapshot(data: dict, t, with_label: bool = True) -> pd.DataFrame:
    """기준일 t 의 모집단 x (특징 + 라벨) 표. with_label=False 는 정답을 모르는 "현재" 점수용."""
    t = pd.Timestamp(t)
    snap = make_features(data, t).loc[select_population(data, t)].copy()
    snap.insert(0, "ref_date", t)
    if with_label:
        snap["label"] = make_labels(data["daily"], t).loc[snap.index]
    return snap.reset_index()


def build_dataset(data: dict, dates: list) -> pd.DataFrame:
    """여러 기준일의 스냅샷을 위아래로 붙인다. 같은 사용자가 기준일마다 한 행씩 나온다."""
    return pd.concat([build_snapshot(data, t) for t in dates], ignore_index=True)


# ---------- 점수: 기준선과 로지스틱 회귀 ----------
def baseline_score(df: pd.DataFrame) -> np.ndarray:
    """M0 규칙 기준선: 마지막 핵심 활동 후 일수가 길수록 위험하다고 본다. 학습이 필요 없다."""
    return df["days_since_last_core_activity"].to_numpy(dtype=float)


def fit_model(train: pd.DataFrame, features: list, C: float = LOGISTIC_C):
    """표준화 + 로지스틱 회귀.

    표준화를 파이프라인 안에 넣는 이유: fit 은 학습 데이터로만 하므로, 평균/표준편차도 학습 구간 값만 쓴다.
    평가 구간까지 합쳐 표준화하면 평가 구간의 정보가 모델에 새어 들어간다.
    class_weight 는 쓰지 않는다. 순위 지표에는 영향이 거의 없고 예측 확률만 왜곡되기 때문이다.
    """
    model = make_pipeline(StandardScaler(), LogisticRegression(C=C, max_iter=1000))
    return model.fit(train[features], train["label"])


def model_score(model, df: pd.DataFrame, features: list) -> np.ndarray:
    """14일 안에 핵심 활동이 없을 확률 추정치 (0~1)."""
    return model.predict_proba(df[features])[:, 1]


def coefficients(model, features: list) -> pd.Series:
    """표준화한 특징의 계수. 단위가 "표준편차 1만큼"으로 같아져 크기를 서로 비교할 수 있다.

    해석 주의: 상관관계일 뿐 원인이 아니다. 또 비슷한 정보를 담은 특징끼리는 계수를 서로 나눠 가지므로
    (예: activity_change = 2 x active_days_7 - active_days_14) 개별 계수의 크기와 부호가 불안정하다.
    """
    return pd.Series(model[-1].coef_[0], index=features, name="coef_standardized")


# ---------- 지표 ----------
def precision_at_n(labels, scores, n: int = TOP_N) -> float:
    """점수 상위 n명 중 실제 양성(라벨=1)의 비율.

    동점 처리: 기준선은 "일수"라서 같은 점수가 많다. 경계에 걸린 동점자 중 누구를 뽑느냐에 따라
    값이 흔들리지 않도록, 동점자 중에서 무작위로 뽑았을 때의 기대값으로 계산한다.
    """
    labels, scores = np.asarray(labels, dtype=float), np.asarray(scores, dtype=float)
    n = min(n, len(scores))
    cutoff = np.sort(scores)[::-1][n - 1]  # n번째로 높은 점수
    above, tied = scores > cutoff, scores == cutoff
    slots_left = n - above.sum()            # 동점자에게 돌아가는 자리 수
    return float((labels[above].sum() + slots_left * labels[tied].mean()) / n)


def evaluate(df: pd.DataFrame, scores, n: int = TOP_N) -> dict:
    """기준일별 지표와 그 평균을 계산한다.

    왜 기준일별인가: 기준일마다 양성 비율이 다르다. 전체를 합쳐서 AUC 를 재면
    "누가 위험한가"가 아니라 "어느 날짜가 위험한가"만 맞혀도 점수가 올라간다.
    운영에서는 같은 날의 팬들 사이에서 순위를 매기므로, 기준일 안에서의 순위 성능이 주 지표다.
    """
    scored = df[["ref_date", "label"]].assign(score=np.asarray(scores, dtype=float))
    rows = []
    for t, g in scored.groupby("ref_date"):
        base_rate = g["label"].mean()
        precision = precision_at_n(g["label"], g["score"], n)
        rows.append({"ref_date": t, "n": len(g), "base_rate": base_rate,
                     "auc": roc_auc_score(g["label"], g["score"]),
                     "pr_auc": average_precision_score(g["label"], g["score"]),
                     "precision_at_n": precision,
                     "lift": precision / base_rate,           # 무작위로 뽑았을 때 대비 몇 배인가
                     "top_share": min(n, len(g)) / len(g)})   # 상위 n명이 그날 인원의 몇 %인가
    by_date = pd.DataFrame(rows)
    return {"by_date": by_date,
            "auc_mean": by_date["auc"].mean(),            # 주 지표
            "pr_auc_mean": by_date["pr_auc"].mean(),
            "lift_mean": by_date["lift"].mean(),
            "auc_pooled": roc_auc_score(scored["label"], scored["score"]),  # 참고용 (날짜 효과 포함)
            "pr_auc_pooled": average_precision_score(scored["label"], scored["score"])}


def bootstrap_ci(df: pd.DataFrame, scores: dict, pairs: list, n_boot: int = N_BOOTSTRAP,
                 seed: int = BOOTSTRAP_SEED, n: int = TOP_N) -> pd.DataFrame:
    """사용자 단위 부트스트랩으로 95% 신뢰구간을 구한다.

    왜 행이 아니라 사용자 단위인가: 같은 사용자가 여러 기준일에 나오고 그 행들은 서로 비슷하다.
    행을 독립인 것처럼 뽑으면 표본이 실제보다 많은 것처럼 보여 구간이 너무 좁게 나온다.
    그래서 "사용자"를 복원 추출하고, 뽑힌 사용자의 모든 행을 함께 가져온다.
    pairs 는 [("M1", "M0"), ...]: 같은 재표본에서 두 모델의 차이(앞 - 뒤)를 구해 "개선"의 구간을 낸다.
    """
    rng = np.random.default_rng(seed)
    rows_of_user = df.groupby("user_id").indices  # user_id -> 그 사용자의 행 위치들
    users = np.array(list(rows_of_user))
    samples = []
    for _ in range(n_boot):
        picked = rng.choice(users, size=len(users), replace=True)
        idx = np.concatenate([rows_of_user[u] for u in picked])
        part = df.iloc[idx]
        one = {}
        for name, s in scores.items():
            result = evaluate(part, np.asarray(s)[idx], n)
            one[f"{name} auc_mean"], one[f"{name} lift_mean"] = result["auc_mean"], result["lift_mean"]
        for a, b in pairs:
            one[f"{a}-{b} auc_mean"] = one[f"{a} auc_mean"] - one[f"{b} auc_mean"]
            one[f"{a}-{b} lift_mean"] = one[f"{a} lift_mean"] - one[f"{b} lift_mean"]
        samples.append(one)
    q = pd.DataFrame(samples).quantile([0.025, 0.975])
    return pd.DataFrame({"ci_low": q.loc[0.025], "ci_high": q.loc[0.975]})


def run_evaluation(data: dict, n_boot: int = N_BOOTSTRAP) -> dict:
    """학습 구간으로 M1~M3 를 학습하고 평가 구간에서 M0~M3 를 비교한다 (노트북과 보고용)."""
    train_dates, dropped_dates, test_dates = split_dates(reference_dates())
    train, test = build_dataset(data, train_dates), build_dataset(data, test_dates)

    models = {name: fit_model(train, feats) for name, feats in MODEL_FEATURES.items()}
    scores = {"M0": baseline_score(test)}
    scores.update({name: model_score(models[name], test, feats) for name, feats in MODEL_FEATURES.items()})

    return {
        "train": train, "test": test, "models": models, "scores": scores,
        "dates": {"train": train_dates, "dropped": dropped_dates, "test": test_dates},
        "metrics": {name: evaluate(test, s) for name, s in scores.items()},
        "ci": bootstrap_ci(test, scores, pairs=[("M1", "M0"), ("M2", "M1"), ("M3", "M1")], n_boot=n_boot),
        "coefficients": {name: coefficients(models[name], feats) for name, feats in MODEL_FEATURES.items()},
    }


# ---------- 위험 군 ----------
def assign_tiers(scores) -> np.ndarray:
    """점수가 높은 순서로 줄 세워 상위 10% / 다음 20% / 나머지로 나눈다.

    같은 날의 팬들 사이에서만 순위를 매겨야 하므로, 기준일 하나의 점수만 넣는다.
    동점은 입력 순서대로 끊는다(임의지만 항상 같은 결과). 특징이 정수라 동점이 있을 수 있다.
    """
    scores = pd.Series(np.asarray(scores, dtype=float))
    rank = scores.rank(method="first", ascending=False)  # 1 = 가장 위험 순위가 높음
    n = len(scores)
    tiers = np.full(n, TIERS[2], dtype=object)
    tiers[(rank <= round(n * TIER_CUTS[1])).to_numpy()] = TIERS[1]
    tiers[(rank <= round(n * TIER_CUTS[0])).to_numpy()] = TIERS[0]
    return tiers


def tier_table(df: pd.DataFrame, tiers, n_boot: int = N_BOOTSTRAP, seed: int = BOOTSTRAP_SEED) -> pd.DataFrame:
    """군별 실제 라벨 비율과 전체 대비 배수 (+ 사용자 단위 부트스트랩 95% 구간).

    "상위 10%군"이라는 이름이 실제로 어느 정도의 차이를 뜻하는지 숫자로 보여주기 위한 표다.
    인원은 (사용자 x 기준일) 행 수다. 같은 사용자가 기준일마다 한 번씩 들어간다.
    """
    d = pd.DataFrame({"user_id": df["user_id"].to_numpy(), "label": df["label"].to_numpy(),
                      "tier": pd.Categorical(tiers, categories=TIERS)})
    # 사용자별로 "군마다 몇 행, 그중 양성 몇 건"을 미리 세어 두면 재표본은 더하기만 하면 된다
    n_by_user = d.groupby(["user_id", "tier"], observed=False).size().unstack().to_numpy()
    pos_by_user = d.groupby(["user_id", "tier"], observed=False)["label"].sum().unstack().to_numpy()

    def rates(n, pos):
        rate = pos / n
        return rate, rate / (pos.sum() / n.sum())  # 배수 = 군의 비율 / 전체 비율

    n, pos = n_by_user.sum(axis=0), pos_by_user.sum(axis=0)
    rate, lift = rates(n, pos)

    rng = np.random.default_rng(seed)
    boot_rate, boot_lift = [], []
    for _ in range(n_boot):
        picked = rng.integers(0, len(n_by_user), len(n_by_user))  # 사용자를 복원 추출
        r, l = rates(n_by_user[picked].sum(axis=0), pos_by_user[picked].sum(axis=0))
        boot_rate.append(r)
        boot_lift.append(l)
    rate_lo, rate_hi = np.quantile(boot_rate, [0.025, 0.975], axis=0)
    lift_lo, lift_hi = np.quantile(boot_lift, [0.025, 0.975], axis=0)

    return pd.DataFrame({"tier": TIERS, "n": n, "positives": pos, "label_rate": rate,
                         "rate_ci_low": rate_lo, "rate_ci_high": rate_hi,
                         "lift": lift, "lift_ci_low": lift_lo, "lift_ci_high": lift_hi})


def _scored_test(data: dict) -> pd.DataFrame:
    """평가 구간 데이터에 분할 모델 M1 의 점수와 기준선 M0 의 점수를 붙인다."""
    train_dates, _, test_dates = split_dates(reference_dates())
    train, test = build_dataset(data, train_dates), build_dataset(data, test_dates)
    features = MODEL_FEATURES["M1"]
    return test.assign(M1=model_score(fit_model(train, features), test, features), M0=baseline_score(test))


def _tiers_by_date(test: pd.DataFrame, score_column: str) -> pd.Series:
    """기준일마다 따로 군을 나눈다 (운영에서는 같은 날의 팬들 사이에서 순위를 매기므로)."""
    return test.groupby("ref_date")[score_column].transform(assign_tiers)


def tier_evidence(data: dict, n_boot: int = N_BOOTSTRAP) -> pd.DataFrame:
    """평가 구간에서 군별 실제 라벨 비율을 잰다 (B단계와 같은 분할 모델 M1).

    학습 구간으로만 학습한 모델로 평가 구간에 점수를 매기고, 기준일마다 따로 군을 나눈 뒤 합친다.
    """
    test = _scored_test(data)
    return tier_table(test, _tiers_by_date(test, "M1"), n_boot=n_boot)


def tier_comparison(data: dict, n_boot: int = N_BOOTSTRAP) -> pd.DataFrame:
    """[탐색적 추가] M1 로 나눈 군과 기준선 M0(일수가 긴 순서)로 나눈 군을 나란히 놓는다.

    모델 평가 설계(M0~M3, 분할, 지표)를 바꾸는 것이 아니라, "굳이 모델로 군을 나눌 필요가 있는가"를
    보기 위한 참고 표다. 같은 군끼리 실제 비율의 95% 구간이 겹치면 "구분 안 됨"으로 적는다.
    M0 은 점수가 정수(일수)라 동점이 많아서, 군 경계가 입력 순서에 더 크게 좌우된다.
    """
    test = _scored_test(data)
    m1 = tier_table(test, _tiers_by_date(test, "M1"), n_boot=n_boot)
    m0 = tier_table(test, _tiers_by_date(test, "M0"), n_boot=n_boot)
    overlap = (m1["rate_ci_low"] <= m0["rate_ci_high"]) & (m0["rate_ci_low"] <= m1["rate_ci_high"])
    m1.insert(0, "ranking", "M1 주 모델")
    m0.insert(0, "ranking", "M0 기준선 (탐색적 추가)")
    m1["m1_vs_m0"] = np.where(overlap, NOT_SEPARABLE, SEPARABLE)
    m0["m1_vs_m0"] = ""
    return pd.concat([m1, m0], ignore_index=True)


# ---------- 현재 점수와 세그먼트 ----------
def score_current(data: dict) -> pd.DataFrame:
    """데이터의 마지막 날짜(03-31) 기준으로 모집단에 점수와 군을 매긴다. 사용자 단위 표(내부용)다.

    모델: 라벨을 알 수 있는 모든 기준일(9개, 간격으로 버렸던 02-19 포함)로 M1 을 다시 학습한다.
          가장 최근 데이터까지 써야 "지금"에 가깝기 때문이다.
    주의: 이 모델은 따로 평가할 수 없다. 03-31 의 정답(이후 14일)이 데이터에 없기 때문이다.
          보고하는 성능은 학습/평가를 나눈 분할 모델(run_evaluation 의 M1) 값이다.
    """
    t = data["daily"]["activity_date_kst"].max()
    features = MODEL_FEATURES["M1"]
    model = fit_model(build_dataset(data, reference_dates()), features)
    scored = build_snapshot(data, t, with_label=False)
    scored["score"] = model_score(model, scored, features)
    scored["tier"] = assign_tiers(scored["score"])
    scored["gap_group"] = np.select(
        [scored["no_follow"] == 1, scored["min_comm_gap"] >= GAP_LONG_DAYS],
        [GAP_GROUPS[2], GAP_GROUPS[0]], default=GAP_GROUPS[1])
    return scored


def gap_by_artist_combo(data: dict, scored: pd.DataFrame) -> pd.DataFrame:
    """체감 소통 공백 값별로, 그 팬들이 팔로우하는 아티스트 조합을 센다 (집계만, user_id 없음).

    왜 필요한가: 아티스트가 3팀뿐이라 "체감 소통 공백"이 사실상 "누구를 팔로우하는가"와 같은 정보일 수 있다.
    그렇다면 세그먼트의 소통 공백 축은 이탈 위험 요인이 아니라 아티스트 구성 분류로 읽어야 한다.
    """
    t = scored["ref_date"].iloc[0]
    follows = _active_on(data["follows"], t)
    combo = follows.groupby("user_id")["artist_id"].agg(lambda s: " + ".join(sorted(set(s)))).rename("artists")
    d = scored[["user_id", "gap_group", "min_comm_gap"]].merge(combo, on="user_id", how="left")
    d["artists"] = d["artists"].fillna("(팔로우 없음)")
    return (d.groupby(["gap_group", "min_comm_gap", "artists"]).size().rename("n").reset_index()
            .sort_values(["min_comm_gap", "n"], ascending=[True, False], ignore_index=True))


def population_check(data: dict) -> dict:
    """마지막 날짜 기준 인원 검산: (active 이면서 그날까지 탈퇴하지 않음) = 모집단 + 가입 14일 미만 제외 인원."""
    t = data["daily"]["activity_date_kst"].max()
    daily, users = data["daily"], data["users"]
    active = set(daily.loc[(daily["activity_date_kst"] == t) & (daily["activity_status"] == "active"), "user_id"])
    not_deleted = set(users.loc[~deleted_by(users, t), "user_id"])
    population = set(select_population(data, t))
    return {"ref_date": t, "active_not_deleted": len(active & not_deleted), "population": len(population),
            "excluded_short_tenure": len((active & not_deleted) - population)}


def segment_table(scored: pd.DataFrame, min_cell: int = MIN_CELL) -> dict:
    """군 x 기간 내 구매 경험 x 소통 공백으로 인원을 센다. 결과에 user_id 를 넣지 않는다(집계만).

    "공백 4일 이상"인 사람이 없거나 min_cell 명 미만이면 그 축은 나눌 의미가 없으므로
    세그먼트에서 빼고 "해당 없음"으로 보고한다. 인원이 적은 칸은 해석 보류로 표시한다.
    """
    total = len(scored)
    n_gap_long = int((scored["gap_group"] == GAP_GROUPS[0]).sum())
    use_gap = n_gap_long >= min_cell

    d = pd.DataFrame({"tier": pd.Categorical(scored["tier"], categories=TIERS),
                      "purchase": pd.Categorical(scored["purchased_in_period"].map(PURCHASE_LABELS),
                                                 categories=list(PURCHASE_LABELS.values()))})
    keys = ["tier", "purchase"]
    if use_gap:
        d["comm_gap"] = pd.Categorical(scored["gap_group"], categories=GAP_GROUPS)
        keys.append("comm_gap")

    # observed=False: 인원이 0명인 칸도 표에 남긴다 (빠진 칸이 없어야 합계를 검산할 수 있다)
    table = d.groupby(keys, observed=False).size().rename("n").reset_index()
    table["share"] = table["n"] / total
    table["note"] = np.where(table["n"] < min_cell, HOLD_NOTE, "")
    assert table["n"].sum() == total  # 세그먼트 칸의 합은 항상 대상 인원과 같아야 한다
    return {"table": table, "total": total, "n_gap_long": n_gap_long,
            "gap_axis": "사용" if use_gap else "해당 없음"}


def churn_report(data: dict, n_boot: int = N_BOOTSTRAP) -> dict:
    """세그먼트 결과와, 군의 의미를 보여주는 근거 표를 항상 함께 돌려준다 (Day 4 도구가 쓸 진입점).

    세그먼트만 보여주면 "상위 10%군"이 얼마나 위험한지 알 수 없어 과장해서 읽기 쉽다.
    """
    segments = segment_table(score_current(data))
    return {"ref_date": data["daily"]["activity_date_kst"].max(),
            "population": population_check(data),
            "segments": segments["table"], "total": segments["total"],
            "gap_axis": segments["gap_axis"], "n_gap_long": segments["n_gap_long"],
            "tier_evidence": tier_evidence(data, n_boot=n_boot),
            "notes": [CAVEAT,
                      "군의 경계(상위 10%, 다음 20%)는 데이터 근거가 없는 운영 가정이다.",
                      "군별 실제 비율(tier_evidence)은 평가 구간(02-26, 03-05, 03-12)에서 분할 모델로 잰 값이다. "
                      "현재 점수용 모델은 정답이 없어 따로 평가할 수 없다.",
                      f"인원이 {MIN_CELL}명 미만인 칸은 해석을 보류한다.",
                      "소통 공백 축은 '어떤 아티스트를 팔로우하는가'에 따라 정해지는 아티스트 구성 분류이며, "
                      "이탈 위험 요인으로 검증되지 않았다."]}

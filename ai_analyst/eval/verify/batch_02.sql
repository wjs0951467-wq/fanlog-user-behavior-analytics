-- FANLOG 평가 후보 확인용 SQL, 두 번째 묶음 (10문항)
--
-- 이 파일은 정답이 아니다. SQL 은 AI(Claude Code)가 썼고 실행하지 않았다. 사람이 DBeaver(읽기 전용 계정 fanlog_ro)에서 실행해 확인한다.
-- 2026-12-25 에 사람이 문장 30개를 표 하나로 합쳐 실행했다. 10문항 모두 ref 와 check 가 같았고 trap 은 달랐다. 값은 VERIFY_CHECKLIST.md 에 있다.
-- 문항마다 세 문장이 있다. 첫 열 label 로 어떤 결과인지 구분한다.
--   Qnn_ref   : 기준 SQL (candidates.yaml 의 reference_sql 에 label 열만 붙였다)
--   Qnn_check : 다른 테이블이나 경로로 같은 값을 구하는 독립 확인. ref 와 같아야 한다
--   Qnn_trap  : 함정에 빠졌을 때의 값. ref 와 달라야 한다 (같으면 그 문항은 구분력이 없다)
-- 모든 문장은 SELECT 다. 시각을 날짜로 바꾸는 곳에는 시간대를 직접 적어서 DBeaver 의 시간대 설정에 영향을 받지 않는다.
-- 한계: 모든 테이블이 같은 생성 코드에서 나온 가상 데이터라, check 는 SQL 논리의 확인이지 원본의 독립 검증은 아니다.

-- ============================== 단순 집계 ==============================

-- [Q05] 환불이 발생한 주문은 몇 건이야? 부분 환불도 포함해서.
SELECT 'Q05_ref' AS label, COUNT(*) AS refunded_orders
FROM fact_order
WHERE status IN ('refunded', 'partially_refunded');

-- check: 주문 상태 대신 refund 이벤트의 고유 거래 수
SELECT 'Q05_check' AS label, COUNT(DISTINCT transaction_id) AS refunded_orders
FROM fact_user_event
WHERE event_name = 'refund';

-- trap: 부분 환불을 빠뜨림
SELECT 'Q05_trap' AS label, COUNT(*) AS refunded_orders
FROM fact_order
WHERE status = 'refunded';

-- [Q07] 아티스트 쪽에서 올린 소통 활동은 종류별로 몇 건이야? 종류 이름은 데이터에 저장된 값 그대로 적어줘.
SELECT 'Q07_ref' AS label, activity_type, COUNT(*) AS activities
FROM fact_artist_activity
GROUP BY activity_type
ORDER BY activities DESC;

-- check: 아티스트 x 일자 뷰의 일별 횟수를 더한다 (이 뷰도 같은 원본 테이블을 집계한 것이라 독립성은 약하다)
SELECT 'Q07_check' AS label, 'post' AS activity_type, SUM(post_count) AS activities FROM mart_artist_daily
UNION ALL
SELECT 'Q07_check' AS label, 'message' AS activity_type, SUM(message_count) AS activities FROM mart_artist_daily
UNION ALL
SELECT 'Q07_check' AS label, 'live' AS activity_type, SUM(live_count) AS activities FROM mart_artist_daily
ORDER BY activities DESC;

-- trap: 아티스트의 활동이 아니라 팬이 보거나 연 이벤트를 셈
SELECT 'Q07_trap' AS label, event_name, COUNT(*) AS activities
FROM fact_user_event
WHERE event_name IN ('artist_post_view', 'message_open', 'live_view_start')
GROUP BY event_name
ORDER BY activities DESC;

-- ============================== 조인 ==============================

-- [Q13] 국가 그룹별 구매 건수는 어떻게 돼? 탈퇴 처리된 사용자의 주문도 포함해줘.
SELECT 'Q13_ref' AS label, u.country_group, COUNT(*) AS purchases
FROM fact_order o
JOIN dim_user u ON u.user_id = o.user_id
WHERE o.status <> 'pending'
GROUP BY u.country_group
ORDER BY purchases DESC;

-- check: 주문 테이블 대신 purchase 이벤트의 고유 거래 수
SELECT 'Q13_check' AS label, u.country_group, COUNT(DISTINCT e.transaction_id) AS purchases
FROM fact_user_event e
JOIN dim_user u ON u.user_id = e.user_id
WHERE e.event_name = 'purchase'
GROUP BY u.country_group
ORDER BY purchases DESC;

-- trap: 결제가 끝나지 않은(pending) 주문까지 셈
SELECT 'Q13_trap' AS label, u.country_group, COUNT(*) AS purchases
FROM fact_order o
JOIN dim_user u ON u.user_id = o.user_id
GROUP BY u.country_group
ORDER BY purchases DESC;

-- [Q16] 유입 채널별로 현재 메시지 구독을 유지 중인 팬이 몇 명인지 알려줘. 탈퇴 시점과 상관없이 탈퇴 처리된 사용자는 모두 빼고.
SELECT 'Q16_ref' AS label, u.acquisition_channel, COUNT(DISTINCT s.user_id) AS subscribers
FROM fact_message_subscription s
JOIN dim_user u ON u.user_id = s.user_id
WHERE s.ended_at_utc IS NULL
  AND u.is_deleted IS NOT TRUE
GROUP BY u.acquisition_channel
ORDER BY subscribers DESC;

-- check: 구독 테이블 대신 이벤트로, 시작 횟수가 해지 횟수보다 많은 팬을 센다. 탈퇴 여부는 탈퇴 시각으로 본다
WITH sub_events AS (
  SELECT user_id,
         COUNT(*) FILTER (WHERE event_name = 'message_subscription_start') AS starts,
         COUNT(*) FILTER (WHERE event_name = 'message_subscription_cancel') AS cancels
  FROM fact_user_event
  WHERE event_name IN ('message_subscription_start', 'message_subscription_cancel')
  GROUP BY user_id
)
SELECT 'Q16_check' AS label, u.acquisition_channel, COUNT(*) AS subscribers
FROM sub_events s
JOIN dim_user u ON u.user_id = s.user_id
WHERE s.starts > s.cancels
  AND u.deleted_at_utc IS NULL
GROUP BY u.acquisition_channel
ORDER BY subscribers DESC;

-- trap: 사람 수가 아니라 구독 건수를 셈
SELECT 'Q16_trap' AS label, u.acquisition_channel, COUNT(*) AS subscribers
FROM fact_message_subscription s
JOIN dim_user u ON u.user_id = s.user_id
WHERE s.ended_at_utc IS NULL
  AND u.is_deleted IS NOT TRUE
GROUP BY u.acquisition_channel
ORDER BY subscribers DESC;

-- ============================== 지표 정의 ==============================

-- [Q18] 지금까지 환불해 준 금액은 다 합쳐서 얼마야?
SELECT 'Q18_ref' AS label, SUM(refund_amount) AS refund_total
FROM fact_order;

-- check: 주문 테이블 대신 refund 이벤트에 적힌 금액(parameters 의 value)을 더한다
SELECT 'Q18_check' AS label, SUM((parameters ->> 'value')::numeric) AS refund_total
FROM fact_user_event
WHERE event_name = 'refund';

-- trap: 환불액이 아니라 환불된 주문의 주문금액을 더함 (부분 환불에서 커진다)
SELECT 'Q18_trap' AS label, SUM(order_amount) AS refund_total
FROM fact_order
WHERE status IN ('refunded', 'partially_refunded');

-- [Q22] 마지막 날짜 기준으로 이탈 위험(at_risk)이거나 휴면(dormant)인 팬은 합쳐서 몇 명이야? 탈퇴 시점과 상관없이 탈퇴 처리된 사용자는 모두 빼고.
SELECT 'Q22_ref' AS label, COUNT(DISTINCT m.user_id) AS fans
FROM mart_user_daily m
JOIN dim_user u ON u.user_id = m.user_id
WHERE m.activity_date_kst = (SELECT MAX(activity_date_kst) FROM mart_user_daily)
  AND m.activity_status IN ('at_risk', 'dormant')
  AND u.is_deleted IS NOT TRUE;

-- check: 활동 상태 뷰를 쓰지 않고, 핵심 활동 12종의 이벤트에서 마지막 활동일을 구해 14일 이상 지난 팬을 센다
--        활동이 한 번도 없으면 가입일(분석 시작 전 가입자는 2026-01-01)부터 센다. sql/marts/002_mart_user_daily.sql 의 정의와 같다
WITH last_core AS (
  SELECT user_id, MAX(event_date_kst) AS last_date
  FROM fact_user_event
  WHERE event_name IN ('artist_follow', 'message_subscription_start', 'artist_post_view', 'message_open',
                       'live_view_start', 'content_view', 'content_like', 'comment_create',
                       'view_item', 'add_to_cart', 'begin_checkout', 'purchase')
  GROUP BY user_id
)
SELECT 'Q22_check' AS label, COUNT(*) AS fans
FROM dim_user u
LEFT JOIN last_core c ON c.user_id = u.user_id
WHERE u.deleted_at_utc IS NULL
  AND (SELECT MAX(event_date_kst) FROM fact_user_event)
      - COALESCE(c.last_date, GREATEST(u.signup_date_kst, DATE '2026-01-01')) >= 14;

-- trap: 탈퇴 처리된 사용자를 빼지 않음
SELECT 'Q22_trap' AS label, COUNT(DISTINCT m.user_id) AS fans
FROM mart_user_daily m
WHERE m.activity_date_kst = (SELECT MAX(activity_date_kst) FROM mart_user_daily)
  AND m.activity_status IN ('at_risk', 'dormant');

-- ============================== 기간 해석 ==============================

-- [Q28] 이번 달에 올라온 콘텐츠는 몇 개야?
SELECT 'Q28_ref' AS label, COUNT(*) AS contents
FROM dim_content
WHERE date_trunc('month', published_date_kst) = (SELECT date_trunc('month', MAX(published_date_kst)) FROM dim_content);

-- check: KST 날짜 열 대신 발행 시각을 한국시간으로 바꿔 2026년 3월 범위를 직접 적는다 (뷰도 같은 콘텐츠 테이블에서 나온다)
SELECT 'Q28_check' AS label, COUNT(*) AS contents
FROM mart_content_performance
WHERE published_timestamp_utc >= TIMESTAMP '2026-03-01 00:00:00' AT TIME ZONE 'Asia/Seoul'
  AND published_timestamp_utc < TIMESTAMP '2026-04-01 00:00:00' AT TIME ZONE 'Asia/Seoul';

-- trap: 데이터의 마지막 달이 아니라 실행하는 날의 달로 셈
SELECT 'Q28_trap' AS label, COUNT(*) AS contents
FROM dim_content
WHERE date_trunc('month', published_date_kst) = date_trunc('month', (NOW() AT TIME ZONE 'Asia/Seoul')::date);

-- [Q29] 한국시간 기준 2026년 1월에 새로 생긴 팔로우는 몇 건이야? 나중에 해제한 것도 포함해줘.
SELECT 'Q29_ref' AS label, COUNT(*) AS follows
FROM bridge_user_artist_follow
WHERE (followed_at_utc AT TIME ZONE 'Asia/Seoul')::date BETWEEN DATE '2026-01-01' AND DATE '2026-01-31';

-- check: 팔로우 이력 대신 artist_follow 이벤트를 KST 날짜 열로 센다
SELECT 'Q29_check' AS label, COUNT(*) AS follows
FROM fact_user_event
WHERE event_name = 'artist_follow'
  AND event_date_kst BETWEEN DATE '2026-01-01' AND DATE '2026-01-31';

-- trap: UTC 날짜로 자름
SELECT 'Q29_trap' AS label, COUNT(*) AS follows
FROM bridge_user_artist_follow
WHERE (followed_at_utc AT TIME ZONE 'UTC')::date BETWEEN DATE '2026-01-01' AND DATE '2026-01-31';

-- ============================== 함정 ==============================

-- [Q31] 장바구니에 담은 팬과 상품 조합 중에서 구매 완료(전액·부분 환불 주문은 모두 제외)까지 이어진 비율을 하나의 값으로만 알려줘. 0과 1 사이의 값으로, 소수 넷째 자리까지 반올림해줘.
SELECT 'Q31_ref' AS label, ROUND(COUNT(*) FILTER (WHERE reached_purchase)::numeric / COUNT(*), 4) AS cart_to_purchase_rate
FROM mart_commerce_funnel
WHERE reached_add_to_cart;

-- check: 퍼널 뷰를 쓰지 않고 원본에서 다시 만든다. 팬 x 상품마다 처음 담은 시각을 구하고,
--        그 뒤에 그 상품으로 결제를 시작한 첫 주문이 completed 인지 본다 (환불된 주문은 뷰와 같이 구매로 세지 않는다)
WITH cart AS (
  SELECT user_id, product_id, MIN(event_timestamp_utc) AS first_cart_at
  FROM fact_user_event
  WHERE event_name = 'add_to_cart'
  GROUP BY user_id, product_id
),
first_order AS (
  SELECT DISTINCT ON (c.user_id, c.product_id) c.user_id, c.product_id, o.status
  FROM cart c
  JOIN fact_order o ON o.user_id = c.user_id AND o.created_at_utc >= c.first_cart_at
  JOIN fact_order_item i ON i.transaction_id = o.transaction_id AND i.product_id = c.product_id
  ORDER BY c.user_id, c.product_id, o.created_at_utc
)
SELECT 'Q31_check' AS label, ROUND(COUNT(*) FILTER (WHERE f.status = 'completed')::numeric / COUNT(*), 4) AS cart_to_purchase_rate
FROM cart c
LEFT JOIN first_order f ON f.user_id = c.user_id AND f.product_id = c.product_id;

-- trap: 닫힌 퍼널을 끝까지 거친 행만 남기고 비율을 구함 (항상 1 이 된다)
SELECT 'Q31_trap' AS label, ROUND(COUNT(*) FILTER (WHERE reached_purchase)::numeric / COUNT(*), 4) AS cart_to_purchase_rate
FROM mart_commerce_funnel
WHERE is_closed_funnel_complete;

-- [Q33] 분석 기간 중에 하루라도 휴면 상태였던 팬은 몇 명이야? 탈퇴 시점과 상관없이 탈퇴 처리된 사용자는 모두 빼고.
SELECT 'Q33_ref' AS label, COUNT(DISTINCT m.user_id) AS fans
FROM mart_user_daily m
JOIN dim_user u ON u.user_id = m.user_id
WHERE m.activity_status = 'dormant'
  AND u.is_deleted IS NOT TRUE;

-- check: 활동 상태 뷰를 쓰지 않고, 이벤트에서 핵심 활동일 사이의 간격을 구한다
--        활동일(또는 추적 시작일) 뒤 30일째에도 활동이 없으면 그날부터 휴면이다. 그래서 다음 활동일까지의 간격이 30일보다 커야 한다
--        다음 활동이 없으면 분석 기간 다음 날(2026-04-01)까지의 간격으로 본다
WITH marks AS (
  SELECT user_id, GREATEST(signup_date_kst, DATE '2026-01-01') AS mark_date
  FROM dim_user
  UNION
  SELECT user_id, event_date_kst AS mark_date
  FROM fact_user_event
  WHERE event_name IN ('artist_follow', 'message_subscription_start', 'artist_post_view', 'message_open',
                       'live_view_start', 'content_view', 'content_like', 'comment_create',
                       'view_item', 'add_to_cart', 'begin_checkout', 'purchase')
),
gaps AS (
  SELECT user_id, mark_date, LEAD(mark_date) OVER (PARTITION BY user_id ORDER BY mark_date) AS next_date
  FROM marks
)
SELECT 'Q33_check' AS label, COUNT(DISTINCT g.user_id) AS fans
FROM gaps g
JOIN dim_user u ON u.user_id = g.user_id
WHERE u.deleted_at_utc IS NULL
  AND COALESCE(g.next_date, DATE '2026-04-01') - g.mark_date > 30;

-- trap: 사람 수가 아니라 사용자 x 일자 행 수를 셈
SELECT 'Q33_trap' AS label, COUNT(*) AS fans
FROM mart_user_daily
WHERE activity_status = 'dormant';

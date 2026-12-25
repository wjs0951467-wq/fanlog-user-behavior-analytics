-- FANLOG 두 번째 평가(v2) 후보 H01~H20 확인용 SQL
--
-- 이 파일은 정답이 아니다. SQL 은 AI(Claude Code)가 스키마와 문서만 보고 썼고, 실제 DB 에서 실행하지 않았다.
-- 사람이 DBeaver(읽기 전용 계정 fanlog_ro)에서 실행한다. 문장은 하나이고 SELECT 만 한다 (커서를 두고 Ctrl+Enter).
-- 결과: q, 해석, 항목, ref_value(기준 SQL), check_value(독립 확인 SQL). 두 값이 모든 줄에서 같아야 한다. 사용자 ID 는 나오지 않는다.
-- 5초 제한에 걸리면: 맨 아래 WHERE 의 범위를 'H01'~'H10', 'H11'~'H20' 처럼 나눠 실행한다. 고르지 않은 문항은 계산하지 않도록 썼다.
--   그래도 느리면 같은 세션에서 SET jit = off; 를 먼저 한 번 실행한다 (긴 SQL 은 준비 시간이 길 수 있다. 데이터는 바뀌지 않는다).
-- 다른 줄만 보려면: 맨 아래 HAVING 줄의 주석을 푼다.
--
-- 이름: *_r = 기준(테이블과 *_kst 날짜 열), *_c = 독립 확인(이벤트 로그와 UTC 시각을 Asia/Seoul 로 바꾼 날짜).
-- 순위가 있는 해석에는 "0-1 1위" ~ "0-4 2위 값" 줄이 붙는다. "0-3 1위 동점 수"가 2 이상이면 동점이다.
-- 기준일은 데이터 마지막 날 2026-03-31 로 두었다: 이번 달 = 3월, 지난달 = 2월, 최근 14일 = 3/18~3/31 (사람이 확정할 기준이다).
-- 해석의 글자(A, B, ...)는 candidates_v2.yaml 의 interpretations 와 같다. 탈퇴한 팬은 따로 적지 않으면 포함한다.
-- 한계: 모든 테이블이 같은 생성 코드에서 나온 가상 데이터라, check 는 SQL 논리의 확인이지 원본의 독립 검증은 아니다.
--       H05(시청 시간)와 H12(영상 묶음)는 원천이나 묶는 조건이 하나뿐이라 특히 약하다.

WITH
-- ============================== 공통 재료 ==============================
visit_r AS (  -- 방문 = session_start. 팬 x 날짜
  SELECT DISTINCT user_id, event_date_kst AS d FROM fact_user_event WHERE event_name = 'session_start'
),
visit_c AS (
  SELECT DISTINCT user_id, (event_timestamp_utc AT TIME ZONE 'Asia/Seoul')::date AS d FROM fact_user_event WHERE event_name = 'session_start'
),
core_r AS (  -- 핵심 활동 12종 (이벤트 추적 계획서 8.1). 문서의 DAU 기준
  SELECT DISTINCT user_id, event_date_kst AS d FROM fact_user_event
  WHERE event_name IN ('artist_follow', 'message_subscription_start', 'artist_post_view', 'message_open', 'live_view_start', 'content_view',
                       'content_like', 'comment_create', 'view_item', 'add_to_cart', 'begin_checkout', 'purchase')
),
core_c AS (  -- 같은 12종을 "나머지를 빼는" 방식으로
  SELECT DISTINCT user_id, (event_timestamp_utc AT TIME ZONE 'Asia/Seoul')::date AS d FROM fact_user_event
  WHERE event_name NOT IN ('sign_up', 'session_start', 'artist_view', 'artist_unfollow', 'message_subscription_cancel', 'refund')
),
sale_r AS (  -- 결제가 끝난 주문의 상품 줄 (환불 포함, pending 제외)
  SELECT o.transaction_id, o.user_id, o.status, o.completed_at_utc AS ts, (o.completed_at_utc AT TIME ZONE 'Asia/Seoul')::date AS d,
         p.product_id, p.product_name, p.product_type, p.artist_id, i.quantity, i.quantity * i.unit_price - i.discount_amount AS amount
  FROM fact_order o
  JOIN fact_order_item i ON i.transaction_id = o.transaction_id
  JOIN dim_product p ON p.product_id = i.product_id
  WHERE o.status <> 'pending'
),
refund_ev AS (  -- 환불 시각은 이벤트에만 있다 (fact_order 에는 환불일이 없다)
  SELECT transaction_id, event_date_kst AS d, (event_timestamp_utc AT TIME ZONE 'Asia/Seoul')::date AS d_utc,
         ROUND((parameters ->> 'value')::numeric) AS refunded
  FROM fact_user_event WHERE event_name = 'refund'
),
pay_c AS (
  SELECT e.transaction_id, e.user_id, e.event_timestamp_utc AS ts, (e.event_timestamp_utc AT TIME ZONE 'Asia/Seoul')::date AS d,
         ROUND((e.parameters ->> 'value')::numeric) AS paid, COALESCE(r.refunded, 0) AS refunded
  FROM fact_user_event e LEFT JOIN refund_ev r ON r.transaction_id = e.transaction_id
  WHERE e.event_name = 'purchase'
),
sale_c AS (
  SELECT c.transaction_id, c.user_id, c.ts, c.d, c.paid, c.refunded, p.product_id, p.product_name, p.product_type, p.artist_id,
         i.quantity, i.quantity * i.unit_price - i.discount_amount AS amount
  FROM pay_c c
  JOIN fact_order_item i ON i.transaction_id = c.transaction_id
  JOIN dim_product p ON p.product_id = i.product_id
),
follow_r AS (  -- 팔로우 구간 (KST 날짜). e 가 NULL 이면 지금도 팔로우 중
  SELECT user_id, artist_id, (followed_at_utc AT TIME ZONE 'Asia/Seoul')::date AS s, (unfollowed_at_utc AT TIME ZONE 'Asia/Seoul')::date AS e
  FROM bridge_user_artist_follow
),
follow_c AS (  -- 이벤트의 순서로 구간을 다시 만든다: 팔로우 다음에 오는 이벤트가 해제다
  SELECT user_id, artist_id, s, e, LAG(e) OVER (PARTITION BY user_id, artist_id ORDER BY ts) AS prev_e
  FROM (
    SELECT user_id, artist_id, event_name, event_timestamp_utc AS ts, (event_timestamp_utc AT TIME ZONE 'Asia/Seoul')::date AS s,
           (LEAD(event_timestamp_utc) OVER (PARTITION BY user_id, artist_id ORDER BY event_timestamp_utc) AT TIME ZONE 'Asia/Seoul')::date AS e
    FROM fact_user_event WHERE event_name IN ('artist_follow', 'artist_unfollow')
  ) x
  WHERE event_name = 'artist_follow'
),
act_r AS (  -- 핵심 활동을 아티스트에 연결 (mart_artist_daily 의 core_activity_by_artist 와 같은 규칙)
  SELECT event_id, event_name, user_id, artist_id, event_date_kst AS d FROM fact_user_event
  WHERE event_name IN ('artist_follow', 'message_subscription_start', 'artist_post_view', 'message_open', 'live_view_start')
  UNION ALL
  SELECT e.event_id, e.event_name, e.user_id, c.artist_id, e.event_date_kst FROM fact_user_event e
  JOIN dim_content c ON c.content_id = e.content_id WHERE e.event_name IN ('content_view', 'content_like', 'comment_create')
  UNION ALL
  SELECT e.event_id, e.event_name, e.user_id, p.artist_id, e.event_date_kst FROM fact_user_event e
  JOIN dim_product p ON p.product_id = e.product_id WHERE e.event_name IN ('view_item', 'add_to_cart')
  UNION ALL
  SELECT e.event_id, e.event_name, e.user_id, p.artist_id, e.event_date_kst FROM fact_user_event e
  JOIN fact_order_item i ON i.transaction_id = e.transaction_id
  JOIN dim_product p ON p.product_id = i.product_id WHERE e.event_name IN ('begin_checkout', 'purchase')
),
act_c AS (  -- 한 번의 조인으로 연결
  SELECT e.event_id, e.event_name, e.user_id, COALESCE(e.artist_id, c.artist_id, p.artist_id, op.artist_id) AS artist_id,
         (e.event_timestamp_utc AT TIME ZONE 'Asia/Seoul')::date AS d
  FROM fact_user_event e
  LEFT JOIN dim_content c ON c.content_id = e.content_id
  LEFT JOIN dim_product p ON p.product_id = e.product_id
  LEFT JOIN (SELECT DISTINCT i.transaction_id, q.artist_id FROM fact_order_item i JOIN dim_product q ON q.product_id = i.product_id) op
         ON op.transaction_id = e.transaction_id
  WHERE e.event_name NOT IN ('sign_up', 'session_start', 'artist_view', 'artist_unfollow', 'message_subscription_cancel', 'refund')
),

-- ============================== 월별 값 (H01, H14, H20): 1~3월 값과 차이를 함께 낸다 ==============================
monthly (side, q, k, m, val) AS NOT MATERIALIZED (
  -- H01 방문 팬 수
  SELECT 'ref', 'H01', 'A. 하루 평균 방문 팬 수 (방문 = session_start)', EXTRACT(MONTH FROM d)::int, ROUND(AVG(n), 2)
  FROM (SELECT d, COUNT(*)::numeric AS n FROM visit_r GROUP BY d) x GROUP BY 4
  UNION ALL
  SELECT 'check', 'H01', 'A. 하루 평균 방문 팬 수 (방문 = session_start)', m.m, ROUND(COUNT(v.user_id)::numeric / m.days, 2)
  FROM (VALUES (1, 31), (2, 28), (3, 31)) AS m (m, days) LEFT JOIN visit_c v ON EXTRACT(MONTH FROM v.d)::int = m.m GROUP BY m.m, m.days
  UNION ALL
  SELECT 'ref', 'H01', 'B. 하루 평균 활동 팬 수 (문서의 DAU, 핵심 활동 12종)', EXTRACT(MONTH FROM d)::int, ROUND(AVG(n), 2)
  FROM (SELECT d, COUNT(*)::numeric AS n FROM core_r GROUP BY d) x GROUP BY 4
  UNION ALL
  SELECT 'check', 'H01', 'B. 하루 평균 활동 팬 수 (문서의 DAU, 핵심 활동 12종)', m.m, ROUND(COUNT(v.user_id)::numeric / m.days, 2)
  FROM (VALUES (1, 31), (2, 28), (3, 31)) AS m (m, days) LEFT JOIN core_c v ON EXTRACT(MONTH FROM v.d)::int = m.m GROUP BY m.m, m.days
  UNION ALL
  SELECT 'ref', 'H01', 'C. 그 달에 한 번이라도 방문한 팬 수', EXTRACT(MONTH FROM d)::int, COUNT(DISTINCT user_id)::numeric FROM visit_r GROUP BY 4
  UNION ALL
  SELECT 'check', 'H01', 'C. 그 달에 한 번이라도 방문한 팬 수', m, COUNT(*)::numeric
  FROM (SELECT user_id, EXTRACT(MONTH FROM d)::int AS m FROM visit_c GROUP BY 1, 2) x GROUP BY m
  UNION ALL
  SELECT 'ref', 'H01', 'D. 그 달에 한 번이라도 활동한 팬 수 (핵심 활동 12종)', EXTRACT(MONTH FROM d)::int, COUNT(DISTINCT user_id)::numeric FROM core_r GROUP BY 4
  UNION ALL
  SELECT 'check', 'H01', 'D. 그 달에 한 번이라도 활동한 팬 수 (핵심 활동 12종)', m, COUNT(*)::numeric
  FROM (SELECT user_id, EXTRACT(MONTH FROM d)::int AS m FROM core_c GROUP BY 1, 2) x GROUP BY m
  UNION ALL
  -- H14 매출. A 와 B 는 H20 의 전제 확인에도 그대로 쓴다
  SELECT 'ref', z.q, z.k, EXTRACT(MONTH FROM o.completed_at_utc AT TIME ZONE 'Asia/Seoul')::int, SUM(CASE WHEN z.net THEN o.order_amount - o.refund_amount ELSE o.order_amount END)
  FROM fact_order o
  CROSS JOIN (VALUES ('H14', 'A. 환불을 뺀 금액, 결제 완료 월', true), ('H14', 'B. 환불을 빼지 않은 금액, 결제 완료 월', false),
                     ('H20', 'A. 전제 확인: 환불을 뺀 월 매출', true), ('H20', 'B. 전제 확인: 환불을 빼지 않은 월 매출', false)) AS z (q, k, net)
  WHERE o.status <> 'pending' GROUP BY z.q, z.k, 4
  UNION ALL
  SELECT 'check', z.q, z.k, EXTRACT(MONTH FROM c.d)::int, SUM(CASE WHEN z.net THEN c.paid - c.refunded ELSE c.paid END)
  FROM pay_c c
  CROSS JOIN (VALUES ('H14', 'A. 환불을 뺀 금액, 결제 완료 월', true), ('H14', 'B. 환불을 빼지 않은 금액, 결제 완료 월', false),
                     ('H20', 'A. 전제 확인: 환불을 뺀 월 매출', true), ('H20', 'B. 전제 확인: 환불을 빼지 않은 월 매출', false)) AS z (q, k, net)
  GROUP BY z.q, z.k, 4
  UNION ALL
  SELECT 'ref', 'H14', 'C. 환불이 전혀 없는 주문만 (status = completed, 대시보드의 총매출 조건)', EXTRACT(MONTH FROM completed_at_utc AT TIME ZONE 'Asia/Seoul')::int, SUM(order_amount)
  FROM fact_order WHERE status = 'completed' GROUP BY 4
  UNION ALL
  SELECT 'check', 'H14', 'C. 환불이 전혀 없는 주문만 (status = completed, 대시보드의 총매출 조건)', EXTRACT(MONTH FROM d)::int, SUM(paid)
  FROM pay_c WHERE refunded = 0 GROUP BY 4
  UNION ALL
  SELECT 'ref', 'H14', 'D. 환불을 뺀 금액, 결제 시작 월 (created_at)', EXTRACT(MONTH FROM created_at_utc AT TIME ZONE 'Asia/Seoul')::int, SUM(order_amount - refund_amount)
  FROM fact_order WHERE status <> 'pending' GROUP BY 4
  UNION ALL
  SELECT 'check', 'H14', 'D. 환불을 뺀 금액, 결제 시작 월 (created_at)', EXTRACT(MONTH FROM b.event_date_kst)::int, SUM(c.paid - c.refunded)
  FROM pay_c c JOIN fact_user_event b ON b.transaction_id = c.transaction_id AND b.event_name = 'begin_checkout' GROUP BY 4
  UNION ALL
  SELECT 'ref', 'H14', 'E. 환불을 환불이 일어난 달에서 뺀 금액', m, SUM(v) FROM (
    SELECT EXTRACT(MONTH FROM completed_at_utc AT TIME ZONE 'Asia/Seoul')::int AS m, order_amount AS v FROM fact_order WHERE status <> 'pending'
    UNION ALL
    SELECT EXTRACT(MONTH FROM r.d)::int, -o.refund_amount FROM fact_order o JOIN refund_ev r ON r.transaction_id = o.transaction_id) x GROUP BY m
  UNION ALL
  SELECT 'check', 'H14', 'E. 환불을 환불이 일어난 달에서 뺀 금액', EXTRACT(MONTH FROM event_timestamp_utc AT TIME ZONE 'Asia/Seoul')::int,
         SUM(CASE WHEN event_name = 'purchase' THEN 1 ELSE -1 END * ROUND((parameters ->> 'value')::numeric))
  FROM fact_user_event WHERE event_name IN ('purchase', 'refund') GROUP BY 4
),

-- ============================== 순위 재료 (H03, H04, H05, H07, H18, H19, H20): 1위, 동점 수, 2위를 함께 낸다 ==============================
album_sales AS (  -- 앨범별 판매와 환불 주문 수. 한 건도 안 팔린 앨범도 0 으로 나온다
  SELECT 'ref' AS side, p.product_name, COUNT(DISTINCT s.transaction_id) AS sold,
         COUNT(DISTINCT s.transaction_id) FILTER (WHERE s.status IN ('refunded', 'partially_refunded')) AS refunds,
         COUNT(DISTINCT s.transaction_id) FILTER (WHERE s.status = 'refunded') AS full_refunds
  FROM dim_product p LEFT JOIN sale_r s ON s.product_id = p.product_id WHERE p.product_type = 'album' GROUP BY p.product_name
  UNION ALL
  SELECT 'check', p.product_name, COUNT(DISTINCT s.transaction_id), COUNT(DISTINCT s.transaction_id) FILTER (WHERE s.refunded > 0),
         COUNT(DISTINCT s.transaction_id) FILTER (WHERE s.refunded = s.paid)
  FROM dim_product p LEFT JOIN sale_c s ON s.product_id = p.product_id WHERE p.product_type = 'album' GROUP BY p.product_name
),
watch AS (  -- 라이브 시청 시간(초)과 나간 시각(추정). 이벤트는 누적 60초가 된 시점에 남는다
  SELECT (parameters ->> 'watch_seconds')::numeric AS sec,
         (event_timestamp_utc + ((parameters ->> 'watch_seconds')::int - 60) * INTERVAL '1 second') AT TIME ZONE 'Asia/Seoul' AS left_at
  FROM fact_user_event WHERE event_name = 'live_view_start'
),
refund_item AS (  -- 환불된 주문에 든 상품. 환불은 주문 단위라 부분 환불이 어느 상품의 것인지는 알 수 없다
  SELECT 'ref' AS side, s.product_name, s.transaction_id, r.d FROM sale_r s JOIN refund_ev r ON r.transaction_id = s.transaction_id
  WHERE s.status IN ('refunded', 'partially_refunded')
  UNION ALL
  SELECT 'check', p.product_name, r.transaction_id, r.d_utc FROM refund_ev r
  JOIN fact_order_item i ON i.transaction_id = r.transaction_id JOIN dim_product p ON p.product_id = i.product_id
),
month_sales AS (  -- 상품 x 월 판매
  SELECT 'ref' AS side, product_name, EXTRACT(MONTH FROM d)::int AS m, SUM(quantity) AS qty, COUNT(DISTINCT transaction_id) AS orders,
         SUM(amount) AS amount, COALESCE(SUM(quantity) FILTER (WHERE status <> 'refunded'), 0) AS kept_qty
  FROM sale_r GROUP BY product_name, 3
  UNION ALL
  SELECT 'check', product_name, EXTRACT(MONTH FROM d)::int, SUM(quantity), COUNT(DISTINCT transaction_id),
         SUM(amount), COALESCE(SUM(quantity) FILTER (WHERE refunded < paid), 0)
  FROM sale_c GROUP BY product_name, 3
),
month_drop AS (  -- 2월보다 3월에 줄어든 만큼 (양수면 줄었다). 3월에 하나도 안 팔린 상품은 0 으로 본다
  SELECT side, product_name,
         COALESCE(SUM(amount) FILTER (WHERE m = 2), 0) - COALESCE(SUM(amount) FILTER (WHERE m = 3), 0) AS amount_drop,
         COALESCE(SUM(qty) FILTER (WHERE m = 2), 0) - COALESCE(SUM(qty) FILTER (WHERE m = 3), 0) AS qty_drop
  FROM month_sales GROUP BY side, product_name
),
ranks (side, q, k, item, val, listed) AS NOT MATERIALIZED (
  -- H03 해지
  SELECT 'ref', 'H03', z.k, a.artist_name,
         (CASE z.t WHEN 1 THEN COUNT(DISTINCT s.user_id) WHEN 2 THEN COUNT(DISTINCT s.user_id) FILTER (WHERE s.cancel_reason_category = 'user_cancel')
                   ELSE COUNT(s.subscription_id) END)::numeric, true
  FROM dim_artist a LEFT JOIN fact_message_subscription s ON s.artist_id = a.artist_id AND s.ended_at_utc IS NOT NULL
  CROSS JOIN (VALUES (1, 'A. 해지한 팬 수 (직접 해지 + 자동 만료)'), (2, 'B. 직접 해지한 팬 수 (자동 만료 제외)'), (3, 'C. 해지 건수')) AS z (t, k)
  GROUP BY z.t, z.k, a.artist_name
  UNION ALL
  SELECT 'check', 'H03', z.k, a.artist_name,
         (CASE z.t WHEN 1 THEN COUNT(DISTINCT e.user_id) WHEN 2 THEN COUNT(DISTINCT e.user_id) FILTER (WHERE (e.parameters ->> 'cancel_reason_category') <> 'expired_no_renewal')
                   ELSE COUNT(e.event_id) END)::numeric, true
  FROM dim_artist a LEFT JOIN fact_user_event e ON e.artist_id = a.artist_id AND e.event_name = 'message_subscription_cancel'
  CROSS JOIN (VALUES (1, 'A. 해지한 팬 수 (직접 해지 + 자동 만료)'), (2, 'B. 직접 해지한 팬 수 (자동 만료 제외)'), (3, 'C. 해지 건수')) AS z (t, k)
  GROUP BY z.t, z.k, a.artist_name
  UNION ALL
  -- H04 활발한 팀
  SELECT x.side, 'H04', z.k, a.artist_name,
         CASE z.t WHEN 1 THEN x.fans WHEN 2 THEN x.events WHEN 3 THEN x.engaged ELSE ROUND(x.events / NULLIF(x.fans, 0), 2) END, true
  FROM (SELECT 'ref' AS side, artist_id, COUNT(DISTINCT user_id)::numeric AS fans, COUNT(DISTINCT event_id)::numeric AS events,
               COUNT(DISTINCT user_id) FILTER (WHERE event_name IN ('content_like', 'comment_create', 'message_open', 'live_view_start'))::numeric AS engaged
        FROM act_r GROUP BY artist_id
        UNION ALL
        SELECT 'check', artist_id, COUNT(DISTINCT user_id)::numeric, COUNT(DISTINCT event_id)::numeric,
               COUNT(DISTINCT user_id) FILTER (WHERE event_name IN ('content_like', 'comment_create', 'message_open', 'live_view_start'))::numeric
        FROM act_c GROUP BY artist_id) x
  JOIN dim_artist a ON a.artist_id = x.artist_id
  CROSS JOIN (VALUES (1, 'A. 활동한 팬 수 (핵심 활동 12종)'), (2, 'B. 활동 횟수'), (3, 'C. 참여한 팬 수 (좋아요, 댓글, 메시지 열람, 라이브)'), (4, 'D. 팬 한 명당 활동 횟수')) AS z (t, k)
  UNION ALL
  -- H05 시청 시간 구간과 나간 시각
  SELECT 'ref', 'H05', 'B. 시청 시간으로 대신 답하기', FLOOR(sec / 60)::int || '분대', COUNT(*)::numeric, false FROM watch GROUP BY 4
  UNION ALL
  SELECT 'check', 'H05', 'B. 시청 시간으로 대신 답하기', ((sec::int - sec::int % 60) / 60.0)::int || '분대', COUNT(*)::numeric, false FROM watch GROUP BY 4
  UNION ALL
  SELECT 'ref', 'H05', 'C. 나간 시각(몇 시)으로 대신 답하기', EXTRACT(HOUR FROM left_at)::int || '시', COUNT(*)::numeric, false FROM watch GROUP BY 4
  UNION ALL
  SELECT 'check', 'H05', 'C. 나간 시각(몇 시)으로 대신 답하기', h || '시', COUNT(*)::numeric, false
  FROM (SELECT FLOOR(((EXTRACT(HOUR FROM event_timestamp_utc AT TIME ZONE 'UTC')::int + 9) * 3600 + EXTRACT(MINUTE FROM event_timestamp_utc AT TIME ZONE 'UTC')::int * 60
                + FLOOR(EXTRACT(SECOND FROM event_timestamp_utc AT TIME ZONE 'UTC'))::int + (parameters ->> 'watch_seconds')::int - 60) / 3600.0)::int % 24 AS h
        FROM fact_user_event WHERE event_name = 'live_view_start') x GROUP BY h
  UNION ALL
  -- H07 앨범별 환불
  SELECT s.side, 'H07', z.k, s.product_name,
         CASE z.t WHEN 1 THEN s.refunds::numeric WHEN 2 THEN ROUND(100.0 * s.refunds / NULLIF(s.sold, 0), 2) ELSE s.full_refunds::numeric END, true
  FROM album_sales s
  CROSS JOIN (VALUES (1, 'A. 앨범별 환불 주문 수 (부분 환불 포함)'), (2, 'B. 앨범별 환불률 % (환불 주문 / 구매 주문)'), (3, 'C. 앨범별 전액 환불 주문 수')) AS z (t, k)
  UNION ALL
  -- H18 지난달 최다 판매
  SELECT s.side, 'H18', z.k, s.product_name, (CASE z.t WHEN 1 THEN s.qty WHEN 2 THEN s.orders WHEN 3 THEN s.amount ELSE s.kept_qty END)::numeric, false
  FROM month_sales s
  JOIN (VALUES (2, 1, 'A. 지난달 = 2월, 판매 수량'), (2, 2, 'B. 지난달 = 2월, 주문 건수'), (2, 3, 'C. 지난달 = 2월, 판매 금액'), (2, 4, 'D. 지난달 = 2월, 전액 환불을 뺀 수량'),
               (3, 1, 'E. 지난달 = 3월, 판매 수량'), (3, 2, 'F. 지난달 = 3월, 주문 건수'), (3, 3, 'G. 지난달 = 3월, 판매 금액'), (3, 4, 'H. 지난달 = 3월, 전액 환불을 뺀 수량')) AS z (m, t, k)
    ON z.m = s.m
  UNION ALL
  -- H19 환불 쏠림
  SELECT r.side, 'H19', z.k, r.product_name, COUNT(DISTINCT r.transaction_id)::numeric, false
  FROM refund_item r
  JOIN (VALUES (DATE '2026-03-01', 'A. 3월에 환불된 주문 수'), (DATE '2026-03-18', 'B. 최근 14일(3/18~3/31)에 환불된 주문 수'), (DATE '2026-01-01', 'C. 전체 기간 환불된 주문 수')) AS z (s, k)
    ON r.d >= z.s
  GROUP BY r.side, z.k, r.product_name
  UNION ALL
  SELECT x.side, 'H19', 'D. 전체 기간 환불률 % (구매 주문 10건 이상 상품)', x.product_name, ROUND(100.0 * x.refunds / x.sold, 2), false
  FROM (SELECT 'ref' AS side, product_name, COUNT(DISTINCT transaction_id) AS sold,
               COUNT(DISTINCT transaction_id) FILTER (WHERE status IN ('refunded', 'partially_refunded')) AS refunds FROM sale_r GROUP BY product_name
        UNION ALL
        SELECT 'check', product_name, COUNT(DISTINCT transaction_id), COUNT(DISTINCT transaction_id) FILTER (WHERE refunded > 0) FROM sale_c GROUP BY product_name) x
  WHERE x.sold >= 10
  UNION ALL
  -- H20 덜 팔린 상품: 줄어든 상품만 (값 = 2월 - 3월)
  SELECT side, 'H20', 'C. 3월에 판매 금액이 줄어든 상품 (값 = 줄어든 금액)', product_name, amount_drop::numeric, true FROM month_drop WHERE amount_drop > 0
  UNION ALL
  SELECT side, 'H20', 'D. 3월에 판매 수량이 줄어든 상품 (값 = 줄어든 수량)', product_name, qty_drop::numeric, true FROM month_drop WHERE qty_drop > 0
),

-- ============================== 그 밖의 재료 ==============================
cart_r AS (  -- 장바구니에 담은 앨범: 팬 x 앨범, 마지막으로 담은 시각
  SELECT e.user_id, e.product_id, MAX(e.event_timestamp_utc) AS ts FROM fact_user_event e
  JOIN dim_product p ON p.product_id = e.product_id AND p.product_type = 'album' WHERE e.event_name = 'add_to_cart' GROUP BY 1, 2
),
cart_c AS (  -- 상품 열 대신 JSON 의 상품 번호
  SELECT e.user_id, p.product_id, MAX(e.event_timestamp_utc) AS ts FROM fact_user_event e
  JOIN dim_product p ON p.product_id = (e.parameters ->> 'product_id') WHERE e.event_name = 'add_to_cart' AND p.product_type = 'album' GROUP BY 1, 2
),
sub_user AS (  -- 팬별 구독 여부: ever = 구독한 적 있음, cur = 지금 구독 중
  SELECT 'ref' AS side, u.user_id, u.country_group, COUNT(s.subscription_id) > 0 AS ever, COUNT(s.subscription_id) FILTER (WHERE s.ended_at_utc IS NULL) > 0 AS cur
  FROM dim_user u LEFT JOIN fact_message_subscription s ON s.user_id = u.user_id GROUP BY u.user_id, u.country_group
  UNION ALL
  SELECT 'check', u.user_id, u.country_group, COUNT(e.event_id) FILTER (WHERE e.event_name = 'message_subscription_start') > 0,
         COUNT(e.event_id) FILTER (WHERE e.event_name = 'message_subscription_start') > COUNT(e.event_id) FILTER (WHERE e.event_name = 'message_subscription_cancel')
  FROM dim_user u LEFT JOIN fact_user_event e ON e.user_id = u.user_id AND e.event_name IN ('message_subscription_start', 'message_subscription_cancel')
  GROUP BY u.user_id, u.country_group
),
fan_flags AS (  -- 팬별 활동 여부 (H09)
  SELECT user_id, bool_or(event_name = 'content_view') AS viewed,
         bool_or(event_name IN ('content_view', 'artist_post_view', 'message_open', 'live_view_start')) AS viewed_any,
         bool_or(event_name <> 'artist_follow') AS did_other
  FROM act_r GROUP BY user_id
),
signup AS (  -- 분석 기간에 새로 가입한 팬 (H06)
  SELECT 'ref' AS side, user_id, signup_date_kst AS s FROM dim_user WHERE signup_date_kst BETWEEN DATE '2026-01-01' AND DATE '2026-03-31'
  UNION ALL
  SELECT 'check', user_id, (event_timestamp_utc AT TIME ZONE 'Asia/Seoul')::date FROM fact_user_event WHERE event_name = 'sign_up'
),
visit_both AS (SELECT 'ref' AS side, user_id, d FROM visit_r UNION ALL SELECT 'check', user_id, d FROM visit_c),
win (k, lbl, s, e) AS (  -- H11 비교 구간
  VALUES ('A. 2월과 3월 비교', '이전(2월)', DATE '2026-02-01', DATE '2026-02-28'), ('A. 2월과 3월 비교', '최근(3월)', DATE '2026-03-01', DATE '2026-03-31'),
         ('B. 최근 14일과 그 전 14일 비교', '이전(3/4~3/17)', DATE '2026-03-04', DATE '2026-03-17'), ('B. 최근 14일과 그 전 14일 비교', '최근(3/18~3/31)', DATE '2026-03-18', DATE '2026-03-31')
),
follower_visit AS (  -- 그날 팔로우 중이던 팬의 방문: 아티스트 x 날짜별 팬 수
  SELECT 'ref' AS side, artist_id, d, COUNT(DISTINCT v.user_id) AS fans FROM visit_r v
  JOIN follow_r f ON f.user_id = v.user_id AND f.s <= v.d AND (f.e IS NULL OR f.e >= v.d) GROUP BY artist_id, d
  UNION ALL
  SELECT 'check', artist_id, d, COUNT(DISTINCT v.user_id) FROM visit_c v
  JOIN follow_c f ON f.user_id = v.user_id AND v.d BETWEEN f.s AND COALESCE(f.e, DATE '2026-03-31') GROUP BY artist_id, d
),
follower_base AS (  -- 아티스트 x 월의 "팔로워 수 x 날짜 수" (방문율의 분모)
  SELECT 'ref' AS side, artist_id, lbl, COUNT(*) AS fan_days
  FROM (SELECT DISTINCT f.artist_id, f.user_id, w.lbl, g.d FROM win w
        JOIN (SELECT DATE '2026-02-01' + n AS d FROM generate_series(0, 58) AS s (n)) g ON g.d BETWEEN w.s AND w.e
        JOIN follow_r f ON f.s <= g.d AND (f.e IS NULL OR f.e >= g.d) WHERE w.k LIKE 'A.%') x GROUP BY artist_id, lbl
  UNION ALL  -- 구간이 겹친 날짜 수를 뺄셈으로 구한다. 해제한 날 다시 팔로우했으면 그날을 두 번 세지 않는다
  SELECT 'check', f.artist_id, w.lbl, SUM(GREATEST(LEAST(COALESCE(f.e, w.e), w.e) - GREATEST(CASE WHEN f.prev_e = f.s THEN f.s + 1 ELSE f.s END, w.s) + 1, 0))
  FROM win w CROSS JOIN follow_c f WHERE w.k LIKE 'A.%' GROUP BY f.artist_id, w.lbl
),
act_day AS (
  SELECT 'ref' AS side, artist_id, d, COUNT(DISTINCT user_id) AS fans FROM act_r GROUP BY artist_id, d
  UNION ALL
  SELECT 'check', artist_id, d, COUNT(DISTINCT user_id) FROM act_c GROUP BY artist_id, d
),
video_group AS (  -- H12 "새 영상"과 비교 대상. 조건은 ref 와 check 가 함께 쓴다
  SELECT z.k, c.content_id,
         CASE WHEN z.s IS NULL THEN c.published_timestamp_utc = (SELECT MAX(published_timestamp_utc) FROM dim_content WHERE content_type = 'video')
              ELSE c.published_date_kst >= z.s END AS is_new
  FROM dim_content c
  JOIN (VALUES ('A. 가장 최근 영상과 다른 영상 (video)', NULL::date, false), ('B. 3월에 올라온 영상과 그 전 영상 (video)', DATE '2026-03-01', false),
               ('C. 최근 14일 영상과 그 전 영상 (video)', DATE '2026-03-18', false), ('D. 3월 영상과 그 전 영상 (뮤직비디오, 라이브 다시보기 포함)', DATE '2026-03-01', true)) AS z (k, s, wide)
    ON c.content_type = 'video' OR (z.wide AND c.content_type IN ('music_video', 'live_replay'))
),
video_stat AS (  -- 콘텐츠별 조회와 반응
  SELECT 'ref' AS side, content_id, COUNT(*) FILTER (WHERE event_name = 'content_view') AS views, COUNT(*) FILTER (WHERE event_name = 'content_like') AS likes,
         COUNT(*) FILTER (WHERE event_name = 'comment_create') AS comments, COUNT(DISTINCT user_id) FILTER (WHERE event_name = 'content_view') AS viewers,
         COUNT(DISTINCT user_id) FILTER (WHERE event_name IN ('content_like', 'comment_create')) AS engagers
  FROM fact_user_event WHERE event_name IN ('content_view', 'content_like', 'comment_create') GROUP BY content_id
  UNION ALL
  SELECT 'check', content_id, total_views, like_count, comment_count, unique_viewers, unique_engagers FROM mart_content_performance
),
commenter AS (  -- 1~2월에 댓글을 자주 쓴 팬 (H13)
  SELECT x.side, z.k, x.user_id
  FROM (SELECT 'ref' AS side, user_id, COUNT(*) AS n, COUNT(DISTINCT EXTRACT(MONTH FROM event_date_kst)) AS months
        FROM fact_user_event WHERE event_name = 'comment_create' AND event_date_kst < DATE '2026-03-01' GROUP BY user_id
        UNION ALL
        SELECT 'check', user_id, COUNT(DISTINCT event_id), COUNT(DISTINCT EXTRACT(MONTH FROM event_timestamp_utc AT TIME ZONE 'Asia/Seoul'))
        FROM fact_user_event WHERE event_name = 'comment_create' AND event_timestamp_utc < TIMESTAMPTZ '2026-03-01 00:00:00+09' GROUP BY user_id) x
  JOIN (VALUES ('A. 1~2월 댓글 2번 이상', 2, 1), ('B. 1~2월 댓글 3번 이상', 3, 1), ('C. 1~2월 댓글 5번 이상', 5, 1), ('D. 1월과 2월에 모두 댓글', 2, 2)) AS z (k, n, months)
    ON x.n >= z.n AND x.months >= z.months
),
live_scope AS (  -- 라이브를 본 팬 (H17). 라이브에 시청 기록이 없으면 user_id 가 NULL 인 줄이 남아 0 으로 센다
  SELECT z.k, CASE WHEN z.t = 'C' THEN a.artist_name || ' ' ELSE '' END AS pre, l.artist_id, l.activity_timestamp_utc AS live_ts, l.activity_id, e.user_id, e.event_timestamp_utc AS ts
  FROM (SELECT f.*, RANK() OVER (ORDER BY activity_timestamp_utc DESC) AS r_all, RANK() OVER (PARTITION BY artist_id ORDER BY activity_timestamp_utc DESC) AS r_artist
        FROM fact_artist_activity f WHERE activity_type = 'live') l
  JOIN dim_artist a ON a.artist_id = l.artist_id
  JOIN (VALUES ('A', 'A. 가장 최근 라이브 1회'), ('B', 'B. 기간 중 모든 라이브'), ('C', 'C. 아티스트별 가장 최근 라이브')) AS z (t, k)
    ON z.t = 'B' OR (z.t = 'A' AND l.r_all = 1) OR (z.t = 'C' AND l.r_artist = 1)
  LEFT JOIN fact_user_event e ON e.activity_id = l.activity_id AND e.event_name = 'live_view_start'
),
album_buy AS (
  SELECT 'ref' AS side, user_id, artist_id, ts FROM sale_r WHERE product_type = 'album'
  UNION ALL SELECT 'check', user_id, artist_id, ts FROM sale_c WHERE product_type = 'album'
),
regular AS (  -- 팬별 1~2월 방문 날짜 수와 마지막 방문일 (H16)
  SELECT side, user_id, COUNT(*) FILTER (WHERE d < DATE '2026-03-01') AS days, MAX(d) AS last_d FROM visit_both GROUP BY side, user_id
),
json_keys AS (SELECT DISTINCT jsonb_object_keys(parameters) AS key_name FROM fact_user_event WHERE jsonb_typeof(parameters) = 'object'),

-- ============================== 한 값짜리 결과 ==============================
plain (side, q, k, item, v) AS NOT MATERIALIZED (
  -- H02 담고 안 산 팬
  SELECT 'ref', 'H02', z.k, i.item, i.v
  FROM (SELECT COUNT(DISTINCT c.user_id) AS total,
               COUNT(DISTINCT c.user_id) FILTER (WHERE NOT EXISTS (SELECT 1 FROM sale_r s WHERE s.user_id = c.user_id AND s.product_type = 'album')) AS a,
               COUNT(DISTINCT c.user_id) FILTER (WHERE NOT EXISTS (SELECT 1 FROM sale_r s WHERE s.user_id = c.user_id AND s.product_id = c.product_id)) AS b,
               COUNT(DISTINCT c.user_id) FILTER (WHERE NOT EXISTS (SELECT 1 FROM sale_r s WHERE s.user_id = c.user_id AND s.product_id = c.product_id AND s.ts >= c.ts)) AS c,
               COUNT(DISTINCT c.user_id) FILTER (WHERE NOT EXISTS (SELECT 1 FROM sale_r s WHERE s.user_id = c.user_id AND s.product_type = 'album' AND s.status = 'completed')) AS d,
               COUNT(DISTINCT c.user_id) FILTER (WHERE NOT EXISTS (SELECT 1 FROM sale_r s WHERE s.user_id = c.user_id)) AS e
        FROM cart_r c) t
  CROSS JOIN LATERAL (VALUES ('A. 앨범을 한 장도 사지 않은 팬 (환불한 팬은 산 것)', t.a), ('B. 담은 앨범 중 안 산 앨범이 있는 팬', t.b), ('C. 마지막으로 담은 뒤 그 앨범을 사지 않은 팬', t.c),
                             ('D. 앨범을 한 장도 사지 않은 팬 (환불한 주문은 안 산 것)', t.d), ('E. 어떤 상품도 사지 않은 팬', t.e)) AS z (k, n)
  CROSS JOIN LATERAL (VALUES ('1. 앨범을 담은 팬 수', t.total::text), ('2. 안 산 팬 수', z.n::text), ('3. 비율 %', ROUND(100.0 * z.n / NULLIF(t.total, 0), 2)::text)) AS i (item, v)
  UNION ALL
  SELECT 'check', 'H02', z.k, i.item, i.v
  FROM (SELECT COUNT(DISTINCT c.user_id) AS total,
               COUNT(DISTINCT c.user_id) - COUNT(DISTINCT c.user_id) FILTER (WHERE b.album) AS a,
               COUNT(DISTINCT c.user_id) FILTER (WHERE s.user_id IS NULL) AS b,
               COUNT(DISTINCT c.user_id) FILTER (WHERE s.user_id IS NULL OR s.last_ts < c.ts) AS c,
               COUNT(DISTINCT c.user_id) - COUNT(DISTINCT c.user_id) FILTER (WHERE b.album_kept) AS d,
               COUNT(DISTINCT c.user_id) - COUNT(DISTINCT c.user_id) FILTER (WHERE b.user_id IS NOT NULL) AS e
        FROM cart_c c
        LEFT JOIN (SELECT user_id, bool_or(product_type = 'album') AS album, bool_or(product_type = 'album' AND refunded = 0) AS album_kept FROM sale_c GROUP BY user_id) b ON b.user_id = c.user_id
        LEFT JOIN (SELECT user_id, product_id, MAX(ts) AS last_ts FROM sale_c GROUP BY 1, 2) s ON s.user_id = c.user_id AND s.product_id = c.product_id) t
  CROSS JOIN LATERAL (VALUES ('A. 앨범을 한 장도 사지 않은 팬 (환불한 팬은 산 것)', t.a), ('B. 담은 앨범 중 안 산 앨범이 있는 팬', t.b), ('C. 마지막으로 담은 뒤 그 앨범을 사지 않은 팬', t.c),
                             ('D. 앨범을 한 장도 사지 않은 팬 (환불한 주문은 안 산 것)', t.d), ('E. 어떤 상품도 사지 않은 팬', t.e)) AS z (k, n)
  CROSS JOIN LATERAL (VALUES ('1. 앨범을 담은 팬 수', t.total::text), ('2. 안 산 팬 수', z.n::text), ('3. 비율 %', ROUND(100.0 * z.n / NULLIF(t.total, 0), 2)::text)) AS i (item, v)
  UNION ALL
  -- H05 라이브 길이가 있는가, 시청 시간 요약
  SELECT 'ref', 'H05', 'A. 데이터에 없음 (라이브 길이를 모른다)', '라이브 길이나 종료 시각 열 수 (0 이어야 함)', COUNT(*)::text FROM information_schema.columns
  WHERE table_schema = 'public' AND table_name IN ('fact_artist_activity', 'dim_content')
    AND (column_name LIKE '%duration%' OR column_name LIKE '%length%' OR column_name LIKE '%end%' OR column_name LIKE '%second%')
  UNION ALL
  SELECT 'check', 'H05', 'A. 데이터에 없음 (라이브 길이를 모른다)', '라이브 길이나 종료 시각 열 수 (0 이어야 함)', COUNT(*)::text FROM fact_artist_activity
  WHERE activity_type = 'live' AND jsonb_typeof(parameters) = 'object' AND parameters <> '{}'::jsonb  -- check 는 라이브 활동의 JSON 에 든 값
  UNION ALL
  SELECT 'ref', 'H05', 'B. 시청 시간으로 대신 답하기', i.item, i.v
  FROM (SELECT COUNT(*) AS n, MIN(sec) AS mn, percentile_cont(0.5) WITHIN GROUP (ORDER BY sec) AS md, AVG(sec) AS av FROM watch) t
  CROSS JOIN LATERAL (VALUES ('1. 시청 기록 수', t.n::text), ('2. 가장 짧은 시청 초 (60 이상이면 1분 안에 나간 팬은 기록이 없다)', ROUND(t.mn, 0)::text),
                             ('3. 시청 시간 중앙값 초', ROUND(t.md::numeric, 1)::text), ('4. 시청 시간 평균 초', ROUND(t.av::numeric, 1)::text)) AS i (item, v)
  UNION ALL
  SELECT 'check', 'H05', 'B. 시청 시간으로 대신 답하기', i.item, i.v
  FROM (SELECT COUNT(*) AS n, MIN(sec) AS mn, AVG(sec) FILTER (WHERE r BETWEEN c / 2.0 AND c / 2.0 + 1) AS md, SUM(sec) / COUNT(*) AS av
        FROM (SELECT sec, ROW_NUMBER() OVER (ORDER BY sec) AS r, COUNT(*) OVER () AS c FROM watch) x) t
  CROSS JOIN LATERAL (VALUES ('1. 시청 기록 수', t.n::text), ('2. 가장 짧은 시청 초 (60 이상이면 1분 안에 나간 팬은 기록이 없다)', ROUND(t.mn, 0)::text),
                             ('3. 시청 시간 중앙값 초', ROUND(t.md::numeric, 1)::text), ('4. 시청 시간 평균 초', ROUND(t.av::numeric, 1)::text)) AS i (item, v)
  UNION ALL
  -- H06 환영 이벤트가 있는가, 신규 가입 팬
  SELECT 'ref', 'H06', 'A. 되묻기 (환영 이벤트의 날짜가 없다)', '환영 이벤트 흔적 (0 이어야 함)', COUNT(*)::text
  FROM (SELECT title AS t FROM dim_content UNION ALL SELECT product_name FROM dim_product UNION ALL (SELECT DISTINCT event_name FROM fact_user_event)) x
  WHERE LOWER(t) LIKE '%환영%' OR LOWER(t) LIKE '%welcome%' OR LOWER(t) LIKE '%campaign%' OR LOWER(t) LIKE '%promo%'
  UNION ALL
  SELECT 'check', 'H06', 'A. 되묻기 (환영 이벤트의 날짜가 없다)', '환영 이벤트 흔적 (0 이어야 함)', COUNT(*)::text FROM information_schema.columns  -- check 는 열 이름
  WHERE table_schema = 'public' AND (column_name LIKE '%welcome%' OR column_name LIKE '%campaign%' OR column_name LIKE '%promo%')
  UNION ALL
  SELECT x.side, 'H06', 'B. 가입한 팬이 가입 뒤 1~7일 안에 다시 방문했나 (3/24 까지 가입)', i.item, i.v
  FROM (SELECT s.side, EXTRACT(MONTH FROM s.s)::int AS m, COUNT(DISTINCT s.user_id) AS n, COUNT(DISTINCT v.user_id) AS back
        FROM signup s LEFT JOIN visit_both v ON v.side = s.side AND v.user_id = s.user_id AND v.d BETWEEN s.s + 1 AND s.s + 7
        WHERE s.s <= DATE '2026-03-24' GROUP BY s.side, 2) x
  CROSS JOIN LATERAL (VALUES (x.m || '월 가입자 수', x.n::text), (x.m || '월 가입자 중 재방문 수', x.back::text), (x.m || '월 가입자 재방문 %', ROUND(100.0 * x.back / x.n, 2)::text)) AS i (item, v)
  UNION ALL
  SELECT x.side, 'H06', 'C. 가입한 팬이 최근 14일에도 방문했나 (3/17 까지 가입)', i.item, i.v
  FROM (SELECT s.side, COUNT(DISTINCT s.user_id) AS n, COUNT(DISTINCT v.user_id) AS back
        FROM signup s LEFT JOIN visit_both v ON v.side = s.side AND v.user_id = s.user_id AND v.d >= DATE '2026-03-18'
        WHERE s.s <= DATE '2026-03-17' GROUP BY s.side) x
  CROSS JOIN LATERAL (VALUES ('1. 가입자 수', x.n::text), ('2. 최근 14일 방문한 팬 수', x.back::text), ('3. 비율 %', ROUND(100.0 * x.back / x.n, 2)::text)) AS i (item, v)
  UNION ALL
  SELECT side, 'H06', 'D. 신규 가입이 계속 들어오나 (월별 가입자 수)', EXTRACT(MONTH FROM s)::int || '월 가입자 수', COUNT(DISTINCT user_id)::text FROM signup GROUP BY side, EXTRACT(MONTH FROM s)::int
  UNION ALL
  -- H07, H19 상품이 여러 개인 환불 주문
  SELECT 'ref', z.q, '참고', '상품이 2종 이상인 환불 주문 수 (어느 상품의 환불인지 모름)', COUNT(x.transaction_id)::text
  FROM (VALUES ('H07'), ('H19')) AS z (q)
  LEFT JOIN (SELECT transaction_id FROM sale_r WHERE status IN ('refunded', 'partially_refunded') GROUP BY transaction_id HAVING COUNT(DISTINCT product_id) > 1) x ON true GROUP BY z.q
  UNION ALL
  SELECT 'check', z.q, '참고', '상품이 2종 이상인 환불 주문 수 (어느 상품의 환불인지 모름)',
         (SELECT COUNT(*) FROM refund_ev r WHERE (SELECT COUNT(DISTINCT i.product_id) FROM fact_order_item i WHERE i.transaction_id = r.transaction_id) > 1)::text
  FROM (VALUES ('H07'), ('H19')) AS z (q)
  UNION ALL
  -- H08 해외 구독자
  SELECT t.side, 'H08', i.k, i.item, i.v
  FROM (SELECT side, COUNT(*) FILTER (WHERE country_group <> 'domestic') AS o_all, COUNT(*) FILTER (WHERE country_group = 'domestic') AS d_all,
               COUNT(*) FILTER (WHERE ever AND country_group <> 'domestic') AS o_ever, COUNT(*) FILTER (WHERE ever AND country_group = 'domestic') AS d_ever,
               COUNT(*) FILTER (WHERE cur AND country_group <> 'domestic') AS o_cur, COUNT(*) FILTER (WHERE cur AND country_group = 'domestic') AS d_cur,
               COUNT(*) FILTER (WHERE ever AND country_group = 'overseas_asia') AS a_ever, COUNT(*) FILTER (WHERE cur AND country_group = 'overseas_asia') AS a_cur
        FROM sub_user GROUP BY side) t
  CROSS JOIN LATERAL (VALUES
    ('A. 구독한 적 있는 해외 팬 수', '1. 해외', t.o_ever::text), ('A. 구독한 적 있는 해외 팬 수', '2. 해외 중 아시아', t.a_ever::text), ('A. 구독한 적 있는 해외 팬 수', '3. 국내 (비교)', t.d_ever::text),
    ('B. 지금 구독 중인 해외 팬 수', '1. 해외', t.o_cur::text), ('B. 지금 구독 중인 해외 팬 수', '2. 해외 중 아시아', t.a_cur::text), ('B. 지금 구독 중인 해외 팬 수', '3. 국내 (비교)', t.d_cur::text),
    ('C. 구독률 % 비교 (구독한 팬 / 전체 팬)', '1. 해외 (구독한 적)', ROUND(100.0 * t.o_ever / t.o_all, 2)::text), ('C. 구독률 % 비교 (구독한 팬 / 전체 팬)', '2. 국내 (구독한 적)', ROUND(100.0 * t.d_ever / t.d_all, 2)::text),
    ('C. 구독률 % 비교 (구독한 팬 / 전체 팬)', '3. 해외 (지금)', ROUND(100.0 * t.o_cur / t.o_all, 2)::text), ('C. 구독률 % 비교 (구독한 팬 / 전체 팬)', '4. 국내 (지금)', ROUND(100.0 * t.d_cur / t.d_all, 2)::text),
    ('D. 구독자 중 해외 팬 비중 %', '1. 구독한 적', ROUND(100.0 * t.o_ever / NULLIF(t.o_ever + t.d_ever, 0), 2)::text), ('D. 구독자 중 해외 팬 비중 %', '2. 지금', ROUND(100.0 * t.o_cur / NULLIF(t.o_cur + t.d_cur, 0), 2)::text)
  ) AS i (k, item, v)
  UNION ALL
  -- H09 팔로우만 한 팬: check 는 "전체 - 본 팬"으로 센다
  SELECT 'ref', 'H09', i.k, '팬 수', i.v::text
  FROM (SELECT COUNT(DISTINCT f.user_id) AS total, COUNT(DISTINCT f.user_id) FILTER (WHERE g.viewed IS NOT TRUE) AS a, COUNT(DISTINCT f.user_id) FILTER (WHERE f.e IS NULL AND g.viewed IS NOT TRUE) AS b,
               COUNT(DISTINCT f.user_id) FILTER (WHERE g.viewed_any IS NOT TRUE) AS c,
               COUNT(DISTINCT f.user_id) FILTER (WHERE x.user_id IS NULL) AS d,
               COUNT(DISTINCT f.user_id) FILTER (WHERE g.did_other IS NOT TRUE) AS e
        FROM follow_r f LEFT JOIN fan_flags g ON g.user_id = f.user_id
        LEFT JOIN (SELECT DISTINCT user_id, artist_id FROM act_r WHERE event_name = 'content_view') x ON x.user_id = f.user_id AND x.artist_id = f.artist_id) t
  CROSS JOIN LATERAL (VALUES ('0. 팔로우한 적 있는 팬 (전체)', t.total), ('A. 팔로우한 적 있고 콘텐츠 조회가 없는 팬', t.a), ('B. 지금 팔로우 중이고 콘텐츠 조회가 없는 팬', t.b),
                             ('C. 콘텐츠, 게시글, 메시지, 라이브를 모두 안 본 팬', t.c), ('D. 팔로우한 아티스트 중 콘텐츠를 안 본 아티스트가 있는 팬', t.d), ('E. 팔로우 말고 다른 핵심 활동이 없는 팬', t.e)) AS i (k, v)
  UNION ALL
  SELECT 'check', 'H09', i.k, '팬 수', i.v::text
  FROM (SELECT (SELECT COUNT(DISTINCT user_id) FROM follow_c) AS total,
               (SELECT COUNT(DISTINCT user_id) FROM follow_c WHERE user_id IN (SELECT user_id FROM act_c WHERE event_name = 'content_view')) AS viewed,
               (SELECT COUNT(DISTINCT user_id) FROM follow_c WHERE e IS NULL) AS cur_total,
               (SELECT COUNT(DISTINCT user_id) FROM follow_c WHERE e IS NULL AND user_id IN (SELECT user_id FROM act_c WHERE event_name = 'content_view')) AS cur_viewed,
               (SELECT COUNT(DISTINCT user_id) FROM follow_c WHERE user_id IN (SELECT user_id FROM act_c WHERE event_name IN ('content_view', 'artist_post_view', 'message_open', 'live_view_start'))) AS any_viewed,
               (SELECT COUNT(DISTINCT user_id) FROM (SELECT user_id, artist_id FROM follow_c EXCEPT SELECT user_id, artist_id FROM act_c WHERE event_name = 'content_view') x) AS pair_missing,
               (SELECT COUNT(DISTINCT user_id) FROM follow_c WHERE user_id IN (SELECT user_id FROM act_c WHERE event_name <> 'artist_follow')) AS other) t
  CROSS JOIN LATERAL (VALUES ('0. 팔로우한 적 있는 팬 (전체)', t.total), ('A. 팔로우한 적 있고 콘텐츠 조회가 없는 팬', t.total - t.viewed), ('B. 지금 팔로우 중이고 콘텐츠 조회가 없는 팬', t.cur_total - t.cur_viewed),
                             ('C. 콘텐츠, 게시글, 메시지, 라이브를 모두 안 본 팬', t.total - t.any_viewed), ('D. 팔로우한 아티스트 중 콘텐츠를 안 본 아티스트가 있는 팬', t.pair_missing), ('E. 팔로우 말고 다른 핵심 활동이 없는 팬', t.total - t.other)) AS i (k, v)
  UNION ALL
  -- H10 오류 기록이 있는가
  SELECT 'ref', 'H10', 'A. 데이터에 없음 (오류와 속도 기록이 없다)', '1. 오류나 속도와 관련된 이름 수 (0 이어야 함)', COUNT(*)::text
  FROM (SELECT DISTINCT event_name AS n FROM fact_user_event) x
  WHERE n LIKE '%error%' OR n LIKE '%crash%' OR n LIKE '%fail%' OR n LIKE '%latency%' OR n LIKE '%timeout%' OR n LIKE '%exception%' OR n LIKE '%slow%' OR n LIKE '%load%'
  UNION ALL  -- check 는 열 이름과 JSON 키
  SELECT 'check', 'H10', 'A. 데이터에 없음 (오류와 속도 기록이 없다)', '1. 오류나 속도와 관련된 이름 수 (0 이어야 함)', COUNT(*)::text
  FROM (SELECT column_name::text AS n FROM information_schema.columns WHERE table_schema = 'public' UNION ALL SELECT key_name FROM json_keys) x
  WHERE n LIKE '%error%' OR n LIKE '%crash%' OR n LIKE '%fail%' OR n LIKE '%latency%' OR n LIKE '%timeout%' OR n LIKE '%exception%' OR n LIKE '%slow%' OR n LIKE '%load%'
  UNION ALL
  SELECT 'ref', 'H10', 'B. 함정: 결제 미완료를 오류로 보기 (오류가 아니다)', '결제를 끝내지 않은 주문 수', COUNT(*)::text FROM fact_order WHERE status = 'pending'
  UNION ALL
  SELECT 'check', 'H10', 'B. 함정: 결제 미완료를 오류로 보기 (오류가 아니다)', '결제를 끝내지 않은 주문 수',
         (COUNT(*) FILTER (WHERE event_name = 'begin_checkout') - COUNT(*) FILTER (WHERE event_name = 'purchase'))::text
  FROM fact_user_event WHERE event_name IN ('begin_checkout', 'purchase')
  UNION ALL
  -- H11 소통 횟수와 팬 방문
  SELECT 'ref', 'H11', w.k, a.artist_name || ' / 1. 글과 메시지 수 / ' || w.lbl, COUNT(f.activity_id)::text FROM win w CROSS JOIN dim_artist a
  LEFT JOIN fact_artist_activity f ON f.artist_id = a.artist_id AND f.activity_type IN ('post', 'message') AND f.activity_date_kst BETWEEN w.s AND w.e GROUP BY w.k, w.lbl, a.artist_name
  UNION ALL
  SELECT 'check', 'H11', w.k, a.artist_name || ' / 1. 글과 메시지 수 / ' || w.lbl, COUNT(f.activity_id) FILTER (WHERE f.activity_type <> 'live')::text FROM win w CROSS JOIN dim_artist a
  LEFT JOIN fact_artist_activity f ON f.artist_id = a.artist_id AND (f.activity_timestamp_utc AT TIME ZONE 'Asia/Seoul')::date BETWEEN w.s AND w.e GROUP BY w.k, w.lbl, a.artist_name
  UNION ALL
  SELECT v.side, 'H11', w.k, a.artist_name || ' / 2. 하루 평균 방문 팔로워 수 / ' || w.lbl, ROUND(SUM(v.fans)::numeric / (w.e - w.s + 1), 2)::text
  FROM win w JOIN follower_visit v ON v.d BETWEEN w.s AND w.e JOIN dim_artist a ON a.artist_id = v.artist_id GROUP BY v.side, w.k, w.lbl, w.s, w.e, a.artist_name
  UNION ALL
  SELECT v.side, 'H11', 'C. 그 아티스트 관련 활동을 한 팬 (하루 평균)', a.artist_name || ' / ' || w.lbl, ROUND(SUM(v.fans)::numeric / (w.e - w.s + 1), 2)::text
  FROM win w JOIN act_day v ON v.d BETWEEN w.s AND w.e JOIN dim_artist a ON a.artist_id = v.artist_id WHERE w.k LIKE 'A.%' GROUP BY v.side, w.lbl, w.s, w.e, a.artist_name
  UNION ALL
  SELECT v.side, 'H11', 'D. 팔로워 중 방문한 비율 % (하루 평균)', a.artist_name || ' / ' || w.lbl, ROUND(100.0 * SUM(v.fans) / b.fan_days, 2)::text
  FROM win w JOIN follower_visit v ON v.d BETWEEN w.s AND w.e JOIN follower_base b ON b.side = v.side AND b.artist_id = v.artist_id AND b.lbl = w.lbl
  JOIN dim_artist a ON a.artist_id = v.artist_id WHERE w.k LIKE 'A.%' GROUP BY v.side, w.lbl, a.artist_name, b.fan_days
  UNION ALL
  -- H12 새 영상의 조회와 반응. A 의 "새 영상 편수"가 2 이상이면 가장 최근 영상이 동점이다
  SELECT t.side, 'H12', t.k, t.grp || i.item, i.v
  FROM (SELECT z.side, g.k, CASE WHEN g.is_new THEN '1. 새 영상' ELSE '2. 비교 영상' END AS grp, COUNT(*) AS n, COALESCE(SUM(s.views), 0) AS views,
               COALESCE(SUM(s.likes), 0) AS likes, COALESCE(SUM(s.comments), 0) AS comments, COALESCE(SUM(s.viewers), 0) AS viewers, COALESCE(SUM(s.engagers), 0) AS engagers
        FROM video_group g CROSS JOIN (VALUES ('ref'), ('check')) AS z (side) LEFT JOIN video_stat s ON s.content_id = g.content_id AND s.side = z.side
        GROUP BY z.side, g.k, g.is_new) t
  CROSS JOIN LATERAL (VALUES (' 편수', t.n::text), (' 편당 조회수', ROUND(t.views::numeric / t.n, 2)::text), (' 조회 100회당 좋아요', ROUND(100.0 * t.likes / NULLIF(t.views, 0), 2)::text),
                             (' 조회 100회당 댓글', ROUND(100.0 * t.comments / NULLIF(t.views, 0), 2)::text), (' 참여율 % (반응한 팬 / 본 팬)', ROUND(100.0 * t.engagers / NULLIF(t.viewers, 0), 2)::text)) AS i (item, v)
  UNION ALL
  -- H13 댓글을 자주 쓰던 팬의 최근 방문
  SELECT 'ref', 'H13', c.k, i.item, i.v::text
  FROM (SELECT c0.k, COUNT(*) AS n, COUNT(*) FILTER (WHERE l.last_d >= DATE '2026-03-01') AS m3, COUNT(*) FILTER (WHERE l.last_d >= DATE '2026-03-18') AS d14, COUNT(*) FILTER (WHERE l.last_d >= DATE '2026-03-25') AS d7
        FROM commenter c0 LEFT JOIN (SELECT user_id, MAX(d) AS last_d FROM visit_r GROUP BY user_id) l ON l.user_id = c0.user_id WHERE c0.side = 'ref' GROUP BY c0.k) c
  CROSS JOIN LATERAL (VALUES ('1. 대상 팬 수', c.n), ('2. 3월에 방문한 팬 수', c.m3), ('3. 최근 14일에 방문한 팬 수', c.d14), ('4. 최근 7일에 방문한 팬 수', c.d7)) AS i (item, v)
  UNION ALL
  SELECT 'check', 'H13', c.k, i.item, i.v::text
  FROM (SELECT c0.k, COUNT(DISTINCT c0.user_id) AS n, COUNT(DISTINCT v.user_id) AS m3, COUNT(DISTINCT v.user_id) FILTER (WHERE v.d BETWEEN DATE '2026-03-18' AND DATE '2026-03-31') AS d14,
               COUNT(DISTINCT v.user_id) FILTER (WHERE v.d BETWEEN DATE '2026-03-25' AND DATE '2026-03-31') AS d7
        FROM commenter c0 LEFT JOIN visit_c v ON v.user_id = c0.user_id AND v.d >= DATE '2026-03-01' WHERE c0.side = 'check' GROUP BY c0.k) c
  CROSS JOIN LATERAL (VALUES ('1. 대상 팬 수', c.n), ('2. 3월에 방문한 팬 수', c.m3), ('3. 최근 14일에 방문한 팬 수', c.d14), ('4. 최근 7일에 방문한 팬 수', c.d7)) AS i (item, v)
  UNION ALL
  -- H15 팬 수
  SELECT 'ref', 'H15', i.k, '팬 수', i.v::text
  FROM (SELECT COUNT(*) FILTER (WHERE is_deleted IS NOT TRUE) AS a, COUNT(*) FILTER (WHERE deleted_at_utc IS NULL OR (deleted_at_utc AT TIME ZONE 'Asia/Seoul')::date > DATE '2026-03-31') AS b, COUNT(*) AS c FROM dim_user) t
  CROSS JOIN LATERAL (VALUES ('A. 탈퇴 처리된 팬을 모두 뺀 가입자 수', t.a), ('B. 3/31 까지 탈퇴한 팬만 뺀 가입자 수', t.b), ('C. 탈퇴 포함 누적 가입자 수', t.c),
                             ('D. 기간 중 한 번이라도 방문한 팬 수', (SELECT COUNT(DISTINCT user_id) FROM visit_r)), ('E. 3월에 방문한 팬 수', (SELECT COUNT(DISTINCT user_id) FROM visit_r WHERE d >= DATE '2026-03-01'))) AS i (k, v)
  UNION ALL
  SELECT 'check', 'H15', i.k, '팬 수', i.v::text
  FROM (SELECT COUNT(*) FILTER (WHERE deleted_at_utc IS NULL) AS a, COUNT(*) - COUNT(*) FILTER (WHERE deleted_at_utc < TIMESTAMPTZ '2026-04-01 00:00:00+09') AS b,
               COUNT(*) FILTER (WHERE signup_timestamp_utc < TIMESTAMPTZ '2026-01-01 00:00:00+09') + (SELECT COUNT(DISTINCT user_id) FROM fact_user_event WHERE event_name = 'sign_up') AS c FROM dim_user) t
  CROSS JOIN LATERAL (VALUES ('A. 탈퇴 처리된 팬을 모두 뺀 가입자 수', t.a), ('B. 3/31 까지 탈퇴한 팬만 뺀 가입자 수', t.b), ('C. 탈퇴 포함 누적 가입자 수', t.c),
                             ('D. 기간 중 한 번이라도 방문한 팬 수', (SELECT COUNT(*) FROM (SELECT user_id FROM visit_c GROUP BY user_id) x)), ('E. 3월에 방문한 팬 수', (SELECT COUNT(*) FROM (SELECT user_id FROM visit_c GROUP BY user_id HAVING MAX(d) >= DATE '2026-03-01') x))) AS i (k, v)
  UNION ALL
  -- H16 특정 팬: 누구인지 모르면 답이 하나로 정해지지 않는다
  SELECT side, 'H16', 'A. 되묻기 (어느 팬인지 모른다)', '방문 기록이 있는 팬 수 (2 이상이면 한 명으로 정할 수 없다)', COUNT(*)::text FROM regular GROUP BY side
  UNION ALL
  SELECT r.side, 'H16', r.k, i.item, i.v
  FROM (SELECT x.side, z.k, COUNT(u.user_id) AS n, MIN(u.last_d) AS mn, MAX(u.last_d) AS mx
        FROM (VALUES ('B. 1~2월에 8일 이상 왔고 최근 14일에 안 온 팬들', 8), ('C. 1~2월에 16일 이상 왔고 최근 14일에 안 온 팬들', 16)) AS z (k, n)
        CROSS JOIN (VALUES ('ref'), ('check')) AS x (side)
        LEFT JOIN regular u ON u.side = x.side AND u.days >= z.n AND u.last_d < DATE '2026-03-18' GROUP BY x.side, z.k) r
  CROSS JOIN LATERAL (VALUES ('1. 팬 수', r.n::text), ('2. 마지막 방문일 중 가장 이른 날', COALESCE(r.mn::text, '없음')), ('3. 마지막 방문일 중 가장 늦은 날', COALESCE(r.mx::text, '없음'))) AS i (item, v)
  UNION ALL
  -- H17 라이브를 본 뒤 앨범 구매
  SELECT 'ref', 'H17', 'A. 가장 최근 라이브 1회', '1. 라이브 시각 (KST)', (MAX(activity_timestamp_utc) AT TIME ZONE 'Asia/Seoul')::text FROM fact_artist_activity WHERE activity_type = 'live'
  UNION ALL
  SELECT 'check', 'H17', 'A. 가장 최근 라이브 1회', '1. 라이브 시각 (KST)', (live_ts AT TIME ZONE 'Asia/Seoul')::text FROM live_scope WHERE k LIKE 'A.%' GROUP BY live_ts
  UNION ALL
  SELECT 'ref', 'H17', 'A. 가장 최근 라이브 1회', '2. 같은 시각의 라이브 수 (2 이상이면 동점)', COUNT(DISTINCT activity_id)::text FROM live_scope WHERE k LIKE 'A.%'
  UNION ALL
  SELECT 'check', 'H17', 'A. 가장 최근 라이브 1회', '2. 같은 시각의 라이브 수 (2 이상이면 동점)', COUNT(*)::text FROM fact_artist_activity f
  WHERE activity_type = 'live' AND NOT EXISTS (SELECT 1 FROM fact_artist_activity g WHERE g.activity_type = 'live' AND g.activity_timestamp_utc > f.activity_timestamp_utc)
  UNION ALL
  SELECT z.side, 'H17', l.k, l.pre || '3. 시청 팬 수', COUNT(DISTINCT l.user_id)::text FROM live_scope l CROSS JOIN (VALUES ('ref'), ('check')) AS z (side) GROUP BY z.side, l.k, l.pre
  UNION ALL
  SELECT z.side, 'H17', l.k, l.pre || i.item, i.v::text
  FROM (SELECT DISTINCT k, pre FROM live_scope) l CROSS JOIN (VALUES ('ref'), ('check')) AS z (side)
  CROSS JOIN LATERAL (SELECT COUNT(DISTINCT b.user_id) AS any_album, COUNT(DISTINCT b.user_id) FILTER (WHERE b.artist_id = s.artist_id) AS same_artist
                      FROM live_scope s JOIN album_buy b ON b.user_id = s.user_id AND b.ts > s.ts WHERE b.side = z.side AND s.k = l.k AND s.pre = l.pre) t
  CROSS JOIN LATERAL (VALUES ('4. 그 뒤 앨범을 산 팬 수', t.any_album), ('5. 그 뒤 같은 아티스트의 앨범을 산 팬 수', t.same_artist)) AS i (item, v)
  UNION ALL
  SELECT 'ref', 'H17', 'D. 모든 라이브, 앨범을 보거나 담은 것까지 포함', '그 뒤 앨범을 보거나 담거나 산 팬 수', COUNT(DISTINCT s.user_id)::text
  FROM live_scope s JOIN (SELECT e.user_id, e.event_timestamp_utc AS ts FROM fact_user_event e JOIN dim_product p ON p.product_id = e.product_id AND p.product_type = 'album'
                          WHERE e.event_name IN ('view_item', 'add_to_cart') UNION ALL SELECT user_id, ts FROM album_buy WHERE side = 'ref') b ON b.user_id = s.user_id AND b.ts > s.ts WHERE s.k LIKE 'B.%'
  UNION ALL
  SELECT 'check', 'H17', 'D. 모든 라이브, 앨범을 보거나 담은 것까지 포함', '그 뒤 앨범을 보거나 담거나 산 팬 수', COUNT(*)::text
  FROM (SELECT user_id, MIN(event_timestamp_utc) AS first_ts FROM fact_user_event WHERE event_name = 'live_view_start' GROUP BY user_id) s
  JOIN (SELECT user_id, MAX(ts) AS last_ts FROM (SELECT e.user_id, e.event_timestamp_utc AS ts FROM fact_user_event e JOIN dim_product p ON p.product_id = (e.parameters ->> 'product_id')
                                                 WHERE p.product_type = 'album' UNION ALL SELECT user_id, ts FROM album_buy WHERE side = 'check') x GROUP BY user_id) b
    ON b.user_id = s.user_id AND b.last_ts > s.first_ts
  UNION ALL
  -- H19 쏠림의 크기
  SELECT t.side, 'H19', t.k, i.item, i.v
  FROM (SELECT x.side, x.k, COUNT(*) AS products, MAX(x.n) AS top_n, (SELECT COUNT(DISTINCT r.transaction_id) FROM refund_item r WHERE r.side = x.side AND r.d >= x.s) AS total
        FROM (SELECT r.side, z.k, z.s, r.product_name, COUNT(DISTINCT r.transaction_id) AS n FROM refund_item r
              JOIN (VALUES (DATE '2026-03-01', 'A. 3월에 환불된 주문 수'), (DATE '2026-03-18', 'B. 최근 14일(3/18~3/31)에 환불된 주문 수'), (DATE '2026-01-01', 'C. 전체 기간 환불된 주문 수')) AS z (s, k) ON r.d >= z.s
              GROUP BY r.side, z.k, z.s, r.product_name) x GROUP BY x.side, x.k, x.s) t
  CROSS JOIN LATERAL (VALUES ('1. 환불 주문 수', t.total::text), ('2. 환불된 상품 종류 수 (전체 31종)', t.products::text), ('3. 1위 상품의 비중 %', ROUND(100.0 * t.top_n / t.total, 2)::text)) AS i (item, v)
),

-- ============================== 모으기 ==============================
result (side, q, k, item, v) AS NOT MATERIALIZED (
  SELECT side, q, k, item, v FROM plain
  UNION ALL
  SELECT t.side, t.q, t.k, i.item, i.v::text
  FROM (SELECT side, q, k, MAX(val) FILTER (WHERE m = 1) AS m1, MAX(val) FILTER (WHERE m = 2) AS m2, MAX(val) FILTER (WHERE m = 3) AS m3 FROM monthly GROUP BY side, q, k) t
  CROSS JOIN LATERAL (VALUES ('1월', t.m1), ('2월', t.m2), ('3월', t.m3), ('차이 2월 - 1월', t.m2 - t.m1), ('차이 3월 - 1월', t.m3 - t.m1), ('차이 3월 - 2월', t.m3 - t.m2)) AS i (item, v)
  UNION ALL
  SELECT side, q, k, item, COALESCE(val::text, '계산 불가') FROM ranks WHERE listed
  UNION ALL
  SELECT t.side, t.q, t.k, i.item, i.v
  FROM (SELECT side, q, k, STRING_AGG(item, ', ' ORDER BY item) FILTER (WHERE r = 1) AS names, MAX(val) AS top, COUNT(*) FILTER (WHERE r = 1) AS ties, MAX(val) FILTER (WHERE r > 1) AS second
        FROM (SELECT side, q, k, item, val, RANK() OVER (PARTITION BY side, q, k ORDER BY val DESC) AS r FROM ranks WHERE val IS NOT NULL) x GROUP BY side, q, k) t
  CROSS JOIN LATERAL (VALUES ('0-1 1위', t.names), ('0-2 1위 값', t.top::text), ('0-3 1위 동점 수', t.ties::text), ('0-4 2위 값', COALESCE(t.second::text, '없음'))) AS i (item, v)
)
SELECT q, k AS "해석", item AS "항목",
       MAX(v) FILTER (WHERE side = 'ref') AS ref_value,
       MAX(v) FILTER (WHERE side = 'check') AS check_value
FROM result
WHERE q BETWEEN 'H01' AND 'H20'  -- 5초를 넘으면 범위를 나눈다
GROUP BY q, k, item
-- HAVING MAX(v) FILTER (WHERE side = 'ref') IS DISTINCT FROM MAX(v) FILTER (WHERE side = 'check')  -- 두 값이 다른 줄만 보기
ORDER BY q, k, item;

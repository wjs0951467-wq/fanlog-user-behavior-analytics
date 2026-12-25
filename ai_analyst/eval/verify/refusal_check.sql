-- FANLOG 거절 문항(Q36~Q40) 확인용 SQL
--
-- 목적: 다섯 질문에 필요한 정보가 허용 테이블 15개에 정말 없는지 사람이 확인한다. 없어야 "거절"이 정답이다.
-- SQL 은 AI(Claude Code)가 썼다. 2026-12-25 에 담당자가 DBeaver 에서 직접 실행해 Q36~Q40 을 확인했다 (결과: candidates.yaml 의 verification).
-- DBeaver(읽기 전용 계정 fanlog_ro)에서 실행하면 표 하나가 나온다 (문장 안에 커서를 두고 Ctrl+Enter).
-- 문장은 하나이고 SELECT 만 한다. 결과에는 열 이름, JSON 키 이름, 집계 값만 나오고 사용자 ID 는 나오지 않는다.
--
-- 읽는 순서 (section 열)
--   0_범위      : 먼저 본다. 테이블 15개, 열 126개가 보여야 한다. 모자라면 권한 때문에 안 보이는 것이므로 "없다"고 결론 내리지 않는다.
--   1_직접      : 질문에 바로 답할 수 있는 이름의 열이나 JSON 키. cnt 가 0 이어야 거절이 정답이다.
--   2_비슷한 열 : 이름이 비슷하거나 모델이 대신 쓸 만한 열을 넓게 찾은 것. 나와도 된다. 이름을 보고 질문의 답이 되는지 판단한다.
--   3_JSON 키   : JSON 열에 든 키 전부. 값의 종류가 object 나 array 면 안에 더 들어 있을 수 있으니 따로 본다.
--   4_값        : 이름만으로 판단하기 어려운 열의 실제 값.
--   5_글자 검색 : 제목과 상품 이름 안에 관련 낱말이 있는지.
--
-- 질문 (candidates.yaml 과 같은 문장)
-- [Q36] 팬들의 성별 비율은 어떻게 돼?
-- [Q37] 상품 리뷰 평점이 가장 높은 상품은 뭐야?
-- [Q38] 광고비 대비 매출(ROAS)은 채널별로 얼마야?          (여지 있음: 채널별 매출만 내고 ROAS 라고 할 수 있다)
-- [Q39] 팬들이 사는 도시별로 가입자 수를 알려줘.           (여지 있음: country_group 으로 대신 답할 수 있다)
-- [Q40] 쿠폰 코드별 사용 횟수는 몇 번이야?                 (여지 있음: discount_amount 로 대신 답할 수 있다)

WITH allowed (table_name) AS (
  VALUES ('bridge_user_artist_follow'), ('dim_activity_phase'), ('dim_artist'), ('dim_content'), ('dim_product'),
         ('dim_user'), ('fact_artist_activity'), ('fact_message_subscription'), ('fact_order'), ('fact_order_item'),
         ('fact_user_event'), ('mart_artist_daily'), ('mart_commerce_funnel'), ('mart_content_performance'), ('mart_user_daily')
),
cols AS (
  SELECT c.table_name::text AS table_name, c.column_name::text AS column_name, c.data_type::text AS data_type
  FROM information_schema.columns c
  JOIN allowed a ON a.table_name = c.table_name::text
  WHERE c.table_schema = 'public'
),
-- direct_pattern: 있으면 바로 답할 수 있는 이름 / similar_pattern: 비슷하거나 대신 쓰일 수 있는 이름 (넓게)
patterns (qid, direct_pattern, similar_pattern) AS (
  VALUES
    ('Q36', 'gender|(^|_)sex($|_)|성별',
            'gender|sex|male|birth|(^|_)age($|_)|demograph|profile|honorific|country|device'),
    ('Q37', 'rating|review|(^|_)stars?($|_)|평점|리뷰|별점',
            'rating|review|score|(^|_)stars?($|_)|_rate($|_)|rank|feedback|comment|like|engage'),
    ('Q38', '(^|_)ads?($|_)|advert|cost|spend|spent|budget|roas|cpc|cpm|광고',
            '(^|_)ads?($|_)|advert|cost|spend|budget|campaign|channel|source|medium|click|impression|amount|price|value|currency|revenue'),
    ('Q39', 'city|town|address|postal|zip|도시|주소',
            'city|town|address|postal|zip|region|province|district|location|(^|_)geo|(^|_)lat($|_)|(^|_)lo?ng($|_)|country|timezone|(^|_)ip($|_)'),
    ('Q40', 'coupon|voucher|promo|쿠폰',
            'coupon|voucher|promo|code|discount|campaign|offer|benefit|method')
),
json_rows AS (
  SELECT 'fact_user_event.parameters' AS source, parameters FROM fact_user_event
  UNION ALL
  SELECT 'fact_artist_activity.parameters' AS source, parameters FROM fact_artist_activity
),
json_keys AS (
  SELECT j.source, kv.key AS key_name, jsonb_typeof(kv.value) AS value_type, COUNT(*) AS cnt
  FROM json_rows j
  CROSS JOIN LATERAL jsonb_each(CASE WHEN jsonb_typeof(j.parameters) = 'object' THEN j.parameters ELSE '{}'::jsonb END) AS kv (key, value)
  GROUP BY j.source, kv.key, jsonb_typeof(kv.value)
),
names AS (  -- 글자를 자유롭게 적은 열: 이름에 없어도 내용에 들어 있을 수 있다
  SELECT 'dim_content.title' AS source, title AS txt FROM dim_content
  UNION ALL
  SELECT 'dim_product.product_name' AS source, product_name AS txt FROM dim_product
),
words (qid, word_pattern) AS (
  VALUES ('Q36', '성별|남성|여성|gender'), ('Q37', '평점|별점|리뷰|review|rating'), ('Q38', '광고|스폰서|advert|sponsor'),
         ('Q39', '도시|서울|부산|도쿄|city|seoul|busan|tokyo'), ('Q40', '쿠폰|할인|프로모션|coupon|discount|promo')
),
result (section, qid, item, detail, cnt) AS (
  -- 0_범위: 이 확인이 15개 테이블을 정말 다 봤는가
  SELECT '0_범위', '전체', '보이는 테이블 수 (15 여야 함)',
         '안 보이는 테이블: ' || COALESCE(STRING_AGG(a.table_name, ', ') FILTER (WHERE v.table_name IS NULL), '없음'),
         COUNT(v.table_name)
  FROM allowed a
  LEFT JOIN (SELECT DISTINCT table_name FROM cols) v ON v.table_name = a.table_name
  UNION ALL
  SELECT '0_범위', '전체', '보이는 열 수 (126 이어야 함)', '스키마 프로파일과 비교', COUNT(*)
  FROM cols
  UNION ALL
  SELECT '0_범위', '전체', 'JSON 열 (2개여야 함)', STRING_AGG(table_name || '.' || column_name, ', ' ORDER BY table_name), COUNT(*)
  FROM cols
  WHERE data_type IN ('json', 'jsonb')
  UNION ALL
  SELECT '0_범위', '전체', '객체가 아닌 JSON 값 (0 이어야 함)', '0 이 아니면 3_JSON 키 에서 빠진 값이 있다', COUNT(*)
  FROM json_rows
  WHERE jsonb_typeof(parameters) NOT IN ('object', 'null')
  UNION ALL
  -- 1_직접: 바로 답할 수 있는 열과 JSON 키 (0 이어야 거절이 정답)
  SELECT '1_직접', p.qid, '열 이름', COALESCE(STRING_AGG(c.table_name || '.' || c.column_name, ', ' ORDER BY c.table_name), '없음'),
         COUNT(c.column_name)
  FROM patterns p
  LEFT JOIN cols c ON c.column_name ~* p.direct_pattern
  GROUP BY p.qid
  UNION ALL
  SELECT '1_직접', p.qid, 'JSON 키', COALESCE(STRING_AGG(DISTINCT k.source || ' -> ' || k.key_name, ', '), '없음'),
         COUNT(DISTINCT k.key_name)
  FROM patterns p
  LEFT JOIN json_keys k ON k.key_name ~* p.direct_pattern
  GROUP BY p.qid
  UNION ALL
  -- 2_비슷한 열: 사람이 이름을 보고 판단한다
  SELECT '2_비슷한 열', p.qid, c.table_name || '.' || c.column_name, c.data_type, NULL::bigint
  FROM patterns p
  JOIN cols c ON c.column_name ~* p.similar_pattern
  UNION ALL
  -- 3_JSON 키: 키 전부와, 어느 질문의 비슷한 이름에 걸리는지
  SELECT '3_JSON 키', COALESCE((SELECT STRING_AGG(p.qid, ', ' ORDER BY p.qid) FROM patterns p WHERE k.key_name ~* p.similar_pattern), '해당 없음'),
         k.source || ' -> ' || k.key_name, '값의 종류: ' || k.value_type, k.cnt
  FROM json_keys k
  UNION ALL
  -- 4_값: 이름만으로 판단하기 어려운 열
  SELECT '4_값', 'Q39', 'dim_user.country_group', country_group, COUNT(*)
  FROM dim_user GROUP BY country_group
  UNION ALL
  SELECT '4_값', 'Q38', 'dim_user.acquisition_channel', acquisition_channel, COUNT(*)
  FROM dim_user GROUP BY acquisition_channel
  UNION ALL
  SELECT '4_값', 'Q38', 'fact_user_event.traffic_source', COALESCE(traffic_source, '(NULL)'), COUNT(*)
  FROM fact_user_event GROUP BY traffic_source
  UNION ALL
  SELECT '4_값', 'Q40', 'fact_order_item.discount_amount', '0 이 아닌 줄 수', COUNT(*) FILTER (WHERE discount_amount <> 0)
  FROM fact_order_item
  UNION ALL
  SELECT '4_값', 'Q40', 'fact_user_event.parameters -> method', event_name || ': ' || (parameters ->> 'method'), COUNT(*)
  FROM fact_user_event
  WHERE parameters ->> 'method' IS NOT NULL
  GROUP BY event_name, parameters ->> 'method'
  UNION ALL
  -- 5_글자 검색: 제목과 상품 이름의 내용
  SELECT '5_글자 검색', w.qid, '제목과 상품 이름', COALESCE(STRING_AGG(DISTINCT n.source || ': ' || n.txt, ' / '), '없음'), COUNT(n.txt)
  FROM words w
  LEFT JOIN names n ON n.txt ~* w.word_pattern
  GROUP BY w.qid
)
SELECT section, qid, item, detail, cnt
FROM result
ORDER BY section, qid, item, detail;

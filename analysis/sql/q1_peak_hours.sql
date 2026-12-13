-- Q1 尖峰時段供需分析：把一天分成六個時段，比較平日與週末各時段的叫車量、
--     媒合失敗率、乘客等車時間（叫車到司機抵達）與平均車資，找出需要加派司機的時段。
WITH r AS (
    SELECT r.request_time, r.status, r.estimated_fare, t.arrived_at, t.status AS trip_status,
           CASE WHEN extract(isodow FROM r.request_time) IN (6, 7) THEN '週末' ELSE '平日' END AS day_type,
           CASE WHEN extract(hour FROM r.request_time) BETWEEN 7 AND 9   THEN '2 早尖峰 07-10'
                WHEN extract(hour FROM r.request_time) BETWEEN 10 AND 16 THEN '3 日間 10-17'
                WHEN extract(hour FROM r.request_time) BETWEEN 17 AND 19 THEN '4 晚尖峰 17-20'
                WHEN extract(hour FROM r.request_time) BETWEEN 20 AND 23 THEN '5 夜間 20-24'
                WHEN extract(hour FROM r.request_time) BETWEEN 0 AND 4   THEN '6 深夜 00-05'
                ELSE '1 清晨 05-07' END AS slot
    FROM ride_request r LEFT JOIN trip t USING (request_id)
)
SELECT day_type, slot,
       count(*)                                                              AS requests,
       round(count(*)::numeric / count(DISTINCT request_time::date), 1)      AS per_day,
       round(100.0 * count(*) FILTER (WHERE status = 'unavailable') / count(*), 1) AS unavailable_pct,
       round(avg(EXTRACT(EPOCH FROM arrived_at - request_time) / 60)
             FILTER (WHERE trip_status = 'completed'), 1)                    AS avg_wait_min,
       round(avg(estimated_fare), 0)                                         AS avg_fare
FROM r
GROUP BY day_type, slot
ORDER BY day_type, slot;

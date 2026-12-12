-- Q3 派單漏斗：依「通知過的司機數」分組，看每組請求最後的結果分布與平均拒絕次數，
--     判斷需要通知幾位司機才能穩定媒合。
WITH per_request AS (
    SELECT r.request_id, r.status,
           count(n.driver_id)                                       AS notified,
           count(n.driver_id) FILTER (WHERE n.response_status = 'rejected') AS rejected
    FROM ride_request r
    LEFT JOIN dispatch_notification n USING (request_id)
    WHERE r.request_time >= LOCALTIMESTAMP(0) - INTERVAL '30 days'
    GROUP BY r.request_id, r.status
    -- 匯入的歷史完單沒有派單紀錄（matched 但 0 通知），不屬於即時派單，排除
    HAVING NOT (r.status = 'matched' AND count(n.driver_id) = 0)
)
SELECT CASE WHEN notified = 0 THEN '0'
            WHEN notified <= 2 THEN '1-2'
            WHEN notified <= 5 THEN '3-5'
            ELSE '6+' END                                  AS notified_drivers,
       count(*)                                            AS requests,
       round(100.0 * count(*) FILTER (WHERE status = 'matched')     / count(*), 1) AS matched_pct,
       round(100.0 * count(*) FILTER (WHERE status = 'unavailable') / count(*), 1) AS unavailable_pct,
       round(100.0 * count(*) FILTER (WHERE status = 'cancelled')   / count(*), 1) AS cancelled_pct,
       round(avg(rejected), 2)                             AS avg_rejections
FROM per_request
GROUP BY 1
ORDER BY min(notified);

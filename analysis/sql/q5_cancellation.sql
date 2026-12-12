-- Q5 取消行為分析：區分「媒合前取消」「司機前往中取消」「司機已抵達後取消」，
--     統計各階段的筆數、佔全部請求比例、受影響司機數與損失的車資。
WITH cancelled AS (
    SELECT r.request_id,
           CASE WHEN t.trip_id IS NULL      THEN '1 媒合前'
                WHEN t.arrived_at IS NULL   THEN '2 司機前往中'
                ELSE                             '3 司機已抵達' END AS stage,
           t.driver_id, t.fare
    FROM ride_request r
    LEFT JOIN trip t USING (request_id)
    WHERE r.status = 'cancelled'
)
SELECT stage,
       count(*)                                                            AS cancellations,
       round(100.0 * count(*) / (SELECT count(*) FROM ride_request), 2)    AS pct_of_requests,
       count(DISTINCT driver_id)                                           AS drivers_affected,
       coalesce(sum(fare), 0)                                              AS lost_fare
FROM cancelled
GROUP BY stage
ORDER BY stage;

-- Q1 熱門路線與營收貢獻：以約 1 公里的經緯度格（小數第 2 位）彙總上下車點，
--     找出完成趟數最多的路線，以及各路線的營收佔比與平均行車時間。
WITH done AS (
    SELECT round(r.pickup_latitude, 2)  AS p_lat, round(r.pickup_longitude, 2)  AS p_lng,
           round(r.destination_latitude, 2) AS d_lat, round(r.destination_longitude, 2) AS d_lng,
           t.fare, EXTRACT(EPOCH FROM t.end_time - t.start_time) / 60 AS ride_min
    FROM trip t JOIN ride_request r USING (request_id)
    WHERE t.status = 'completed'
)
SELECT p_lat, p_lng, d_lat, d_lng,
       count(*)                                   AS trips,
       round(avg(fare), 1)                        AS avg_fare,
       round(avg(ride_min), 1)                    AS avg_ride_min,
       sum(fare)                                  AS revenue,
       round(100.0 * sum(fare) / sum(sum(fare)) OVER (), 2) AS revenue_pct
FROM done
GROUP BY p_lat, p_lng, d_lat, d_lng
ORDER BY trips DESC, revenue DESC
LIMIT 10;

-- Q4 乘客 RFM 分群：依最近搭乘（Recency）、搭乘次數（Frequency）、消費金額（Monetary）
--     各分四級，找出高價值乘客與流失風險乘客。
WITH base AS (
    SELECT r.passenger_id,
           max(t.end_time)  AS last_ride,
           count(*)         AS rides,
           sum(t.fare)      AS spent
    FROM trip t JOIN ride_request r USING (request_id)
    WHERE t.status = 'completed'
    GROUP BY r.passenger_id
), scored AS (
    SELECT *,
           NTILE(4) OVER (ORDER BY last_ride) AS r_score,   -- 越近越高
           NTILE(4) OVER (ORDER BY rides)     AS f_score,
           NTILE(4) OVER (ORDER BY spent)     AS m_score
    FROM base
)
SELECT CASE WHEN r_score >= 3 AND f_score + m_score >= 6 THEN '高價值常客'
            WHEN r_score >= 3                            THEN '近期活躍'
            WHEN f_score + m_score >= 6                  THEN '流失風險（高價值）'
            ELSE '低活躍' END                AS segment,
       count(*)                             AS passengers,
       round(avg(rides), 1)                 AS avg_rides,
       round(avg(spent), 0)                 AS avg_spent,
       round(avg(EXTRACT(EPOCH FROM LOCALTIMESTAMP(0) - last_ride) / 86400), 0) AS days_since_last
FROM scored
GROUP BY 1
ORDER BY avg_spent DESC;

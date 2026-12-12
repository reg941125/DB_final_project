-- Q2 司機績效排行：派單回應率、完成趟數、營收與乘客給的平均評分，依營收排名。
WITH notif AS (
    SELECT driver_id,
           count(*)                                              AS offers,
           count(*) FILTER (WHERE response_status = 'accepted')  AS accepted,
           count(*) FILTER (WHERE response_status = 'rejected')  AS rejected,
           count(*) FILTER (WHERE response_status = 'expired')   AS expired
    FROM dispatch_notification GROUP BY driver_id
), trips AS (
    SELECT driver_id,
           count(*) FILTER (WHERE status = 'completed')            AS completed,
           count(*) FILTER (WHERE status = 'cancelled')            AS cancelled,
           coalesce(sum(fare) FILTER (WHERE status = 'completed'), 0) AS revenue
    FROM trip GROUP BY driver_id
), score AS (
    SELECT t.driver_id, round(avg(g.score), 2) AS avg_score, count(*) AS ratings
    FROM rating g JOIN trip t USING (trip_id)
    WHERE g.type = 'passenger'              -- 乘客寫給司機的評價
    GROUP BY t.driver_id
)
SELECT u.name, tr.completed, tr.cancelled, tr.revenue,
       n.offers, round(100.0 * n.accepted / NULLIF(n.offers, 0), 1) AS accept_pct,
       s.avg_score, s.ratings,
       RANK() OVER (ORDER BY tr.revenue DESC) AS revenue_rank
FROM trips tr
JOIN app_user u ON u.user_id = tr.driver_id
LEFT JOIN notif n ON n.driver_id = tr.driver_id
LEFT JOIN score s ON s.driver_id = tr.driver_id
WHERE n.offers IS NOT NULL                  -- 只看有經過即時派單的司機
ORDER BY revenue_rank
LIMIT 10;

-- Rebuilds fact_daily_complaints from fact_complaints. Executed by the pipeline after loads.
-- Counts only; no SLA or time-to-resolve logic (blocked by BRD open points 1-3).
--
-- Business rules applied:
--   * only measure_scope = 'IN_SCOPE' rows: billing and TEST are excluded, and duplicate
--     channel entries are counted once (BRD s11 rules 4, 6, 7);
--   * a complaint is opened on its registration date;
--   * PROVISIONAL: "closed" uses CLOSE_DT. Whether RESOLVED_DT should end the clock is an
--     open client decision (open point 1); this table will be rebuilt when it is closed.
DELETE FROM fact_daily_complaints;

INSERT INTO fact_daily_complaints
WITH base AS (
    SELECT category_key, zone_key, registered_date,
           CAST(closed_at AS DATE) AS closed_date
    FROM fact_complaints
    WHERE measure_scope = 'IN_SCOPE'
),
bounds AS (
    SELECT MIN(registered_date) AS first_day,
           MAX(GREATEST(registered_date, COALESCE(closed_date, registered_date))) AS last_day
    FROM base
),
days AS (
    SELECT c.date_key FROM dim_calendar c, bounds b
    WHERE c.date_key BETWEEN b.first_day AND b.last_day
),
combos AS (SELECT DISTINCT category_key, zone_key FROM base),
opened AS (
    SELECT registered_date AS date_key, category_key, zone_key, COUNT(*) AS n
    FROM base GROUP BY ALL
),
closed AS (
    SELECT closed_date AS date_key, category_key, zone_key, COUNT(*) AS n
    FROM base WHERE closed_date IS NOT NULL GROUP BY ALL
),
grid AS (SELECT d.date_key, k.category_key, k.zone_key FROM days d CROSS JOIN combos k)
SELECT g.date_key,
       g.category_key,
       g.zone_key,
       COALESCE(o.n, 0)::INTEGER AS opened_count,
       COALESCE(c.n, 0)::INTEGER AS closed_count,
       (SUM(COALESCE(o.n, 0) - COALESCE(c.n, 0))
            OVER (PARTITION BY g.category_key, g.zone_key ORDER BY g.date_key))::INTEGER
           AS open_end_of_day_count,
       now()::TIMESTAMP AS built_at
FROM grid g
LEFT JOIN opened o USING (date_key, category_key, zone_key)
LEFT JOIN closed c USING (date_key, category_key, zone_key);

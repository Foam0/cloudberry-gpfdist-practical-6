\set ON_ERROR_STOP on
\pset pager off
\echo Распределение исходных строк по сегментам
SELECT gp_segment_id, count(*) AS rows
FROM team27.team27_taxi GROUP BY gp_segment_id ORDER BY gp_segment_id;

\echo Запрос 1: поездки и выручка по поставщику
SELECT vendor_id, count(*) AS trip_count,
       sum(amount_cents)::numeric / 100 AS revenue,
       round(avg(trip_distance), 6) AS average_distance
FROM team27.team27_taxi
GROUP BY vendor_id ORDER BY vendor_id;

\echo Запрос 2: выручка по району с JOIN к справочнику
SELECT coalesce(z.borough, 'Unknown') AS borough,
       count(*) AS trip_count,
       sum(t.amount_cents)::numeric / 100 AS revenue,
       round(avg(t.trip_distance), 6) AS average_distance
FROM team27.team27_taxi t
LEFT JOIN public.taxi_zones z ON t.pickup_zone_id = z.location_id
GROUP BY coalesce(z.borough, 'Unknown')
ORDER BY revenue DESC, borough;

\echo Дневная витрина (включая исходные даты вне января 2024)
SELECT * FROM team27.team27_daily ORDER BY pickup_day;

\echo Объём таблицы поездок на каждом сегменте, байт
SELECT gp_segment_id, pg_total_relation_size('team27.team27_taxi'::regclass) AS bytes
FROM gp_dist_random('gp_id') ORDER BY gp_segment_id;

\echo Объём дневной витрины на каждом сегменте, байт
SELECT gp_segment_id, pg_total_relation_size('team27.team27_daily'::regclass) AS bytes
FROM gp_dist_random('gp_id') ORDER BY gp_segment_id;

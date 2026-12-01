\set ON_ERROR_STOP on
BEGIN;
SET LOCAL statement_timeout = '5min';

-- Перезаписываются только три объекта этого задания в схеме команды.
DROP EXTERNAL TABLE IF EXISTS team27.team27_ext;
DROP TABLE IF EXISTS team27.team27_daily;
DROP TABLE IF EXISTS team27.team27_taxi;

CREATE EXTERNAL TABLE team27.team27_ext (
    pickup_day date,
    pickup_zone_id integer,
    passenger_count numeric,
    trip_distance numeric,
    amount_cents bigint,
    vendor_id integer,
    pickup_at timestamp,
    dropoff_at timestamp
)
LOCATION (:'csv_url')
FORMAT 'CSV' (HEADER DELIMITER ',' NULL '')
ENCODING 'UTF8';

SELECT count(*) AS external_rows FROM team27.team27_ext;
SELECT 1 / (count(*) = :expected_rows)::integer AS external_count_matches_csv
FROM team27.team27_ext;

CREATE TABLE team27.team27_taxi (
    pickup_day date,
    pickup_zone_id integer,
    passenger_count numeric,
    trip_distance numeric,
    amount_cents bigint,
    vendor_id integer,
    pickup_at timestamp,
    dropoff_at timestamp
)
DISTRIBUTED BY (pickup_at, pickup_zone_id);

INSERT INTO team27.team27_taxi SELECT * FROM team27.team27_ext;
SELECT 1 / (count(*) = :expected_rows)::integer AS internal_count_matches_csv
FROM team27.team27_taxi;

CREATE TABLE team27.team27_daily AS
SELECT pickup_day,
       count(*) AS trip_count,
       sum(amount_cents)::numeric / 100 AS revenue,
       round(avg(trip_distance), 6) AS average_distance
FROM team27.team27_taxi
GROUP BY pickup_day
DISTRIBUTED BY (pickup_day);

ANALYZE team27.team27_taxi;
ANALYZE team27.team27_daily;
COMMIT;

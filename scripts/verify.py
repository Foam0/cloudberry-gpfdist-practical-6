#!/usr/bin/env python3
"""Независимая сверка CSV, внутренней таблицы, аналитики и витрины."""

import argparse
import csv
import hashlib
import io
import json
import subprocess
from collections import Counter, defaultdict
from datetime import date, datetime, timezone
from decimal import Decimal, ROUND_HALF_UP
from pathlib import Path

FIELDS = (
    'pickup_day', 'pickup_zone_id', 'passenger_count', 'trip_distance',
    'amount_cents', 'vendor_id', 'pickup_at', 'dropoff_at',
)


def canonical(row):
    """Нормализация представления чисел без потери точности."""
    values = []
    for key in FIELDS:
        value = row[key]
        if value == '' or value is None:
            values.append(None)
        elif key in ('pickup_zone_id', 'amount_cents', 'vendor_id'):
            values.append(str(int(value)))
        elif key in ('passenger_count', 'trip_distance'):
            number = Decimal(value)
            values.append(format(number.normalize(), 'f') if number else '0')
        elif key == 'pickup_day':
            values.append(date.fromisoformat(value).isoformat())
        else:
            values.append(datetime.fromisoformat(value).isoformat(' '))
    return tuple(values)


def copy_query(sql):
    command = ['psql', '-X', '-q', '-v', 'ON_ERROR_STOP=1', '-c',
               f'COPY ({sql}) TO STDOUT WITH (FORMAT CSV, HEADER TRUE)']
    result = subprocess.run(command, check=True, text=True, capture_output=True)
    return list(csv.DictReader(io.StringIO(result.stdout)))


def aggregate(rows, key):
    groups = defaultdict(lambda: [0, 0, Decimal(0)])
    for row in rows:
        stats = groups[key(row)]
        stats[0] += 1
        stats[1] += int(row['amount_cents'])
        stats[2] += Decimal(row['trip_distance'])
    return {
        group: {'trip_count': count, 'revenue': str(Decimal(cents) / 100),
                'average_distance': str((distance / count).quantize(
                    Decimal('0.000001'), rounding=ROUND_HALF_UP))}
        for group, (count, cents, distance) in groups.items()
    }


def compare_aggregate(actual, expected, key):
    assert len(actual) == len(expected), (key, 'different group counts')
    assert {row[key] for row in actual} == set(expected), (key, 'different keys')
    for row in actual:
        reference = expected[row[key]]
        assert int(row['trip_count']) == reference['trip_count'], (key, row)
        for field in ('revenue', 'average_distance'):
            assert Decimal(row[field]) == Decimal(reference[field]), (key, row, reference)


def verify(source, baseline_only):
    with source.open(newline='') as stream:
        reader = csv.DictReader(stream)
        assert tuple(reader.fieldnames) == FIELDS, 'Unexpected source columns'
        rows = list(reader)
    assert rows, 'Empty source'
    # Для подготовленного набора эти поля заполнены; иначе требуется другая
    # трактовка среднего и NULL при независимом агрегировании.
    assert all(row[field] != '' for row in rows for field in FIELDS), 'Unexpected NULL'
    canonical_source = Counter(map(canonical, rows))
    report = {
        'verified_at_utc': datetime.now(timezone.utc).isoformat(),
        'source': {
            'rows': len(rows), 'bytes': source.stat().st_size,
            'sha256': hashlib.sha256(source.read_bytes()).hexdigest(),
            'unique_rows': len(canonical_source),
            'sum_amount_cents': sum(int(row['amount_cents']) for row in rows),
            'pickup_days': sorted({row['pickup_day'] for row in rows}),
            'rows_outside_january_2024': sum(not row['pickup_day'].startswith('2024-01-') for row in rows),
            'negative_amount_rows': sum(int(row['amount_cents']) < 0 for row in rows),
            'negative_distance_rows': sum(Decimal(row['trip_distance']) < 0 for row in rows),
        },
    }
    if baseline_only:
        return report

    identity = copy_query('SELECT current_user AS username, current_database() AS database')[0]
    assert identity == {'username': 'team27', 'database': 'idp'}, identity
    loaded = copy_query(f"SELECT {','.join(FIELDS)} FROM team27.team27_taxi")
    canonical_loaded = Counter(map(canonical, loaded))
    assert canonical_source == canonical_loaded, 'Loaded rows or duplicate multiplicities differ from CSV'
    report['identity'] = identity
    report['internal_rows'] = len(loaded)
    report['all_eight_columns_and_duplicates_match_csv'] = True

    distribution = copy_query('SELECT gp_segment_id, count(*) AS rows FROM team27.team27_taxi GROUP BY gp_segment_id ORDER BY gp_segment_id')
    counts = {int(row['gp_segment_id']): int(row['rows']) for row in distribution}
    assert set(counts) == {0, 1}, counts
    assert sum(counts.values()) == len(rows), counts
    skew = max(counts.values()) / min(counts.values())
    assert skew <= 2, skew
    report['distribution'] = counts
    report['max_to_min_segment_ratio'] = skew

    daily = copy_query('SELECT * FROM team27.team27_daily ORDER BY pickup_day')
    compare_aggregate(daily, aggregate(rows, lambda row: row['pickup_day']), 'pickup_day')
    report['daily'] = daily

    vendors = copy_query('SELECT vendor_id, count(*) AS trip_count, sum(amount_cents)::numeric / 100 AS revenue, round(avg(trip_distance),6) AS average_distance FROM team27.team27_taxi GROUP BY vendor_id ORDER BY vendor_id')
    compare_aggregate(vendors, aggregate(rows, lambda row: row['vendor_id']), 'vendor_id')
    report['analytics_by_vendor'] = vendors

    zones = copy_query('SELECT location_id, borough FROM public.taxi_zones')
    lookup = {int(row['location_id']): row['borough'] for row in zones}
    assert len(lookup) == len(zones), 'Duplicate dimension key would multiply trips'
    boroughs = copy_query("SELECT coalesce(z.borough,'Unknown') AS borough, count(*) AS trip_count, sum(t.amount_cents)::numeric / 100 AS revenue, round(avg(t.trip_distance),6) AS average_distance FROM team27.team27_taxi t LEFT JOIN public.taxi_zones z ON t.pickup_zone_id=z.location_id GROUP BY coalesce(z.borough,'Unknown') ORDER BY revenue DESC, borough")
    compare_aggregate(boroughs, aggregate(rows, lambda row: lookup.get(int(row['pickup_zone_id'])) or 'Unknown'), 'borough')
    report['analytics_join_boroughs'] = boroughs
    report['unmatched_zone_rows'] = sum(int(row['pickup_zone_id']) not in lookup for row in rows)

    sizes = {}
    for name in ('team27_taxi', 'team27_daily'):
        # FROM gp_dist_random заставляет измерять локальный размер на сегментах.
        segments = copy_query(f"SELECT gp_segment_id, pg_total_relation_size('team27.{name}'::regclass) AS bytes FROM gp_dist_random('gp_id') ORDER BY gp_segment_id")
        assert {int(row['gp_segment_id']) for row in segments} == {0, 1}, segments
        # При вызове на координаторе Cloudberry уже суммирует размеры всех
        # сегментов; повторно прибавлять их нельзя.
        total = int(copy_query(f"SELECT pg_total_relation_size('team27.{name}'::regclass) AS bytes")[0]['bytes'])
        segment_total = sum(int(row['bytes']) for row in segments)
        assert total >= segment_total
        sizes[name] = {'segment_bytes': {row['gp_segment_id']: int(row['bytes']) for row in segments},
                       'coordinator_local_bytes': total - segment_total,
                       'total_bytes': total}
        assert sizes[name]['total_bytes'] > 0
    report['database_sizes'] = sizes
    report['database_total_bytes'] = sum(item['total_bytes'] for item in sizes.values())
    assert report['database_total_bytes'] <= 1024 ** 3, 'Storage limit exceeded'
    report['status'] = 'PASS'
    return report


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument('--source', type=Path, required=True)
    parser.add_argument('--out', type=Path, required=True)
    parser.add_argument('--baseline-only', action='store_true')
    args = parser.parse_args()
    report = verify(args.source, args.baseline_only)
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(report, ensure_ascii=False, indent=2) + '\n')
    print(json.dumps({'status': report.get('status', 'SOURCE_READ'),
                      'source_rows': report['source']['rows'],
                      'output': str(args.out)}, ensure_ascii=False))


if __name__ == '__main__':
    main()

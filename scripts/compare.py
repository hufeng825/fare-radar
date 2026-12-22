"""Optional previous published snapshot. Never reuse its fares as inventory."""
import datetime as dt
import json
import math
import os
from urllib.request import urlopen


def compare(current, previous):
    if previous.get('status') not in ('ok', 'partial'):
        return
    timestamp = previous['updated_at']
    before = dt.datetime.fromisoformat(timestamp)
    gap = dt.datetime.fromisoformat(current['updated_at']) - before
    if not dt.timedelta() < gap <= dt.timedelta(hours=24):
        return

    def key(row):
        return tuple(row[k] for k in ('source_id', 'origin', 'destination', 'date', 'stops'))

    minima = {}
    for row in previous['fares']:
        if not isinstance(row, dict) or row.get('currency') != 'CNY':
            continue
        try:
            amount = row['price']
            age = before - dt.datetime.fromisoformat(row['found_at'])
            if (type(amount) in (int, float) and math.isfinite(amount) and amount > 0
                    and dt.timedelta() <= age <= dt.timedelta(hours=48)):
                k = key(row)
                minima[k] = min(amount, minima.get(k, math.inf))
        except (KeyError, TypeError, ValueError, OverflowError):
            continue
    for row in current['fares']:
        old = minima.get(key(row))
        if old is not None:
            row['previous_price'] = old
    current['compared_at'] = timestamp


def compare_published(snapshot):
    if os.getenv('GITHUB_REPOSITORY') != 'hufeng825/fare-radar':
        return
    try:
        url = 'https://hufeng825.github.io/fare-radar/data/fares.json'
        with urlopen(url, timeout=12) as response:
            previous = json.loads(response.read(16 * 1024 * 1024))
        compare(snapshot, previous)
        print('Comparable prices:', sum('previous_price' in f for f in snapshot['fares']))
    except Exception:
        print('Previous snapshot unavailable. Publishing current quotes without comparison.')

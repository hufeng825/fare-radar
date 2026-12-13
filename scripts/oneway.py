"""Additional bidirectional, single-leg watches with independent fare caps."""
import datetime as dt
import json


HORIZON_DAYS = 365


def load_watches(root, cities):
    path = root / 'oneway-alerts.json'
    if not path.exists():
        return []
    watches = []
    for rule in json.loads(path.read_text()):
        destinations = set(rule['destinations'])
        destinations.update(code for code, city in cities.items() if city['region'] in rule['regions'])
        if not destinations or not destinations <= cities.keys():
            raise ValueError('Unknown single-leg destination')
        if type(rule['budget_cny']) is not int or rule['budget_cny'] < 1:
            raise ValueError('Invalid single-leg budget')
        watches.append(dict(rule, destinations=sorted(destinations), horizon_days=HORIZON_DAYS))
    return watches


def directions(watch):
    for home in watch['homes']:
        for destination in watch['destinations']:
            yield home, destination
            yield destination, home


def deadline(first_day, watch):
    return first_day + dt.timedelta(days=watch['horizon_days'])

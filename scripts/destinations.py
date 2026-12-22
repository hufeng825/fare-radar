"""Trusted city catalog and route expansion shared by policy, collection and alerts."""
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
MAX_DESTINATIONS = 12

def catalog():
    return json.loads((ROOT/'public/data/destinations.json').read_text())['cities']

def route_allowed(origin, destination, cities):
    shanghai = {'SHA', 'PVG'}
    if origin not in shanghai and destination not in shanghai:
        return True
    other = destination if origin in shanghai else origin
    city = cities.get(other)
    if city:
        return city['region'] not in ('香港', '韩国')
    return not any(city['region'] in ('香港', '韩国') and other in city.get('airports', [])
                   for city in cities.values())


def expand_config(config, policy, known=None):
    known = catalog() if known is None else known
    cities = dict(config['cities'])
    routes = {tuple(r) for r in config['routes']}
    for code in policy.get('destinations', []):
        if code not in known and code not in cities:
            raise ValueError('Unknown destination')
        if code in known:
            cities[code] = {**cities.get(code, {}), 'name': known[code]['name'],
                            'region': known[code]['region'], 'airports': known[code].get('airports', [])}
        for home in policy['homes']:
            if home == code:
                raise ValueError('Origin cannot be destination')
            routes.update(((home, code), (code, home)))
    route_cities = {**known, **cities}
    allowed = [list(route) for route in sorted(routes) if route_allowed(*route, route_cities)]
    return dict(config, cities=cities, routes=allowed)

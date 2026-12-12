import {dateAfter, dayDiff, today} from './core.js?v=20261212a';

export function watchedRoutes(policy) {
 return policy.homes.flatMap(home => policy.destinations.map(dest =>
  policy.mode === 'back' ? [dest, home] : [home, dest]));
}

export function matchingTrips(fares, policy, options = {}) {
 const {now = Date.now(), firstDay = today(), ignoreBudget = false} = options;
 const start = policy.depart_start > firstDay ? policy.depart_start : firstDay;
 const end = policy.depart_end;
 const last = policy.mode === 'round' ? dateAfter(end, policy.max_stay) : end;
 const cap = ignoreBudget ? Infinity : Math.min(policy.per_leg_budget_cny, policy.budget_cny);
 const totalCap = ignoreBudget ? Infinity : policy.budget_cny;
 const byRoute = new Map();
 const directions = watchedRoutes(policy);
 const wanted = new Set(directions.flatMap(([a,b]) => policy.mode === 'round' ? [a+'-'+b,b+'-'+a] : [a+'-'+b]));
 for (const fare of fares) {
  const route = fare.origin+'-'+fare.destination;
  const age = now - Date.parse(fare.found_at);
  if (!wanted.has(route) || fare.date < start || fare.date > last ||
      fare.currency !== 'CNY' || !Number.isFinite(fare.price) || fare.price <= 0 || fare.price > cap ||
      !Number.isInteger(fare.stops) || fare.stops < 0 || (policy.direct_only && fare.stops !== 0) ||
      !(age >= 0 && age <= 48*3600000)) continue;
  if (!byRoute.has(route)) byRoute.set(route, []);
  byRoute.get(route).push(fare);
 }
 const best = new Map();
 const found = f => Math.min(Date.parse(f.found_at), Date.parse(f.returnFare?.found_at || f.found_at));
 const order = (a,b) => a.price-b.price || (a.stops+(a.returnFare?.stops||0))-(b.stops+(b.returnFare?.stops||0)) ||
  found(b)-found(a) || a.date.localeCompare(b.date) || a.origin.localeCompare(b.origin) ||
  a.destination.localeCompare(b.destination) || (a.returnFare?.date || '').localeCompare(b.returnFare?.date || '');
 function consider(fare) {
  const key = [fare.origin,fare.destination,fare.date].join('-');
  if (!best.has(key) || order(fare,best.get(key)) < 0) best.set(key,fare);
 }
 for (const [a,b] of directions) {
  const returns = byRoute.get(b+'-'+a) || [];
  for (const outbound of byRoute.get(a+'-'+b) || []) {
   if (outbound.date > end) continue;
   if (policy.mode !== 'round') {
    consider(outbound);
    continue;
   }
   for (const back of returns) {
    const stay = dayDiff(outbound.date,back.date);
    const price = outbound.price + back.price;
    if (stay >= policy.min_stay && stay <= policy.max_stay && price <= totalCap) {
     consider({...outbound, price, outbound_price:outbound.price, returnFare:back});
    }
   }
  }
 }
 return [...best.values()].sort(order);
}

export function routeCoverage(snapshot, policy, origin, destination, firstDay = today()) {
 if (!snapshot.coverage_by_route || !snapshot.coverage_start || !['ok','partial'].includes(snapshot.status)) {
  return {status:'unknown', missing:[]};
 }
 const start = policy.depart_start > firstDay ? policy.depart_start : firstDay;
 const queries = [[origin+'-'+destination,start,policy.depart_end]];
 if (policy.mode === 'round') queries.push([destination+'-'+origin,dateAfter(start,policy.min_stay),dateAfter(policy.depart_end,policy.max_stay)]);
 const missing = new Set();
 let ready = 0, expected = 0;
 for (const [route,from,to] of queries) {
  const end = snapshot.coverage_by_route[route];
  for (let month = from.slice(0,7)+'-01'; month <= to; month = dateAfter(month,32).slice(0,7)+'-01') {
   expected++;
   const nextMonth = dateAfter(month,32).slice(0,7)+'-01';
   const neededFrom = from > month ? from : month;
   const lastDay = dateAfter(nextMonth,-1);
   const neededTo = to < lastDay ? to : lastDay;
   const failed = snapshot.errors?.some(error => error.route === route && error.month === month);
   if (!end || neededFrom < snapshot.coverage_start || neededTo > end || failed) missing.add(month.slice(0,7));
   else ready++;
  }
 }
 return {status:ready === expected ? 'complete' : (ready ? 'partial' : 'uncovered'), missing:[...missing].sort()};
}

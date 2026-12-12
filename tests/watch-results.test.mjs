import assert from 'node:assert/strict';
import test from 'node:test';
import {matchingTrips, routeCoverage} from '../public/watch-results.js';

const now = Date.parse('2026-12-12T09:00:00Z');
const firstDay = '2026-12-12';
const policy = {mode:'round', homes:['HGH'], destinations:['OSA'], direct_only:true,
 depart_start:'2027-06-01', depart_end:'2027-06-30', min_stay:3, max_stay:14,
 per_leg_budget_cny:800, budget_cny:1600};
const quote = (origin,destination,date,price) => ({
 origin,destination,date,price,currency:'CNY',stops:0,found_at:'2026-12-12T08:00:00Z'
});

test('monitor only shows the cheapest eligible trip for the selected departure day and route', () => {
 const fares = [
  quote('HGH','OSA','2027-06-30',720),
  quote('OSA','HGH','2027-07-04',690),
  quote('OSA','HGH','2027-07-06',580),
  quote('OSA','HGH','2027-07-16',100),
  quote('OSA','SHA','2027-07-06',200),
  quote('HGH','CJU','2027-06-30',250),
  quote('HGH','OSA','2027-05-30',230),
  {...quote('OSA','HGH','2027-07-06',180),found_at:'2026-12-10T08:00:00Z'}
 ];
 const [match,...others] = matchingTrips(fares,policy,{now,firstDay});
 assert.equal(others.length,0);
 assert.equal(match.price,1300);
 assert.equal(match.returnFare.date,'2027-07-06');
 assert.equal(matchingTrips(fares,{...policy,per_leg_budget_cny:700},{now,firstDay}).length,0);
});

test('coverage uses the specific outbound and return directions and failed months', () => {
 const file = {status:'partial',coverage_start:firstDay,
  coverage_by_route:{'HGH-OSA':'2027-12-31','OSA-HGH':'2028-01-14'},
  errors:[{route:'OSA-HGH',month:'2027-07-01'}]};
 assert.deepEqual(routeCoverage(file,policy,'HGH','OSA',firstDay),{status:'partial',missing:['2027-07']});
 assert.deepEqual(routeCoverage(file,{...policy,mode:'out'},'HGH','OSA',firstDay),{status:'complete',missing:[]});
 assert.deepEqual(routeCoverage(file,policy,'HGH','CJU',firstDay),{status:'uncovered',missing:['2027-06','2027-07']});
});

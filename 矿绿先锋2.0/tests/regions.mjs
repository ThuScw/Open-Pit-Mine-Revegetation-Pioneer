import {test} from 'node:test';
import assert from 'node:assert/strict';
import {readFileSync} from 'node:fs';
import {NO_ZONES, drawZones, loadRegions, rasterProjection, siteById} from '../web/regions.js';
import {briefSummary} from '../web/brief.js';

const read = path => JSON.parse(readFileSync(new URL('../data/'+path,import.meta.url),'utf8'));

test('the UI follows the design parent IDs and keeps historical grids separate',async()=>{
  const design=read('xilutian21/design_zones.geojson');
  const map=read('map_geometry.json');
  const before=JSON.stringify(design);
  const requests=[];
  const api=async path=>{
    requests.push(path);
    return {'/api/v21/zones':design,'/api/map':map}[path];
  };
  const [catalog,again]=await Promise.all([loadRegions(api),loadRegions(api)]);
  assert.equal(catalog,again);
  assert.equal(requests.length,2);
  const parents=read('xilutian21/design_zones_metadata.json').parent_areas;
  assert.equal(parents.length,5);
  assert.equal(catalog.sites.length,8);
  for(const parent of parents){
    const children=catalog.sites.filter(site=>site.parent===parent.id);
    assert.deepEqual(children.map(site=>site.id),parent.child_ids);
    assert.ok(children.every(site=>site.main && parent.name.startsWith(site.main)));
    assert.equal(children.reduce((sum,site)=>sum+site.area,0).toFixed(4),parent.area_ha.toFixed(4));
  }
  assert.deepEqual(catalog.cells.map(c=>c.id),['G1','G2','G3','G4','G5','G6']);
  assert.ok(catalog.cells.every(c=>!siteById(c.id)));
  assert.deepEqual(catalog.sites.filter(s=>!s.eligible).map(s=>s.id),
    ['road-w1200-e100','repair-works','north-w200-e2000']);
  assert.equal(JSON.stringify(design),before);
});

test('clean imagery has neither outlines nor invisible hit targets',()=>{
  assert.deepEqual(drawZones(null,()=>assert.fail('unexpected projection'),NO_ZONES),[]);
  assert.equal(siteById(NO_ZONES),undefined);
});

test('the local brief uses matched samples and preserves the location sensitivity',()=>{
  const {zones}=read('coverage/local_samples.json');
  for(const zone of Object.values(zones)){
    const comparison=zone.periods.find(p=>p.id==='local-october-2025-2026');
    const text=briefSummary({local:{label:zone.label,comparison,sensitivity:'位置复核'}});
    assert.ok(text.includes(zone.label)&&text.includes('位置复核'));
    assert.ok(text.includes(comparison.n+' 个配对像元'));
    assert.ok(text.includes(comparison.after_pct.toFixed(2)+'%'));
    assert.doesNotMatch(text,/公顷|仅定位/);
  }
});

test('the grid projection follows rotated and cropped imagery',()=>{
  const project=rasterProjection([[3,9],[8,8],[7,6],[2,7]],40,20,600,300);
  assert.deepEqual(project([3,9]),[40,20]);
  assert.deepEqual(project([7,6]),[640,320]);
  assert.deepEqual(project([5,7.5]),[340,170]);
});

test('a location-only project shows design area without reporting zero recovery',()=>{
  const data={scope:{eligible:false,zone:'北帮',design_ha:3.211},settings:{}};
  assert.match(briefSummary(data),/仅定位.*北帮.*3\.2110 公顷/);
  assert.doesNotMatch(briefSummary({...data,settings:{unit_id:'plot'}}),/仅定位/);
});

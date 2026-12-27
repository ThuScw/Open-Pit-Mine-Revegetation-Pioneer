import { test } from 'node:test';
import assert from 'node:assert/strict';
import { briefSummary } from '../web/brief.js';
import { greeningSummary } from '../web/greening.js';
import { mineFlora } from '../web/engineering23.js';

test('species blocks show names without attribution footers, including older data', () => {
  const profile = {scope:'抚顺西露天矿全矿',source:'项目组提供',
    names:['刺槐','柳树','山楂树','尖把梨','沙棘树','紫穗槐']};
  for (const overview of [true,false]) {
    const rendered = mineFlora(profile,overview);
    assert.match(rendered,/矿区主要树种/);
    for (const name of profile.names) assert.ok(rendered.includes(name));
    assert.doesNotMatch(rendered,/全矿|项目组提供|<small>|undefined/);
    assert.equal(rendered.includes('现场观测'),overview);
  }
});

test('the headline follows the selected scope, dates, and observed direction', () => {
  const headline = (before, after, area = 6) => briefSummary({
    snap: { common_ha: area, before: {mean: before}, after: {mean: after}, delta: {mean: after - before} }
  });
  assert.match(headline(61.98, 69.33), /6.00 公顷，平均植被盖度从 61.98% 升至 69.33%/);
  assert.match(headline(7, 0), /从 7.00% 降至 0.00%/);
  assert.match(headline(0, 0), /均为 0.00%/);
  assert.doesNotMatch(headline(7, 40, 0), /升至|降至|均为/);
  assert.match(briefSummary({spectral:{observed_ha:24}}), /24.00 公顷.*光谱变化/);
  assert.doesNotMatch(briefSummary({spectral:{observed_ha:0}}), /公顷|升至|降至/);
});

test('a plot report distinguishes a single observation, a comparison and a follow-up', () => {
  const first = {metrics:{valid_ha:2, mean_fvc_pct:0}};
  assert.match(greeningSummary({observations:[first]}), /平均植被盖度为 0.00%/);
  const pair = {observations:[first, {}],metrics:{common_valid_ha:1,delta_fvc_pp:-1.72}};
  assert.match(greeningSummary(pair), /下降 1.72 个百分点/);
  assert.doesNotMatch(greeningSummary(pair), /复查时/);
  pair.observations.push({});
  pair.metrics.retained_ha = 0;
  assert.match(greeningSummary(pair), /复查时仍保持复绿的面积为 0.00 公顷/);
  assert.doesNotMatch(greeningSummary({observations:[{},{}],metrics:{common_valid_ha:0}}), /下降|上升|NaN/);
});

// Run with node --test tests/phenology_view.mjs from the application directory.
import { test } from 'node:test';
import assert from 'node:assert/strict';
import { readFileSync } from 'node:fs';
import { mountPhenology } from '../web/phenology23.js';

test('all zone tables render, with the 604-cell comparison scoped to the south', async () => {
  const study = JSON.parse(readFileSync(new URL('../data/remote23/phenology/study.json', import.meta.url)));
  const elements = new Map();
  const view = { querySelector(selector) {
    if (!elements.has(selector)) elements.set(selector, {});
    return elements.get(selector);
  }};
  // Exercise the table view without rendering a canvas.
  const api = async url => url.includes('/map?') ? null : study;
  await mountPhenology(view, api, () => true);
  assert.equal(view.textContent, undefined, view.textContent);
  const scope = view.querySelector('[data-p="scope"]');
  const target = view.querySelector('[data-p="transfer"]');
  const south = study.experiment.scopes['south-w500-e3000'];
  const matrix = south.diagnosis.transition;
  const changed = south.multi.pairs - matrix.reduce((n, row, i) => n + row[i], 0);
  for (const id of Object.keys(study.transfer['2025'])) {
    scope.value = id;
    scope.onchange();
    const body = target.innerHTML;
    assert.doesNotMatch(body, /undefined|NaN/);
    assert.equal(body.includes('南帮植被分类'), id === 'south-w500-e3000');
    if (id === 'south-w500-e3000') {
      assert.match(body, /604 个固定像元/);
      assert.ok(body.includes(changed + ' 个位置换类'));
      assert.ok(body.includes('<details><summary>年度地类筛查</summary>'));
      assert.ok(body.includes('下载南帮逐像元表'));
      assert.ok(body.includes('低植被查全'));
    }
  }
});

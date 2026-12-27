// Browser checks for saved-preset list windowing and lazy Apply select hydration.
// Driven by tests/e2e/run.sh (env: CHROME_BIN, BASE_URL, DB_PATH, PYTHON_JSON, SHOTS_DIR).
import { BASE, ev, go, check, waitFor, errors, getFails, shutdown, send } from './harness.mjs';

const SQUARE = [
  { u: 100, v: 500, x: 0, y: 0 },
  { u: 900, v: 500, x: 28, y: 0 },
  { u: 900, v: 100, x: 28, y: 15 },
  { u: 100, v: 100, x: 0, y: 15 },
];

const created = [];
for (let i = 0; i < 25; i++) {
  const response = await fetch(BASE + '/api/presets', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify({ name: 'Window Preset ' + String(i).padStart(2, '0'), court_standard: 'FIBA', points: SQUARE }),
  });
  if (!response.ok) throw new Error('create preset failed: ' + response.status);
  created.push(await response.json());
}

try {
  console.log('=== Saved presets windowing and lazy Apply select ===');
  await go(BASE + '/#/g/1/setup');
  await waitFor(`document.querySelectorAll('.dd-presetrow').length === 20 && !!document.querySelector('[data-act="presets-toggle"]') && window.__hsNet().active === 0`, 15000);
  let s = await ev(`
    const rows = [...document.querySelectorAll('.dd-presetrow')].map((r) => Number(r.dataset.presetId));
    const select = document.querySelector('form[data-form="apply-preset"] select[name="preset_id"]');
    return {
      rows,
      more: document.querySelector('[data-act="presets-toggle"]')?.textContent,
      note: document.querySelector('.dd-presetmore .dd-formnote')?.textContent,
      lazy: !!select?.hasAttribute('data-lazy-preset'),
      options: select ? select.querySelectorAll('option').length : -1,
      value: select ? Number(select.value) : -1,
      selected: select ? Number(select.options[select.selectedIndex]?.value) : -1,
    };
  `);
  const expectedRecent = created.slice(-20).map((p) => p.id);
  check(JSON.stringify(s.rows) === JSON.stringify(expectedRecent) && s.more === 'Show all 25' && s.note === 'Showing 20 of 25 presets' &&
    s.lazy && s.options === 1 && s.value === created[0].id && s.selected === created[0].id,
    'Setup shows newest 20 preset rows with lazy single-option Apply select and correct default', s);

  await ev(`document.querySelector('[data-act="presets-toggle"]').click(); return true;`);
  await waitFor(`document.querySelectorAll('.dd-presetrow').length === 25 && document.querySelector('[data-act="presets-toggle"]')?.textContent === 'Show recent'`);
  await ev(`document.querySelector('[data-act="presets-toggle"]').click(); return true;`);
  await waitFor(`document.querySelectorAll('.dd-presetrow').length === 20 && document.querySelector('[data-act="presets-toggle"]')?.textContent === 'Show all 25'`);

  await send('Emulation.setFocusEmulationEnabled', { enabled: true });
  await ev(`
    const select = document.querySelector('form[data-form="apply-preset"] select[name="preset_id"]');
    select.focus();
    return true;
  `);
  await waitFor(`document.querySelector('form[data-form="apply-preset"] select[name="preset_id"]')?.querySelectorAll('option').length === 25`);
  s = await ev(`
    const select = document.querySelector('form[data-form="apply-preset"] select[name="preset_id"]');
    return { lazy: select.hasAttribute('data-lazy-preset'), options: select.querySelectorAll('option').length, value: Number(select.value) };
  `);
  check(!s.lazy && s.options === 25 && s.value === created[0].id, 'Focusing the lazy Apply select hydrates all presets and preserves the default selection', s);

  await ev(`
    const select = document.querySelector('form[data-form="apply-preset"] select[name="preset_id"]');
    select.value = String(${created[24].id});
    document.querySelector('form[data-form="apply-preset"] button[type="submit"]').click();
    return true;
  `);
  const applied = await waitFor(`HSApp.state.game?.camera_preset_id === ${created[24].id} && [...document.querySelectorAll('.toast')].some((t) => /Camera preset applied/.test(t.textContent || '')) && window.__hsNet().active === 0`, 15000);
  check(applied, 'Applying the newest preset after hydration updates game state without errors');
  await send('Emulation.setFocusEmulationEnabled', { enabled: false });

  await ev(`window.confirm = () => true; const btn = document.querySelector('[data-act="delete-preset"][data-id="${created[24].id}"]'); if (btn) btn.click(); return true;`);
  await waitFor(`document.querySelectorAll('.dd-presetrow').length === 20 && !document.querySelector('[data-act="delete-preset"][data-id="${created[24].id}"]') && document.querySelector('[data-act="presets-toggle"]')?.textContent === 'Show all 24' && window.__hsNet().active === 0`);
  s = await ev(`
    const rows = [...document.querySelectorAll('.dd-presetrow')].map((r) => Number(r.dataset.presetId));
    return {
      rows,
      label: document.querySelector('.dd-presetmore .dd-formnote')?.textContent,
      identity: !!document.querySelector('.dd-card[aria-label="Player identity"]'),
      video: !!document.querySelector('.dd-card[aria-label="Video and periods"]'),
    };
  `);
  check(s.rows.includes(created[4].id) && s.rows.includes(created[23].id) && s.rows.length === 20 &&
    s.label === 'Showing 20 of 24 presets' && s.identity && s.video,
    'Deleting an applied preset repaints only calibration card while keeping Identity/video and newest 20 rows', s);
} finally {
  await send('Emulation.setFocusEmulationEnabled', { enabled: false }).catch(() => {});
  await ev(`window.confirm = () => true; return true;`).catch(() => {});
  for (const preset of created) {
    await fetch(BASE + '/api/presets/' + preset.id, { method: 'DELETE' }).catch(() => {});
  }
}

console.log('\nPreset window errors: ' + errors.length);
errors.slice(0, 12).forEach((e) => console.log('  ' + e));
const failCount = getFails();
console.log(failCount ? `\nFAILURES: ${failCount}` : '\nALL PRESET WINDOW CHECKS PASSED');
shutdown(failCount || errors.length ? 1 : 0);

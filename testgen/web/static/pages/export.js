import { api, fill, attempt, button, h, icon, linkButton, plural, toast, today, when } from '../core.js';

const FORMATS = [['csv', 'Spreadsheet (CSV)', 'One row per test case. Opens in Excel, Numbers and Google Sheets.'], ['csv-steps', 'CSV for test tools', 'One row per step, so a case with several steps repeats its ID. Some test management tools import this layout.'], ['md', 'Markdown', 'Easy to read. Good for a wiki, a pull request or a ticket.'], ['json', 'JSON', 'For scripts and other tools.']];
const remembered = { format: 'csv' };

export default async function exporting(view, { query, reload }) {
  const { groups } = await api.get('/api/groups');
  const ready = groups.filter((g) => g.accepted_count);
  view.append(h('header', {}, h('h1', { tabindex: -1 }, 'Export'), h('p', {}, 'Download the cases you accepted. They also stay in the app.')));
  if (!ready.length) {
    view.append(h('div', { cls: 'empty' }, h('h2', {}, 'No accepted cases yet'), h('p', {}, 'Only cases you accept can be exported, so nothing unchecked reaches your team.'), linkButton(groups.length ? 'Start reviewing' : 'Generate test cases', groups.length ? '/review' : '/generate', { kind: 'primary' })));
    return;
  }
  const only = query.get('story');
  const fresh = ready.filter((g) => g.unexported_count);
  const chosen = new Set((ready.some((g) => g.id === only) ? ready.filter((g) => g.id === only) : fresh).map((g) => g.id));
  const summary = h('div', { 'aria-live': 'polite', cls: 'stack' });
  const download = button('Download', attempt(async () => {
    const name = `test-cases-${today()}${{ 'csv-steps': '-by-step.csv' }[remembered.format] || `.${remembered.format}`}`;
    await api.download('/api/export', { group_ids: [...chosen], format: remembered.format }, name);
    await reload();
    toast(`Download started: ${name}`);
  }), { kind: 'primary', name: 'export', id: 'download' });
  const update = () => {
    const picked = ready.filter((g) => chosen.has(g.id));
    const sum = (name) => picked.reduce((total, g) => total + g[name], 0);
    const waiting = sum('pending_count');
    download.disabled = !picked.length;
    fill(summary, h('p', { id: 'summary' }, picked.length ? `${plural(sum('accepted_count'), 'case')} from ${plural(picked.length, 'story', 'stories')}` : 'Choose at least one story.'), waiting ? h('p', { cls: 'note warm' }, icon('pending'), h('span', {}, `${plural(waiting, 'case')} still to review in ${picked.length === 1 ? 'this story' : 'these stories'} won't be included.`)) : '');
  };
  view.append(h('div', { cls: 'generate' },
    h('fieldset', {}, h('legend', { cls: 'label' }, 'Stories'), h('div', { cls: 'checks found' }, ready.map((g) => h('label', {}, h('input', { type: 'checkbox', checked: chosen.has(g.id), onchange: (e) => { chosen[e.target.checked ? 'add' : 'delete'](g.id); update(); } }), h('span', {}, h('b', {}, g.title), h('span', { cls: 'hint muted small' }, `${g.accepted_count} accepted. ${!g.exported_at ? 'Not exported yet.' : g.unexported_count ? `${g.unexported_count} new since ${when(g.exported_at)}.` : `Exported ${when(g.exported_at).toLowerCase()}.`}`)))))),
    h('div', { cls: 'panel stack options' }, h('fieldset', {}, h('legend', { cls: 'label' }, 'Format'), h('div', { cls: 'checks' }, FORMATS.map(([value, label, help]) => h('label', {}, h('input', { type: 'radio', name: 'format', value, checked: remembered.format === value, onchange: () => { remembered.format = value; } }), h('span', {}, h('b', {}, label), h('span', { cls: 'hint muted small' }, help)))))), summary, download)));
  update();
}

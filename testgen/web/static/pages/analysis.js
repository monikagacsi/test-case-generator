import { api, fill, button, h, linkButton, typeTag } from '../core.js';

const RANGES = [['8w', '8 weeks'], ['12m', '12 months'], ['all', 'All time']];
const SERIES = [['accepted', 'Accepted'], ['waiting', 'To review'], ['rejected', 'Rejected']];
const remembered = { range: '8w', table: false };

const label = (start, unit) => {
  const date = new Date(`${start}T12:00:00`);
  if (unit === 'year') return `${date.getFullYear()}`;
  return date.toLocaleDateString('en-GB', unit === 'week' ? { day: 'numeric', month: 'short' } : { month: 'short' });
};
const long = (start, unit) => (unit === 'week' ? `Week of ${label(start, unit)}` : unit === 'month' ? new Date(`${start}T12:00:00`).toLocaleDateString('en-GB', { month: 'long', year: 'numeric' }) : label(start, unit));

export default async function analysis(view, { reload }) {
  const data = await api.get(`/api/analysis?range=${remembered.range}`);
  const { totals: t, bars, unit } = data;
  const tip = h('div', { id: 'tip', hidden: true });
  const ranges = h('div', { cls: 'seg', role: 'group', 'aria-label': 'Time range' }, RANGES.map(([value, text]) => h('button', { type: 'button', id: `range-${value}`, 'aria-pressed': `${remembered.range === value}`, onclick: async () => { remembered.range = value; await reload(); document.getElementById(`range-${value}`)?.focus(); } }, text)));
  view.append(h('header', { cls: 'row wrap top' }, h('div', { cls: 'grow' }, h('h1', { tabindex: -1 }, 'Analysis'), h('p', {}, 'Counts the cases in your library now. Deleted cases are left out.')), ranges));
  if (!t.created) {
    const older = remembered.range !== 'all' && (await api.get('/api/groups')).groups.length > 0;
    view.append(h('div', { cls: 'empty' }, h('h2', {}, 'No cases in this period'), h('p', {}, older ? 'Your cases were created earlier.' : 'Numbers appear here once you generate test cases.'),
      older ? button('Show all time', () => { remembered.range = 'all'; reload(); }, { kind: 'primary' }) : linkButton('Generate test cases', '/generate', { kind: 'primary', name: 'plus' })));
    return;
  }
  view.append(h('dl', { cls: 'figures' }, [['created', 'Created'], ['accepted', 'Accepted'], ['edited', 'Edited by you'], ['rejected', 'Rejected'], ['waiting', 'To review']].map(([name, text]) => h('div', {}, h('dt', {}, text), h('dd', { id: `total-${name}` }, t[name])))));

  const chart = h('section', { cls: 'chart' });
  const draw = () => {
    const most = Math.max(...bars.map((b) => b.created));
    const say = (b) => `${long(b.start, unit)}: ${SERIES.map(([name, text]) => `${b[name]} ${text.toLowerCase()}`).join(', ')}`;
    const show = (event, text) => { tip.textContent = text; tip.hidden = false; const box = event.currentTarget.getBoundingClientRect(); const middle = box.left + box.width / 2; const right = middle + 20 + tip.offsetWidth < innerWidth; tip.style.left = `${Math.max(8, right ? middle + 20 : middle - 20 - tip.offsetWidth)}px`; tip.style.top = `${box.top + box.height / 2}px`; };
    const hide = () => { tip.hidden = true; };
    const bar = (b) => h('button', { type: 'button', cls: 'bar', 'aria-label': `${b.created} created. ${say(b)}`, onpointerenter: (e) => show(e, say(b)), onpointerleave: hide, onfocus: (e) => show(e, say(b)), onblur: hide }, b.created > 0 && h('span', {}, b.created), SERIES.toReversed().filter(([name]) => b[name]).map(([name]) => { const part = h('i', { cls: `c-${name}` }); part.style.height = `${Math.max(3, (b[name] / most) * 165)}px`; return part; }));
    fill(chart, h('div', { cls: 'row wrap chart-head' }, h('h2', { cls: 'grow' }, `Cases created each ${unit}`), SERIES.map(([name, text]) => h('span', { cls: 'key small' }, h('i', { cls: `c-${name}` }), text)), h('button', { type: 'button', cls: 'link-btn', id: 'as-table', onclick: () => { remembered.table = !remembered.table; draw(); document.getElementById('as-table').focus(); } }, remembered.table ? 'Show chart' : 'Show table')),
      ...(remembered.table ? [h('table', {}, h('thead', {}, h('tr', {}, h('th', {}, unit === 'week' ? 'Week of' : unit === 'month' ? 'Month' : 'Year'), h('th', { cls: 'num' }, 'Created'), SERIES.map(([, text]) => h('th', { cls: 'num' }, text)))), h('tbody', {}, bars.map((b) => h('tr', {}, h('td', {}, unit === 'week' ? label(b.start, unit) : long(b.start, unit)), h('td', { cls: 'num' }, b.created), SERIES.map(([name]) => h('td', { cls: 'num' }, b[name]))))))]
        : [h('div', { cls: 'plot' }, bars.map(bar)), h('div', { cls: 'ticks', 'aria-hidden': 'true' }, bars.map((b, i) => h('span', {}, bars.length > 14 && i % 3 ? '' : label(b.start, unit))))]));
  };
  draw();
  const m = data.most_corrected;
  const names = { functional: 'Functional', negative: 'Negative', edge: 'Edge', boundary: 'Boundary', api: 'API' };
  view.append(chart, tip, h('section', { cls: 'where' }, h('h2', {}, 'Where the AI needs your help'), h('p', { cls: 'muted' }, m ? `You changed or rejected ${names[m.type]} cases most often: ${m.corrected} of the ${m.reviewed} you reviewed.` : 'After you review 5 or more cases of one type, this shows which type needs the most correction.'),
    h('div', { cls: 'table-wrap', tabindex: 0, role: 'region', 'aria-label': 'Results for each type' }, h('table', { id: 'types' }, h('thead', {}, h('tr', {}, h('th', {}, 'Type'), ['Created', 'Accepted as written', 'Accepted after editing', 'Rejected', 'To review'].map((text) => h('th', { cls: 'num' }, text)))), h('tbody', {}, data.types.map((row) => h('tr', {}, h('td', {}, typeTag(row.type)), ['created', 'accepted_as_written', 'accepted_after_edit', 'rejected', 'waiting'].map((name) => h('td', { cls: 'num' }, row[name])))))))));
}

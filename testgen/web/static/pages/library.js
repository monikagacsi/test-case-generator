import { api, fill, ask, attempt, button, daysLeft, h, icon, linkButton, plural, toast, when } from '../core.js';

export default async function library(view, { go, query, reload }) {
  if (query.get('show') === 'deleted') return trash(view, { reload });
  const [{ groups }, bin] = await Promise.all([api.get('/api/groups'), api.get('/api/trash')]);
  let timer;
  const list = h('div', { 'aria-live': 'polite' });
  const search = h('input', { cls: 'input', type: 'search', id: 'search', 'aria-label': 'Search stories and cases', placeholder: 'Search stories and cases', oninput: () => { clearTimeout(timer); timer = setTimeout(attempt(find), 200); } });
  const find = async () => { const q = search.value; const result = await api.get(`/api/groups?q=${encodeURIComponent(q)}`); if (q === search.value) draw(result.groups, q); };

  const rename = attempt(async (g) => {
    const name = h('input', { cls: 'input', id: 'new-name', value: g.title, maxlength: 200 });
    if (!await ask({ title: 'Rename this story', body: [h('label', { cls: 'field' }, h('span', {}, 'Name'), name)], actions: [{ label: 'Rename', value: true }] })) return;
    await api.patch(`/api/groups/${g.id}`, { title: name.value });
    await find();
    toast('Renamed.');
  });
  const remove = attempt(async (g) => {
    if (g.unexported_count) {
      const choice = await ask({ title: 'Delete before exporting?', body: [h('p', {}, `“${g.title}” has ${plural(g.unexported_count, 'accepted case')} you haven't exported. After 30 days in Recently deleted, ${g.unexported_count === 1 ? 'it is' : 'they are'} gone for good.`)],
        actions: [{ label: 'Delete anyway', value: 'delete', kind: 'danger' }, { label: 'Export first', value: 'export' }] });
      if (choice === 'export') return go(`/export?story=${g.id}`);
      if (choice !== 'delete') return;
    }
    await api.del(`/api/groups/${g.id}`);
    await reload();
    toast(`“${g.title}” moved to Recently deleted.`, { action: 'Undo', run: attempt(async () => { await api.post('/api/trash/restore', { kind: 'story', id: g.id }); reload(); }) });
  });

  function draw(found, q = '') {
    if (!found.length) return fill(list, h('div', { cls: 'empty' }, h('h2', {}, `Nothing matches “${q}”`), h('p', {}, 'Search looks at story names, story text, and the titles and steps of cases.')));
    fill(list, h('div', { cls: 'table-wrap' }, h('table', { id: 'stories' }, h('thead', {}, h('tr', {}, h('th', {}, 'Story'), h('th', { cls: 'wide-only' }, 'From'), h('th', { cls: 'num wide-only' }, 'Cases'), h('th', { cls: 'num' }, 'To review'), ['Created', 'Exported'].map((t) => h('th', { cls: 'wide-only' }, t)), h('th', {}, h('span', { cls: 'sr' }, 'Actions')))),
      h('tbody', {}, found.map((g) => h('tr', {}, h('td', { cls: 'story-cell' }, h('a', { href: `/review/${g.id}` }, g.title)), h('td', { cls: 'muted wide-only' }, g.origin || (g.kind === 'api' ? 'API file' : 'Earlier version')), h('td', { cls: 'num wide-only' }, g.case_count), h('td', { cls: 'num' }, g.pending_count || 'None'), h('td', { cls: 'date wide-only' }, when(g.created_at)), h('td', { cls: 'date wide-only' }, when(g.exported_at)),
        h('td', { cls: 'tools' }, h('button', { type: 'button', cls: 'mini', 'aria-label': `Rename ${g.title}`, title: 'Rename', onclick: () => rename(g) }, icon('pencil')), h('a', { cls: 'mini', href: `/export?story=${g.id}`, 'aria-label': `Export ${g.title}`, title: 'Export' }, icon('export')), h('button', { type: 'button', cls: 'mini', 'aria-label': `Delete ${g.title}`, title: 'Delete', onclick: () => remove(g) }, icon('bin')))))))));
  }

  view.append(h('header', {}, h('h1', { tabindex: -1 }, 'Library'), h('p', {}, "Every story you've generated tests for, and all their cases. They stay here until you delete them.")));
  if (groups.length || bin.items.length) view.append(h('div', { cls: 'row wrap library-bar' }, groups.length > 0 && search, h('span', { cls: 'grow' }), linkButton(`Recently deleted (${bin.items.length})`, '/library?show=deleted', { name: 'bin' })));
  view.append(list);
  if (groups.length) draw(groups); else list.append(h('div', { cls: 'empty' }, h('h2', {}, 'Your library is empty'), h('p', {}, 'Stories appear here as soon as their first test cases are written.'), linkButton('Generate test cases', '/generate', { kind: 'primary', name: 'plus' })));
  return () => clearTimeout(timer);
}

async function trash(view, { reload }) {
  const { items, days } = await api.get('/api/trash');
  const restore = attempt(async (item) => { await api.post('/api/trash/restore', { kind: item.kind, id: item.id }); await reload(); toast(`“${item.title}” is back.`); });
  const erase = attempt(async (item) => {
    if (!await ask({ title: 'Delete this for good?', body: [h('p', {}, `“${item.title}” can't be brought back after this.`)], actions: [{ label: 'Delete for good', value: true, kind: 'primary danger' }] })) return;
    await api.post('/api/trash/erase', { kind: item.kind, id: item.id });
    await reload();
    toast('Deleted for good.');
  });
  view.append(h('header', {}, h('p', {}, h('a', { href: '/library' }, 'Back to Library')), h('h1', { tabindex: -1 }, 'Recently deleted'), h('p', {}, `Things you delete wait here for ${days} days, then they are gone for good.`)),
    items.length ? h('ul', { cls: 'lines', id: 'deleted' }, items.map((item) => h('li', { cls: 'wrap' }, h('div', { cls: 'grow' }, h('h2', {}, item.title), h('p', { cls: 'muted small' }, `${item.detail}. ${plural(daysLeft(item.deleted_at, days), 'day')} left.`)), h('button', { type: 'button', cls: 'btn', 'aria-label': `Restore ${item.title}`, onclick: () => restore(item) }, icon('undo'), 'Restore'), h('button', { type: 'button', cls: 'btn quiet danger', 'aria-label': `Delete for good: ${item.title}`, onclick: () => erase(item) }, 'Delete for good'))))
      : h('div', { cls: 'empty' }, h('h2', {}, 'Nothing here'), h('p', {}, 'Deleted stories and cases can be restored from this page.')));
}

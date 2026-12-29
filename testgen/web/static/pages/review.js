import { api, fill, ask, attempt, button, h, icon, linkButton, plural, PROVIDERS, STATUS, statusTag, toast, TYPES, typeTag } from '../core.js';
import { watch, withConsent } from '../job.js';

const STORY_TYPES = ['functional', 'negative', 'edge', 'boundary'];
const remembered = { filter: 'all', mode: 'cases' };

export default async function review(view, { go, params, query, refreshCount }) {
  const { groups } = await api.get('/api/groups');
  const target = params[0] || (groups.find((g) => g.pending_count) || groups[0])?.id;
  if (!target) {
    view.className = 'page';
    view.append(h('div', { cls: 'empty' }, h('h1', { tabindex: -1 }, 'Nothing to review yet'), h('p', {}, 'Test cases appear here after you generate them.'), linkButton('Generate test cases', '/generate', { kind: 'primary', name: 'plus' })));
    return;
  }
  const { group, cases } = await api.get(`/api/groups/${encodeURIComponent(target)}`);
  if (query.get('view') === 'coverage') remembered.mode = 'coverage';
  let current = cases.find((c) => c.id === query.get('case')) || cases.find((c) => c.status === 'pending') || cases[0];
  let busy = false;
  const narrow = matchMedia('(max-width: 1180px)');
  let stale = false;
  let pressed = false;
  // Changes are saved one after another, so a quick second one never overwrites the first.
  let queue = Promise.resolve();
  const inOrder = (work) => { const next = queue.then(work); queue = next.catch(() => {}); return next; };

  const waiting = () => cases.filter((c) => c.status === 'pending').length;
  const shown = () => cases.filter((c) => remembered.filter === 'all' || c.status === remembered.filter || c === current);
  const at = (item) => `/api/cases/${item.id}`;

  function replace(updated) {
    const index = cases.findIndex((c) => c.id === updated.id);
    if (index < 0) { cases.push(updated); cases.sort((a, b) => a.id.localeCompare(b.id, 'en', { numeric: true })); } else cases[index] = updated;
    if (current?.id === updated.id) current = updated;
  }
  // Flags on other cases can change too, for example when a duplicate is removed.
  async function sync() {
    const fresh = await api.get(`/api/groups/${encodeURIComponent(target)}`);
    cases.splice(0, cases.length, ...fresh.cases);
    current = cases.find((c) => c.id === current?.id) || cases[0];
  }

  function draw({ focus } = {}) {
    groups.find((g) => g.id === group.id).pending_count = waiting();
    stale = false;
    if (remembered.mode === 'coverage') drawCoverage(); else drawCases();
    if (focus) document.querySelector(focus)?.focus({ preventScroll: true });
  }

  const tabs = () => h('div', { cls: 'seg', role: 'group', 'aria-label': 'View' }, [['cases', 'Cases', 'list'], ['coverage', 'Coverage', 'grid']].map(([mode, label, name]) => h('button', { type: 'button', id: `view-${mode}`, 'aria-pressed': `${remembered.mode === mode}`, onclick: () => { remembered.mode = mode; draw({ focus: `#view-${mode}` }); } }, icon(name), label)));
  const storyPicker = () => groups.length > 1 && h('label', { cls: 'field' }, h('span', { cls: 'sr' }, 'Story'), h('select', { cls: 'input story-picker', id: 'story-picker', value: group.id, onchange: (e) => go(`/review/${e.target.value}`) },
    groups.map((g) => h('option', { value: g.id }, g.pending_count ? `${g.title} (${g.pending_count} to review)` : g.title))));

  // Cases

  function drawCases() {
    view.className = 'review';
    const scroll = view.querySelector('.queue ul')?.scrollTop || 0;
    const left = waiting();
    fill(view, 
      h('div', { cls: 'queue' }, h('header', { cls: 'stack' }, h('div', {}, h('h1', { cls: 'queue-title', tabindex: -1 }, group.title), h('p', { cls: 'muted small', id: 'left' }, left ? `${left} of ${cases.length} to review` : `All ${cases.length} reviewed`)), storyPicker(),
        h('div', { cls: 'row wrap' }, tabs(), h('label', {}, h('span', { cls: 'sr' }, 'Show'), h('select', { cls: 'input filter', id: 'filter', value: remembered.filter, onchange: (e) => { remembered.filter = e.target.value; if (e.target.value !== 'all') current = cases.find((c) => c.status === e.target.value) || current; draw({ focus: '#filter' }); } },
          h('option', { value: 'all' }, 'All'), Object.entries(STATUS).map(([value, label]) => h('option', { value }, label)))))),
      h('ul', {}, shown().map((c) => h('li', {}, h('button', { type: 'button', 'data-case': c.id, 'aria-current': c === current && 'true', onclick: () => open(c, { focus: `[data-case="${c.id}"]` }) }, h('b', {}, c.title), h('span', { cls: 'meta' }, typeTag(c.type), statusTag(c.status), c.notes.length > 0 && h('span', { cls: 'status' }, icon('flag'), 'Check')))))),
      h('p', { cls: 'keys muted small' }, h('span', {}, h('kbd', {}, 'J'), ' next'), h('span', {}, h('kbd', {}, 'K'), ' back'), h('span', {}, h('kbd', {}, 'U'), ' undo'))),
      ...(current ? (narrow.matches ? [detail(current, source(current))] : [detail(current), source(current)]) : [h('div', { cls: 'empty page' }, h('h2', {}, 'No cases left in this story'), linkButton('Open Library', '/library'))]));
    view.querySelector('.queue ul').scrollTop = scroll;
    view.querySelector('.queue [aria-current]')?.scrollIntoView({ block: 'nearest' });
  }

  function open(item, options) { current = item; draw(options); view.querySelector('.detail .body')?.scrollTo(0, 0); }

  function detail(item, below) {
    const assumptions = item.preconditions.filter((p) => /^assumption:/i.test(p));
    const save = (change) => attempt(() => inOrder(async () => {
      const now = cases.find((c) => c.id === item.id);
      const { title, type, priority, preconditions, steps, test_data } = now;
      replace(await api.put(at(item), { title, type, priority, preconditions, steps, test_data, ...change(now) }));
      await sync();
      refreshCount();
      if (now.status !== 'pending') toast('Saved. This case needs your review again.', { action: 'Undo', run: () => undo(item.id) });
      return true;
    }))();
    const swap = (list, index, value) => list.map((old, i) => (i === index ? value : old));
    const without = (list, index) => list.filter((_, i) => i !== index);
    const pick = (label, id, value, choices, change) => h('label', { cls: 'row' }, h('span', { cls: 'muted small' }, label), h('select', { cls: 'input slim', id, value, onchange: async (e) => { await save(() => change(e.target.value)); draw({ focus: `#${id}` }); } }, choices.map(([v, l]) => h('option', { value: v }, l))));
    const last = item.steps.length === 1;

    return h('div', { cls: 'detail' }, h('div', { cls: 'body' },
      h('div', { cls: 'row wrap tags' }, typeTag(item.type), statusTag(item.status), h('span', { cls: 'muted small' }, item.id), item.edited && h('span', { cls: 'status', id: 'edited' }, icon('pencil'), 'Edited by you'), item.exported && h('span', { cls: 'status' }, icon('export'), 'Exported')),
      h('h2', { cls: 'case-title' }, editable(item.title, 'Title', (title) => save(() => ({ title })))),
      h('p', { cls: 'muted small' }, 'Anything with a dashed line can be edited. Click it and type.'),
      (item.notes.length > 0 || assumptions.length > 0) && h('div', { cls: 'stack notes' },
        item.notes.map((note) => h('p', { cls: 'note warm' }, icon('flag'), h('span', {}, note.text, note.case && cases.some((c) => c.id === note.case) && [' ', h('button', { type: 'button', cls: 'link-btn', onclick: () => open(cases.find((c) => c.id === note.case)) }, `Open ${note.case}`)]))),
        assumptions.length > 0 && h('p', { cls: 'note' }, icon('info'), h('span', {}, 'The story left something open, so the AI made an assumption. Check it below.'))),
      item.api && h('p', { cls: 'request' }, h('code', {}, `${item.api.method} ${item.api.path}`), ` should return ${item.api.expected_status}`),
      h('section', {}, h('h2', {}, 'Before you start'),
        h('ul', { cls: 'criteria plain' }, item.preconditions.map((text, i) => h('li', {}, editable(text, `Precondition ${i + 1}`, (value) => save((now) => ({ preconditions: value ? swap(now.preconditions, i, value) : without(now.preconditions, i) })), { empty: true })))),
        adder('Add a precondition', (value) => save((now) => ({ preconditions: [...now.preconditions, value] })))),
      h('section', {}, h('h2', {}, 'Steps'),
        h('table', { cls: 'steps' }, h('thead', {}, h('tr', {}, h('th', {}, h('span', { cls: 'sr' }, 'Number')), h('th', {}, 'Action'), h('th', {}, 'Expected behavior'), h('th', {}, h('span', { cls: 'sr' }, 'Remove')))),
          h('tbody', {}, item.steps.map((step, i) => h('tr', {}, h('td', {}, i + 1),
            h('td', {}, editable(step.action, `Step ${i + 1}`, (action) => save((now) => ({ steps: swap(now.steps, i, { ...now.steps[i], action }) })))),
            h('td', {}, editable(step.expected, `Expected result ${i + 1}`, (expected) => save((now) => ({ steps: swap(now.steps, i, { ...now.steps[i], expected }) })))),
            h('td', {}, !last && h('button', { type: 'button', cls: 'mini', 'aria-label': `Remove step ${i + 1}`, onclick: async () => { if (!await save((now) => ({ steps: without(now.steps, i) }))) return; draw({ focus: '#add-step' }); toast('Step removed.', { action: 'Undo', run: () => undo(item.id) }); } }, icon('bin'))))))),
        stepAdder((step) => save((now) => ({ steps: [...now.steps, step] })))),
      h('section', {}, h('h2', {}, 'Test data'),
        item.test_data.length > 0 && h('table', { cls: 'data' }, h('thead', { cls: 'sr' }, h('tr', {}, h('th', {}, 'Name'), h('th', {}, 'Value'))), h('tbody', {}, item.test_data.map((d, i) => h('tr', {},
          h('td', {}, editable(d.name, `Data name ${i + 1}`, (name) => save((now) => ({ test_data: name ? swap(now.test_data, i, { ...now.test_data[i], name }) : without(now.test_data, i) })), { empty: true })),
          h('td', {}, editable(d.value, `Value of ${d.name}`, (value) => save((now) => ({ test_data: swap(now.test_data, i, { ...now.test_data[i], value }) })), { empty: true })))))),
        dataAdder((d) => save((now) => ({ test_data: [...now.test_data, d] })))),
      h('section', { cls: 'row wrap' }, !item.api && pick('Type', 'edit-type', item.type, STORY_TYPES.map((t) => [t, TYPES[t]]), (type) => ({ type })), pick('Priority', 'edit-priority', item.priority, [['high', 'High'], ['medium', 'Medium'], ['low', 'Low']], (priority) => ({ priority }))), below),
    h('div', { cls: 'actions' }, actionButtons(item)));
  }

  function actionButtons(item) {
    const accept = button(['Accept ', h('kbd', { 'aria-hidden': 'true' }, 'A')], () => decide('accepted'), { kind: item.status === 'accepted' ? '' : 'primary', name: 'accepted', id: 'accept', disabled: item.status === 'accepted', 'aria-keyshortcuts': 'a' });
    const reject = button(['Reject ', h('kbd', { 'aria-hidden': 'true' }, 'R')], () => decide('rejected'), { name: 'rejected', id: 'reject', disabled: item.status === 'rejected', 'aria-keyshortcuts': 'r' });
    return [accept, reject, h('span', { cls: 'grow' }), button('Delete', remove, { name: 'bin', kind: 'quiet danger', id: 'delete' })];
  }

  const lastChanged = [];
  const guard = (work) => attempt(async (...args) => { if (busy) return; busy = true; try { await inOrder(() => work(...args)); } finally { busy = false; } });

  const decide = guard(async (status) => {
    const item = current;
    if (!item || item.status === status) return;
    const order = shown();
    replace(await api.post(`${at(item)}/status`, { status }));
    lastChanged.push(item.id);
    const after = order.slice(order.indexOf(item) + 1).concat(order).map((c) => cases.find((n) => n.id === c.id)).find((c) => c?.status === 'pending') || cases.find((c) => c.status === 'pending');
    refreshCount();
    if (after) { open(after); toast(`${item.id} ${status}.`, { action: 'Undo', run: () => undo(item.id) }); } else { draw(); allDone(item.id); }
    view.querySelector('#accept:not(:disabled), #reject:not(:disabled)')?.focus({ preventScroll: true });
  });

  const undo = guard(async (id = lastChanged.pop()) => {
    if (!id) return toast('Nothing to undo.');
    if (lastChanged.at(-1) === id) lastChanged.pop();
    const item = await api.post(`/api/cases/${id}/undo`);
    replace(item);
    await sync();
    current = cases.find((c) => c.id === id) || current;
    draw();
    refreshCount();
    toast('Undone.');
  });

  const remove = guard(async () => {
    const item = current;
    if (item.status === 'accepted' && !item.exported) {
      const sure = await ask({ title: 'Delete an accepted case?', body: [h('p', {}, "You accepted this case but haven't exported it. It stays in Recently deleted for 30 days.")], actions: [{ label: 'Delete', value: true, kind: 'primary danger' }] });
      if (!sure) return;
    }
    const order = shown();
    const index = order.indexOf(item);
    const neighbour = (order[index + 1] || order[index - 1])?.id;
    await api.del(at(item));
    lastChanged.push(item.id);
    await sync();
    current = cases.find((c) => c.id === neighbour) || cases[0];
    draw({ focus: '#delete' });
    refreshCount();
    toast(`${item.id} moved to Recently deleted.`, { action: 'Undo', run: () => undo(item.id) });
  });

  async function allDone(id) {
    const kept = cases.filter((c) => c.status === 'accepted').length;
    const next = (await api.get('/api/groups')).groups.find((g) => g.pending_count && g.id !== group.id);
    const choice = await ask({ title: 'This story is reviewed', cancel: 'Stay here', body: [h('p', {}, `You accepted ${kept} of ${cases.length}.`), next && h('p', {}, `Next: ${next.title}, with ${plural(next.pending_count, 'case')} to review.`)],
      actions: [{ label: 'Undo last', value: 'undo', kind: 'quiet' }, kept && { label: 'Export', value: 'export', kind: next ? '' : 'primary' }, next && { label: 'Next story', value: 'next' }].filter(Boolean) });
    if (choice === 'undo') undo(id);
    if (choice === 'export') go(`/export?story=${group.id}`);
    if (choice === 'next') go(`/review/${next.id}`);
  }

  // Editing in place

  function editable(text, label, save, { empty = false } = {}) {
    const node = h('span', { cls: 'edit', role: 'button', tabindex: 0, 'aria-label': `Edit ${label.toLowerCase()}: ${text || 'empty'}`, 'data-edit': label }, text || '(empty)');
    const begin = () => {
      const box = h('textarea', { cls: 'edit-box', 'aria-label': label, rows: 1, value: text });
      const grow = () => { box.style.height = 'auto'; box.style.height = `${box.scrollHeight}px`; };
      let closed = false;
      const close = async (keep, refocus) => {
        if (closed) return;
        closed = true;
        const value = box.value.trim();
        if (keep && value !== text && (value || empty)) {
          const saved = await save(value);
          // Wait for a mouse button to come up, so a click in progress still reaches its target.
          if (pressed) await new Promise((done) => { document.addEventListener('pointerup', () => setTimeout(done), { once: true }); });
          const other = document.querySelector('.edit-box:focus, .adder :focus');
          if (!saved && (!other || other === box)) {
            // Keep the words that were refused, so they can be corrected.
            closed = false;
            box.focus();
          } else if (other && other !== box) {
            stale = true;
            if (box.isConnected) box.replaceWith(editable(saved ? value : text, label, save, { empty }));
          } else {
            const alone = refocus || document.activeElement === document.body || document.activeElement === box;
            draw({ focus: alone ? `[data-edit="${CSS.escape(label)}"]` : null });
          }
          return;
        }
        box.replaceWith(node);
        if (stale) draw({ focus: refocus ? `[data-edit="${CSS.escape(label)}"]` : null });
        else if (refocus) node.focus();
        if (keep && !value && !empty) toast(`${label} can't be empty.`, { error: true });
      };
      box.addEventListener('input', grow);
      box.addEventListener('blur', () => close(true, false));
      box.addEventListener('keydown', (event) => {
        if (event.key === 'Enter' && !event.shiftKey && !event.isComposing) { event.preventDefault(); close(true, true); }
        if (event.key === 'Escape') { event.preventDefault(); close(false, true); }
      });
      node.replaceWith(box);
      grow();
      box.focus();
      box.setSelectionRange(text.length, text.length);
    };
    node.addEventListener('click', begin);
    node.addEventListener('keydown', (event) => { if (event.key === 'Enter' || event.key === ' ') { event.preventDefault(); begin(); } });
    return node;
  }

  function form(label, id, fields, build) {
    const holder = h('div', {});
    const closed = () => { fill(holder, button(label, opened, { kind: 'quiet add', name: 'plus', id })); };
    const opened = () => {
      const inputs = fields.map((f) => h('input', { cls: 'input', 'aria-label': f, placeholder: f, required: true }));
      const entry = h('form', { cls: 'row wrap adder', onsubmit: async (e) => { e.preventDefault(); if (await build(...inputs.map((i) => i.value.trim()))) draw({ focus: `#${id}` }); }, onkeydown: (e) => { if (e.key === 'Escape') { closed(); holder.firstChild.focus(); } } }, inputs, h('button', { cls: 'btn primary' }, 'Add'), button('Cancel', () => { closed(); holder.firstChild.focus(); }));
      fill(holder, entry);
      inputs[0].focus();
    };
    closed();
    return holder;
  }
  const adder = (label, save) => form(label, 'add-precondition', ['Precondition'], save);
  const stepAdder = (save) => form('Add a step', 'add-step', ['Action', 'Expected behavior'], (action, expected) => save({ action, expected }));
  const dataAdder = (save) => form('Add test data', 'add-data', ['Name', 'Value'], (name, value) => save({ name, value }));

  // The part of the story a case checks

  function source(item) {
    const choose = (number) => attempt(async () => { replace(await inOrder(() => api.post(`${at(item)}/criterion`, { criterion: number }))); lastChanged.push(item.id); draw({ focus: `#req-${number || 0}` }); });
    const option = (number, text) => {
      const on = (item.criterion || 0) === number;
      return h('li', {}, h('button', { type: 'button', cls: 'req', id: `req-${number}`, 'aria-pressed': `${on}`, onclick: on ? undefined : choose(number || null) }, h('i', { cls: 'dot' }), h('span', {}, text)));
    };
    const list = group.criteria.length > 0 && (group.kind === 'api'
      ? h('p', {}, group.criteria[item.criterion - 1] || 'Unknown endpoint')
      : h('ul', { 'aria-label': 'Requirement this case checks' }, group.criteria.map((text, i) => option(i + 1, text)), option(0, 'Not linked to a requirement')));
    const panel = h('aside', { cls: 'source stack', 'aria-label': 'What this checks' }, h('h2', {}, 'What this checks'), list,
      group.kind !== 'api' && group.criteria.length > 0 && h('p', { cls: 'muted small' }, 'Wrong? Choose the right one.'),
      group.story_text ? h('details', { open: !group.criteria.length }, h('summary', {}, group.kind === 'api' ? 'All endpoints' : 'Full story'), h('pre', {}, group.story_text)) : h('p', { cls: 'muted' }, "The original story wasn't saved with these cases."));
    panel.style.setProperty('--tint', `var(--${item.type})`);
    return panel;
  }

  // Coverage

  function drawCoverage() {
    view.className = 'page';
    const types = group.kind === 'api' ? ['api'] : STORY_TYPES;
    const unlinked = cases.filter((c) => !c.criterion || c.criterion > group.criteria.length);
    const start = (c) => { remembered.mode = 'cases'; remembered.filter = 'all'; open(c, { focus: '#accept' }); };
    const chip = (c) => h('button', { type: 'button', cls: `chip ${c.status}`, 'aria-label': `${c.id}, ${STATUS[c.status]}: ${c.title}`, title: c.title, onclick: () => start(c) }, icon(c.status), c.id);
    const cell = (type, number) => {
      const here = cases.filter((c) => c.type === type && c.criterion === number);
      const live = here.some((c) => c.status !== 'rejected');
      return h('td', { cls: here.length ? type : 'none' }, here.map(chip), !live && h('div', {}, !here.length && 'No test ', group.kind === 'story' && h('button', { type: 'button', cls: 'link-btn', 'aria-label': `Add one ${TYPES[type].toLowerCase()} test for: ${group.criteria[number - 1]}`, onclick: () => addTest(type, number) }, 'Add one')));
    };
    fill(view, 
      h('header', { cls: 'row wrap top' }, h('div', { cls: 'grow' }, h('h1', { tabindex: -1 }, group.title), h('p', {}, group.kind === 'api' ? 'Which endpoints have tests.' : "Which parts of the story have tests, and which don't.")), storyPicker(), tabs()),
      group.criteria.length ? [unlinked.length === cases.length && cases.length > 0 && h('p', { cls: 'note warm unlinked-note' }, icon('info'), h('span', {}, "These cases aren't linked to the story's requirements yet, so the table can't show what they cover. Open a case below and choose what it checks.")),
      h('div', { cls: 'table-wrap', tabindex: 0, role: 'region', 'aria-label': 'Coverage' }, h('table', { cls: 'matrix' }, h('thead', {}, h('tr', {}, h('th', {}, group.kind === 'api' ? 'Endpoint' : 'What the story asks for'), types.map((t) => h('th', { scope: 'col' }, typeTag(t))))),
        h('tbody', {}, group.criteria.map((text, i) => h('tr', {}, h('th', { scope: 'row' }, text), types.map((t) => cell(t, i + 1))))))),
      group.kind === 'story' && h('p', { cls: 'muted after' }, "An empty box isn't always a problem. Not every requirement needs every type of test."),
      unlinked.length > 0 && h('section', { cls: 'after' }, h('h2', {}, 'Not linked to a requirement'), h('p', { cls: 'muted' }, 'Open a case to choose what it checks.'), h('ul', { cls: 'lines', id: 'unlinked' }, unlinked.map((c) => h('li', { cls: 'wrap' }, typeTag(c.type), h('button', { type: 'button', cls: 'link-btn grow', onclick: () => start(c) }, c.title), statusTag(c.status)))))]
        : [h('div', { cls: 'empty' }, h('h2', {}, 'Coverage needs a list of requirements'), h('p', {}, 'No “Acceptance criteria” list was found in this story, so there is nothing to compare the tests with. The cases themselves are not affected.'))]);
  }

  const addTest = attempt(async (type, number) => {
    const { providers, default: standard } = await api.get('/api/models');
    const ready = providers.filter((p) => !p.problem);
    if (!ready.length) return toast('No AI model is ready. Set one up first.', { error: true, action: 'Open AI models', run: () => go('/models') });
    const choice = h('select', { cls: 'input', id: 'gap-model', value: ready.find((p) => p.id === standard)?.id || ready[0].id }, ready.map((p) => h('option', { value: p.id }, `${PROVIDERS[p.id]} (${p.model})`)));
    const yes = await ask({ title: `Add ${type === 'edge' ? 'an' : 'a'} ${TYPES[type].toLowerCase()} test`, body: [h('p', {}, group.criteria[number - 1]), h('label', { cls: 'field' }, h('span', {}, 'AI model'), choice)], actions: [{ label: 'Generate', value: true }] });
    if (!yes) return;
    const job = await withConsent(`/api/groups/${group.id}/generate`, { type, criterion: number, provider: choice.value });
    if (job) watch(job);
  });

  // Shortcuts never fire while typing or while a dialog is open

  const keys = (event) => {
    if (event.metaKey || event.ctrlKey || event.altKey || event.repeat || remembered.mode !== 'cases' || document.querySelector('dialog[open]')) return;
    if (event.target.closest('input, textarea, select')) return;
    const order = shown();
    const index = order.indexOf(current);
    const run = { a: () => decide('accepted'), r: () => decide('rejected'), u: () => undo(), j: () => order[index + 1] && open(order[index + 1]), k: () => order[index - 1] && open(order[index - 1]) }[event.key.toLowerCase()];
    if (run) { event.preventDefault(); run(); }
  };
  const press = () => { pressed = true; };
  const release = () => { pressed = false; };
  const listeners = [['keydown', keys], ['pointerdown', press], ['pointerup', release], ['pointercancel', release]];
  for (const [name, listener] of listeners) document.addEventListener(name, listener, true);
  const resized = () => draw();
  narrow.addEventListener('change', resized);
  draw();
  return () => { narrow.removeEventListener('change', resized); for (const [name, listener] of listeners) document.removeEventListener(name, listener, true); };
}

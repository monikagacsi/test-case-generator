import { api, fill, ApiError, attempt, button, h, icon, plural, PROVIDERS, TYPE_HELP, TYPES } from '../core.js';
import { watch, withConsent } from '../job.js';

const SAMPLE = `As a customer, I want to lock my account after several failed logins, so that nobody can guess my password.

Acceptance criteria:
- The account locks after 5 wrong passwords in a row.
- A locked account shows a message that it opens again after 30 minutes.
- A successful login resets the counter to zero.`;
const MAX_FILE = 2_500_000;
const TYPE_ORDER = ['functional', 'negative', 'edge', 'boundary'];

// Kept while the app is open, so looking at another page never loses a draft.
const draft = { mode: 'paste', title: '', text: '', file: null, types: new Set(TYPE_ORDER), count: 8, provider: '', unchecked: new Set() };

export default async function generate(view, { query }) {
  const { providers, default: standard } = await api.get('/api/models');
  if (query.get('sample') && !draft.text) Object.assign(draft, { mode: 'paste', text: SAMPLE });
  if (!providers.some((p) => p.id === draft.provider && !p.problem)) {
    draft.provider = (providers.find((p) => p.id === standard && !p.problem) || providers.find((p) => !p.problem) || { id: '' }).id;
  }
  let found = null;
  let asked = 0;
  let timer;

  const input = h('div', { cls: 'stack' });
  const preview = h('section', { 'aria-live': 'polite', cls: 'stack', id: 'found' });
  const options = h('div', { cls: 'panel stack options' });
  const problem = h('div', { 'aria-live': 'assertive' });
  const start = button('Generate test cases', attemptHere(run), { kind: 'primary', name: 'plus', id: 'start' });
  const say = (text) => fill(problem, ...(text ? [h('p', { cls: 'note error' }, icon('flag'), h('span', {}, text))] : []));

  function attemptHere(work) {
    return async () => {
      start.disabled = true;
      try { say(''); await work(); } catch (error) {
        if (!(error instanceof ApiError)) throw error;
        say(error.message);
      } finally { start.disabled = false; }
    };
  }

  const payload = () => (draft.mode === 'paste'
    ? { kind: 'text', title: draft.title, content: draft.text }
    : { kind: draft.file.kind, content: draft.file.content, filename: draft.file.name });

  // Reading the input happens on this computer. Nothing is sent to an AI yet.
  async function inspect() {
    const mine = ++asked;
    const empty = draft.mode === 'paste' ? !draft.text.trim() : !draft.file;
    if (empty) { found = null; say(''); drawPreview(); drawOptions(); return; }
    try {
      const result = await api.post('/api/inspect', payload());
      if (mine !== asked) return;
      found = result;
      say('');
    } catch (error) {
      if (mine !== asked) return;
      if (!(error instanceof ApiError)) throw error;
      found = null;
      say(error.message);
    }
    drawPreview();
    drawOptions();
  }

  function drawInput() {
    const tab = (mode, label, name) => h('button', { type: 'button', 'aria-pressed': `${draft.mode === mode}`, onclick: () => { draft.mode = mode; drawInput(); inspect(); } }, icon(name), label);
    fill(input, h('div', { cls: 'seg', role: 'group', 'aria-label': 'How to add your story' }, tab('paste', 'Paste a story', 'pencil'), tab('file', 'Upload a file', 'file')),
      draft.mode === 'paste' ? pasteBox() : fileBox());
  }

  function pasteBox() {
    const changed = () => { clearTimeout(timer); timer = setTimeout(inspect, 350); };
    const text = h('textarea', { cls: 'input', id: 'story', rows: 11, maxlength: 10000, value: draft.text, placeholder: 'As a …, I want to …, so that …\n\nAcceptance criteria:\n- …', oninput: (e) => { draft.text = e.target.value; changed(); } });
    return h('div', { cls: 'stack' }, h('label', { cls: 'field' }, h('span', {}, 'User story'), text),
      h('label', { cls: 'field' }, h('span', {}, 'Name ', h('span', { cls: 'muted' }, '(optional)')), h('input', { cls: 'input', id: 'story-name', maxlength: 200, value: draft.title, placeholder: 'Taken from the story if you leave it empty', oninput: (e) => { draft.title = e.target.value; } })),
      !draft.text && button('Use a sample story', () => { draft.text = SAMPLE; drawInput(); inspect(); }, { kind: 'quiet', name: 'file' }));
  }

  function fileBox() {
    const pick = h('input', { type: 'file', id: 'file', cls: 'sr', accept: '.md,.markdown,.txt,.yaml,.yml,.json', onchange: () => read(pick.files[0]) });
    const box = h('div', { cls: 'drop' }, icon('up'),
      h('p', {}, draft.file ? h('b', {}, draft.file.name) : 'Drop a file here, or choose one'),
      h('label', { cls: 'btn', for: 'file' }, draft.file ? 'Choose another file' : 'Choose a file'), pick,
      h('p', { cls: 'muted small' }, 'Markdown with one or more stories, or an OpenAPI 3 file (YAML or JSON)'));
    const over = (on) => (event) => { event.preventDefault(); box.classList.toggle('over', on); };
    box.addEventListener('dragover', over(true));
    box.addEventListener('dragleave', over(false));
    box.addEventListener('drop', (event) => { over(false)(event); read(event.dataTransfer.files[0]); });
    return box;
  }

  async function read(file) {
    if (!file) return;
    if (file.size > MAX_FILE) return say('That file is larger than 2.5 MB. Split it into smaller files.');
    let content;
    try {
      content = new TextDecoder('utf-8', { fatal: true }).decode(await file.arrayBuffer());
    } catch {
      return say("That file isn't plain text. Save it as Markdown, YAML or JSON and try again.");
    }
    const kind = /\.(ya?ml|json)$/i.test(file.name) ? 'openapi' : 'markdown';
    draft.file = { name: file.name, content, kind };
    draft.unchecked.clear();
    drawInput();
    inspect();
  }

  const isApi = () => draft.mode === 'file' && draft.file?.kind === 'openapi';
  const chosen = () => (found ? found.items.filter((item) => !draft.unchecked.has(item.id)) : []);

  function drawPreview() {
    if (!found) return fill(preview);
    if (draft.mode === 'paste') {
      const { criteria } = found.items[0];
      return fill(preview, h('h2', {}, criteria.length ? `${plural(criteria.length, 'requirement')} found` : 'No separate requirements found'),
        criteria.length ? h('ul', { cls: 'criteria' }, criteria.map((c) => h('li', {}, c)))
          : h('p', { cls: 'muted' }, 'You can still generate tests. Add a list under “Acceptance criteria” to also see which parts are covered.'));
    }
    const noun = isApi() ? ['endpoint', 'endpoints'] : ['story', 'stories'];
    const all = chosen().length === found.items.length;
    fill(preview, 
      h('div', { cls: 'row wrap' }, h('h2', { cls: 'grow' }, `${plural(found.items.length, ...noun)} found`),
        found.items.length > 1 && h('button', { type: 'button', cls: 'link-btn', onclick: () => { draft.unchecked = new Set(all ? found.items.map((i) => i.id) : []); drawPreview(); drawOptions(); } }, all ? 'Choose none' : 'Choose all')),
      h('div', { cls: 'checks found' }, found.items.map((item) => h('label', {},
        h('input', { type: 'checkbox', checked: !draft.unchecked.has(item.id), onchange: (e) => { draft.unchecked[e.target.checked ? 'delete' : 'add'](item.id); drawOptions(); } }),
        h('span', {}, h('b', {}, item.title), h('span', { cls: 'muted small' }, ` ${item.criteria ? plural(item.criteria.length, 'requirement') : item.detail}`))))),
      found.skipped.length > 0 && h('p', { cls: 'note warm' }, icon('flag'), h('span', {}, `Skipped, because the file doesn't say what success looks like or the endpoint is too large: ${found.skipped.join(', ')}`)));
  }

  function drawOptions() {
    const provider = providers.find((p) => p.id === draft.provider);
    const sources = draft.mode === 'paste' ? 1 : chosen().length;
    const each = isApi() ? 3 : draft.count;
    const models = providers.filter((p) => !p.problem);
    fill(options, 
      isApi() ? h('p', {}, 'Each endpoint gets up to 3 API tests.') : h('fieldset', {}, h('legend', { cls: 'label' }, 'Types of test'),
        h('div', { cls: 'checks' }, TYPE_ORDER.map((type) => h('label', {},
          h('input', { type: 'checkbox', id: `type-${type}`, checked: draft.types.has(type), onchange: (e) => { draft.types[e.target.checked ? 'add' : 'delete'](type); refresh(); } }),
          h('span', {}, h('span', { cls: `type ${type}` }, icon(type), TYPES[type]), h('span', { cls: 'hint muted small' }, TYPE_HELP[type])))))),
      !isApi() && h('label', { cls: 'field' }, h('span', {}, 'Most cases per story'),
        h('select', { cls: 'input', id: 'count', value: draft.count, onchange: (e) => { draft.count = Number(e.target.value); refresh(); } }, [4, 8, 12, 16, 20].map((n) => h('option', { value: n }, n)))),
      models.length ? h('label', { cls: 'field' }, h('span', {}, 'AI model'),
        h('select', { cls: 'input', id: 'model', value: draft.provider, onchange: (e) => { draft.provider = e.target.value; refresh(); } }, models.map((p) => h('option', { value: p.id }, `${PROVIDERS[p.id]} (${p.model})`))))
        : h('p', { cls: 'note warm' }, icon('models'), h('span', {}, 'No AI model is ready yet. ', h('a', { href: '/models' }, 'Set one up'), '. It can be free.')),
      provider && h('p', { cls: 'note', id: 'destination' }, icon(provider.receiver ? 'send' : 'lock'), h('span', {}, provider.receiver ? `Your story is sent to ${provider.receiver}.${provider.id === 'claude' ? ' This costs money.' : ''}` : 'Your story stays on this computer.')),
      start,
      sources > 0 && h('p', { cls: 'muted small' }, `Up to ${plural(sources * each, 'case')}. Each finished part is saved right away.`));
    refresh();
    function refresh() {
      start.disabled = !found || !provider || !chosen().length || (!isApi() && !draft.types.size);
    }
  }
  // Rebuild the options when a choice changes what they say, keeping the keyboard in place.
  options.addEventListener('change', (event) => { const { id } = event.target; drawOptions(); document.getElementById(id)?.focus(); });

  async function run() {
    const picked = chosen().map((item) => item.id);
    const job = await withConsent('/api/generate', { ...payload(), selected: draft.mode === 'paste' ? [] : picked, types: [...draft.types], count: draft.count, provider: draft.provider });
    if (!job) return;
    Object.assign(draft, { title: '', text: '', file: null });
    draft.unchecked.clear();
    found = null;
    drawInput();
    fill(preview, h('p', { cls: 'note' }, icon('info'), h('span', {}, 'You can keep using the app while the test cases are written.')));
    drawOptions();
    watch(job);
  }

  drawInput();
  drawOptions();
  view.append(h('header', {}, h('h1', { tabindex: -1 }, 'Generate test cases')), h('div', { cls: 'generate' }, h('div', { cls: 'stack wide' }, input, problem, preview), options));
  await inspect();
  return () => clearTimeout(timer);
}

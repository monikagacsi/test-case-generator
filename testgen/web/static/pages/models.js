import { api, fill, attempt, button, h, icon, PROVIDERS, toast } from '../core.js';

const ABOUT = {
  ollama: { tag: 'Free', text: 'Runs on this computer with Ollama, so your stories never leave it. Best for confidential work. Speed depends on your computer.' },
  gemini: { tag: 'Free tier', text: "Google's model. Fast, with daily limits. On the free tier, Google may use what you send to improve its products.", link: ['Get a free key from Google', 'https://aistudio.google.com/apikey'] },
  claude: { tag: 'Paid', paid: true, text: "Anthropic's model. Optional. You pay Anthropic for what you use, and it is off until you add a key.", link: ['Get a key from Anthropic', 'https://platform.claude.com/settings/keys'] },
};
const size = (bytes) => (bytes >= 1e9 ? `${(bytes / 1e9).toFixed(1)} GB` : `${Math.round(bytes / 1e6)} MB`);

export default async function models(view) {
  const list = h('div', { cls: 'models' });
  view.append(h('header', {}, h('h1', { tabindex: -1 }, 'AI models'), h('p', {}, 'Choose who writes the drafts. If a model fails, the app stops and asks you. It never switches to another one by itself.')), list);
  draw(await api.get('/api/models'));

  function draw(data, focus) {
    fill(list, ...data.providers.map((p) => card(p, data.default === p.id)));
    if (focus) document.getElementById(focus)?.focus();
  }

  function card(p, isDefault) {
    const about = ABOUT[p.id];
    const change = (path, body, message, focus) => attempt(async () => { draw(await api.post(path, body), focus); if (message) toast(message); });
    const test = button('Test connection', async () => {
      test.disabled = true;
      await attempt(async () => { await api.post(`/api/models/${p.id}/test`); toast(`${PROVIDERS[p.id]} works.`); })();
      test.disabled = false;
    }, { id: `test-${p.id}` });
    const picker = p.choices.length > 0 && h('label', { cls: 'field' }, h('span', {}, 'Model'), h('select', { cls: 'input', id: `model-${p.id}`, value: p.model, onchange: (e) => change('/api/models/choose', { provider: p.id, model: e.target.value }, `${PROVIDERS[p.id]} now uses ${e.target.value} and is your default.`, `model-${p.id}`)() },
      !p.choices.includes(p.model) && !p.choices.includes(`${p.model}:latest`) && h('option', { value: p.model }, `${p.model} (not downloaded)`), p.choices.map((name) => { const local = p.installed?.find((m) => m.name === name); return h('option', { value: name === `${p.model}:latest` ? p.model : name }, local ? `${name}${local.cloud ? ' (runs on the internet)' : ` (${size(local.size)})`}` : name); })));

    return h('section', { cls: 'model', id: `card-${p.id}` },
      h('div', { cls: 'stack' }, h('div', { cls: 'row wrap' }, h('h2', {}, PROVIDERS[p.id]), h('span', { cls: `tag ${about.paid ? 'paid' : ''}` }, about.tag), isDefault && h('span', { cls: 'tag on' }, 'Default')), h('p', { cls: 'muted' }, about.text)),
      h('div', { cls: 'stack' }, status(p), p.id === 'ollama' ? localHelp(p) : keyForm(p, about, change), !p.problem && picker,
        p.id === 'claude' && !p.problem && p.model === 'claude-opus-5-6' && h('p', { cls: 'muted small' }, 'Anthropic keeps what you send to this model for 30 days.'),
        p.problem && p.installed?.length > 0 && picker,
        p.id === 'ollama' && anyModel(p, change),
        h('div', { cls: 'row wrap' }, !p.problem && !isDefault && button('Use by default', change('/api/models/choose', { provider: p.id, model: p.model }, `${PROVIDERS[p.id]} is your default.`, `model-${p.id}`), { kind: 'primary', id: `default-${p.id}` }), (p.id === 'ollama' || p.has_key) && test)));
  }

  function status(p) {
    if (p.problem?.kind === 'no_key') return null;
    if (p.problem) return h('p', { cls: 'note warm' }, icon('flag'), h('span', {}, p.problem.message));
    return h('p', { cls: 'note' }, icon(p.receiver ? 'send' : 'lock'), h('span', {}, p.receiver ? `Your story is sent to ${p.receiver} each time you use this.` : 'Ready. Nothing leaves this computer.'));
  }

  function localHelp(p) {
    return p.problem && h('ol', { cls: 'criteria numbered' }, p.problem.kind === 'not_running' && h('li', {}, 'Install and open ', h('a', { href: 'https://ollama.com/download', target: '_blank', rel: 'noopener noreferrer' }, 'Ollama'), ' if you don\'t have it.'), h('li', {}, 'In a terminal, run ', h('code', {}, `ollama pull ${p.model}`), '. This downloads the model once.'), h('li', {}, 'Come back and choose Test connection.'));
  }

  function anyModel(p, change) {
    const input = h('input', { cls: 'input', id: 'any-model', list: 'model-ideas', placeholder: 'For example gemma4:12b', autocomplete: 'off', autocapitalize: 'off', spellcheck: 'false', required: true, maxlength: 120, 'aria-describedby': 'any-model-help' });
    return h('form', { cls: 'stack', onsubmit: (e) => { e.preventDefault(); const model = input.value.trim(); change('/api/models/choose', { provider: p.id, model }, `${PROVIDERS[p.id]} now uses ${model} and is your default.`, 'any-model')(); } },
      h('div', { cls: 'row bottom' }, h('label', { cls: 'field grow' }, h('span', {}, 'Use another Ollama model'), input), h('button', { cls: 'btn' }, 'Use this model')),
      h('datalist', { id: 'model-ideas' }, (p.suggestions || []).filter((name) => !p.choices.some((have) => have.split(':')[0] === name)).map((name) => h('option', { value: name }))),
      h('p', { cls: 'muted small', id: 'any-model-help' }, 'Pick a suggestion or type any name from ', h('a', { href: 'https://ollama.com/library', target: '_blank', rel: 'noopener noreferrer' }, "Ollama's library"), '. You look after your own Ollama setup: download the model first, and check that your computer has enough memory for it.'));
  }

  function keyForm(p, about, change) {
    if (p.has_key) {
      return h('div', { cls: 'row wrap' }, h('span', { cls: 'status accepted' }, icon('lock'), 'Key saved on this computer'), button('Remove key', attempt(async () => { draw(await api.del(`/api/models/${p.id}/key`), `key-${p.id}`); toast('Key removed from this computer.'); }), { kind: 'quiet danger', id: `remove-${p.id}` }));
    }
    const input = h('input', { cls: 'input', type: 'password', id: `key-${p.id}`, autocomplete: 'off', spellcheck: 'false', required: true });
    return h('form', { cls: 'stack', onsubmit: (e) => { e.preventDefault(); change(`/api/models/${p.id}/key`, { key: input.value }, 'Key saved. Test the connection to check it.', `test-${p.id}`)(); } },
      h('label', { cls: 'field' }, h('span', {}, 'API key'), input), h('div', { cls: 'row wrap' }, h('button', { cls: 'btn primary' }, 'Save key'), h('a', { href: about.link[1], target: '_blank', rel: 'noopener noreferrer' }, about.link[0])),
      h('p', { cls: 'muted small' }, 'Stored in a file only you can read. This page never shows it again.'));
  }
}

// Small helpers shared by every page. Text is always added as text, never as HTML.

const TOKEN = document.querySelector('meta[name="session-token"]').content;

export class ApiError extends Error {
  constructor(status, body) {
    super(body.error || 'Something went wrong. Try again.');
    this.status = status;
    this.body = body;
  }
}

async function request(method, path, body, raw) {
  const headers = { 'X-Session-Token': TOKEN };
  if (body !== undefined && !raw) headers['Content-Type'] = 'application/json';
  let response;
  try {
    response = await fetch(path, { method, headers, body: raw ? body : JSON.stringify(body) });
  } catch {
    throw new ApiError(0, { error: "The app isn't running. Start it again in the terminal, then reload this page." });
  }
  if (!response.ok) throw new ApiError(response.status, await response.json().catch(() => ({})));
  return response;
}

const json = async (...args) => (await request(...args)).json();
export const api = {
  get: (path) => json('GET', path),
  post: (path, body = {}) => json('POST', path, body),
  put: (path, body) => json('PUT', path, body),
  patch: (path, body) => json('PATCH', path, body),
  del: (path) => json('DELETE', path),
  upload: (path, file) => json('POST', path, file, true),
  async download(path, body, name) {
    const url = URL.createObjectURL(await (await request('POST', path, body)).blob());
    h('a', { href: url, download: name }).click();
    setTimeout(() => URL.revokeObjectURL(url), 10000);
  },
};

const clean = (children) => children.flat(3).filter((child) => child !== null && child !== undefined && child !== false && child !== '');
export const fill = (node, ...children) => node.replaceChildren(...clean(children));

export function h(tag, props = {}, ...children) {
  const node = document.createElement(tag);
  for (const [name, value] of Object.entries(props || {})) {
    if (value === undefined || value === null || value === false) continue;
    if (name.startsWith('on')) node.addEventListener(name.slice(2), value);
    else if (name === 'value') node.value = value;
    else if (name === 'checked') node.checked = value;
    else node.setAttribute(name === 'cls' ? 'class' : name, value === true ? '' : value);
  }
  node.append(...clean(children));
  if (tag === 'select' && props?.value !== undefined) node.value = props.value;
  return node;
}

const PATHS = {
  home: 'M3 10.5 12 3l9 7.500V21h-6v-6H9v6H3z',
  plus: 'M12 5v14M5 12h14',
  review: 'm4 7 2 2 3-4M4 17l2 2 3-4M13 7h7M13 17h7',
  library: 'M4 4v16M9 4v16M14 4.500l5.500 15',
  export: 'M12 3v12m-5-5 5 5 5-5M4 21h16',
  analysis: 'M5 21V11M12 21V4M19 21v-7',
  models: 'M6 6h12v12H6zM9 2v4M15 2v4M9 18v4M15 18v4M2 9h4M2 15h4M18 9h4M18 15h4',
  privacy: 'M12 3 4 6v6c0 5 3.500 8 8 9 4.500-1 8-4 8-9V6z',
  pencil: 'M4 20h4L19 9l-4-4L4 16z',
  accepted: 'm5 13 4 4L19 7',
  rejected: 'M6 6l12 12M18 6 6 18',
  pending: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18M12 7v5l3 2',
  flag: 'M5 21V4h13l-3 5 3 5H5',
  info: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18M12 11v5M12 8v.01',
  list: 'M4 6h16M4 12h16M4 18h16',
  grid: 'M3 3h8v8H3zM13 3h8v8h-8zM3 13h8v8H3zM13 13h8v8h-8z',
  bin: 'M4 7h16M9 7V4h6v3M6 7l1 14h10l1-14',
  undo: 'M9 5 4 10l5 5M4 10h10a6 6 0 0 1 0 12h-3',
  file: 'M6 3h8l5 5v13H6zM14 3v5h5',
  up: 'M12 21V7m-5 5 5-5 5 5M4 3h16',
  spinner: 'M12 3a9 9 0 1 0 9 9',
  lock: 'M6 11h12v10H6zM8 11V7a4 4 0 0 1 8 0v4',
  send: 'M4 12 20 4l-5 16-3-7z',
  functional: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18M8 12l3 3 5-6',
  negative: 'M12 3a9 9 0 1 0 0 18 9 9 0 0 0 0-18M6 6l12 12',
  edge: 'M12 3 2.500 20h19z',
  boundary: 'M4 5v14M20 5v14M7 12h10M10 9l-3 3 3 3M14 9l3 3-3 3',
  api: 'm8 7-5 5 5 5M16 7l5 5-5 5',
};

export function icon(name, cls = '') {
  const svg = document.createElementNS('http://www.w3.org/2000/svg', 'svg');
  svg.setAttribute('viewBox', '0 0 24 24');
  svg.setAttribute('class', `icon ${cls}`);
  svg.setAttribute('aria-hidden', 'true');
  const path = document.createElementNS('http://www.w3.org/2000/svg', 'path');
  path.setAttribute('d', PATHS[name]);
  svg.append(path);
  return svg;
}

export const TYPES = { functional: 'Functional', negative: 'Negative', edge: 'Edge', boundary: 'Boundary', api: 'API' };
export const TYPE_HELP = {
  functional: 'The normal way it should work',
  negative: 'Wrong input and refused actions',
  edge: 'Unusual but valid situations',
  boundary: 'Just below, at and above a limit',
};
export const STATUS = { pending: 'To review', accepted: 'Accepted', rejected: 'Rejected' };
export const PROVIDERS = { ollama: 'Local model', gemini: 'Gemini', claude: 'Claude' };
export const typeTag = (type) => h('span', { cls: `type ${type}` }, icon(type), TYPES[type]);
export const statusTag = (status) => h('span', { cls: `status ${status}` }, icon(status), STATUS[status]);
export const plural = (count, one, many = `${one}s`) => `${count} ${count === 1 ? one : many}`;

export function button(label, onclick, { kind = '', name, ...props } = {}) {
  return h('button', { type: 'button', cls: `btn ${kind}`, onclick, ...props }, name && icon(name), label);
}
export const linkButton = (label, href, { kind = '', name } = {}) => h('a', { cls: `btn ${kind}`, href }, name && icon(name), label);

const parse = (stamp) => new Date(stamp.includes('T') ? stamp : `${stamp.replace(' ', 'T')}Z`);
export function when(stamp) {
  if (!stamp) return 'Never';
  const date = parse(stamp);
  const day = (d) => new Date(d.getFullYear(), d.getMonth(), d.getDate());
  const days = Math.round((day(new Date()) - day(date)) / 86400000);
  if (days <= 0) return 'Today';
  if (days === 1) return 'Yesterday';
  const options = { day: 'numeric', month: 'short' };
  if (date.getFullYear() !== new Date().getFullYear()) options.year = 'numeric';
  return date.toLocaleDateString('en-GB', options);
}
export const daysLeft = (stamp, total) => Math.max(0, Math.ceil(total - (Date.now() - parse(stamp)) / 86400000));
export const today = () => new Date().toLocaleDateString('sv-SE');

export function toast(message, { action, run, error = false } = {}) {
  const box = document.getElementById('toasts');
  const note = h('div', { cls: `toast ${error ? 'error' : ''}`, role: error && 'alert' }, h('span', {}, message),
    action && h('button', { type: 'button', onclick: () => { note.remove(); run(); } }, action));
  box.replaceChildren(note);
  let timer;
  const start = () => { timer = setTimeout(() => note.remove(), error ? 8000 : action ? 4000 : 3000); };
  for (const stop of ['pointerenter', 'focusin']) note.addEventListener(stop, () => clearTimeout(timer));
  for (const go of ['pointerleave', 'focusout']) note.addEventListener(go, start);
  start();
}

// Run an action, and say plainly if it fails.
export function attempt(work) {
  return async (...args) => {
    try {
      return await work(...args);
    } catch (error) {
      if (!(error instanceof ApiError)) throw error;
      toast(error.message, { error: true });
    }
  };
}

// Ask a question. Resolves to the chosen value, or null if the person backs out.
export function ask({ title, body = [], actions, cancel = 'Cancel' }) {
  return new Promise((resolve) => {
    const finish = (value) => { dialog.close(); dialog.remove(); resolve(value); };
    const dialog = h('dialog', { 'aria-labelledby': 'dialog-title', oncancel: (e) => { e.preventDefault(); finish(null); } },
      h('h2', { id: 'dialog-title' }, title), h('div', { cls: 'stack' }, body),
      h('div', { cls: 'foot' }, button(cancel, () => finish(null)),
        actions.map((a) => button(a.label, () => finish(a.value), { kind: a.kind || 'primary', disabled: a.disabled, id: a.id }))));
    document.body.append(dialog);
    dialog.showModal();
  });
}

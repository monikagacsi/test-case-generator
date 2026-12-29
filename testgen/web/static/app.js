import { api, attempt, h, icon } from './core.js';
import { startJobPanel } from './job.js';
import home from './pages/home.js';
import generate from './pages/generate.js';
import review from './pages/review.js';
import library from './pages/library.js';
import exporting from './pages/export.js';
import analysis from './pages/analysis.js';
import models from './pages/models.js';
import privacy from './pages/privacy.js';

const PAGES = {
  '': ['Home', 'home', home],
  generate: ['Generate', 'plus', generate],
  review: ['Review', 'review', review],
  library: ['Library', 'library', library],
  export: ['Export', 'export', exporting],
  analysis: ['Analysis', 'analysis', analysis],
  models: ['AI models', 'models', models],
  privacy: ['Data and privacy', 'privacy', privacy],
};
const nav = document.getElementById('nav');
const main = document.getElementById('main');
let visit = 0;
let leave = null;

export const go = (path) => { history.pushState(null, '', path); return show(); };

nav.append(
  h('a', { cls: 'brand', href: '/' }, h('img', { src: '/static/logo-cards.svg', alt: '' }), 'Test Case Generator'),
  ...Object.entries(PAGES).flatMap(([path, [label, name]]) => [
    path === 'models' && h('span', { cls: 'gap' }),
    h('a', { cls: 'link', href: `/${path}`, 'data-page': path }, icon(name), h('span', {}, label),
      path === 'review' && h('span', { cls: 'count', id: 'waiting' })),
  ]).filter(Boolean),
);

export async function refreshCount() {
  const { waiting } = await api.get('/api/home');
  const count = document.getElementById('waiting');
  count.replaceChildren(...(waiting ? [`${waiting}`, h('span', { cls: 'sr' }, ' to review')] : []));
}

export async function show({ focus = true } = {}) {
  const mine = ++visit;
  const [page, ...rest] = location.pathname.slice(1).split('/');
  const [label, , render] = PAGES[page] || PAGES[''];
  leave?.();
  leave = null;
  for (const link of nav.querySelectorAll('.link')) {
    if (link.dataset.page === page) { link.setAttribute('aria-current', 'page'); link.scrollIntoView({ block: 'nearest', inline: 'center' }); }
    else link.removeAttribute('aria-current');
  }
  document.title = `${label} · Test Case Generator`;
  const view = h('div', { cls: page === 'review' ? 'review' : 'page' });
  try {
    const cleanup = await render(view, { go, params: rest, query: new URLSearchParams(location.search), refreshCount, reload: () => show({ focus: false }) });
    if (mine !== visit) return cleanup?.();
    leave = cleanup || null;
  } catch (error) {
    if (mine !== visit) return;
    if (!error.body) console.error(error);
    view.className = 'page';
    view.replaceChildren(h('div', { cls: 'empty' }, h('h1', { tabindex: -1 }, "This page couldn't open"),
      h('p', {}, error.body ? error.message : 'Something went wrong inside the app. Reload the page to try again.'),
      h('a', { cls: 'btn', href: '/' }, 'Go to Home')));
  }
  main.replaceChildren(view);
  if (focus) {
    main.scrollTop = 0;
    (main.querySelector('h1') || main).focus({ preventScroll: true });
  }
  refreshCount().catch(() => {});
}

document.addEventListener('click', (event) => {
  const link = event.target.closest('a[href^="/"]');
  if (!link || link.download || event.metaKey || event.ctrlKey || event.shiftKey || event.button) return;
  event.preventDefault();
  go(link.getAttribute('href'));
});
// "Skip to content" only moves the focus. It must not count as opening a page.
document.querySelector('.skip').addEventListener('click', (event) => { event.preventDefault(); main.focus(); });
addEventListener('popstate', () => show());
startJobPanel({ go, reload: () => show({ focus: false }), refreshCount: attempt(refreshCount) });
show({ focus: false });

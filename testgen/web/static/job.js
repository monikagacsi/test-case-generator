// The progress panel. It stays visible on every page while cases are being written.
import { api, fill, ApiError, ask, attempt, button, h, icon, plural, PROVIDERS, toast, TYPES } from './core.js';

const panel = document.getElementById('job');
let context;
let timer;
let seen = '';

export function startJobPanel(given) {
  context = given;
  api.get('/api/job').then(({ job }) => job && isActive(job) && watch(job)).catch(() => {});
}

const isActive = (job) => job.state === 'running' || job.state === 'stopping';

// Send a request that may need the person's permission to share the story.
export async function withConsent(path, body) {
  try {
    return await api.post(path, body);
  } catch (error) {
    if (!(error instanceof ApiError) || error.body.kind !== 'consent') throw error;
    const { receiver, provider } = error.body;
    const agreed = await ask({
      title: `Send this story to ${receiver}?`,
      body: [
        h('p', {}, `To write the test cases, ${receiver} receives your story, and the titles of tests it already has, on its own servers. Nothing else in the app is shared.`),
        provider === 'gemini' && h('p', {}, "On Gemini's free tier, Google may use what you send to improve its products. Don't send confidential work this way."),
        h('p', {}, 'At work, check that your company allows this. You will only be asked once.'),
      ],
      actions: [{ label: `Send to ${receiver}`, value: true }],
    });
    return agreed ? api.post(path, { ...body, consent: true }) : null;
  }
}

export function watch(job) {
  clearTimeout(timer);
  draw(job);
  if (isActive(job)) timer = setTimeout(poll, 700);
}

async function poll() {
  try {
    const { job } = await api.get('/api/job');
    if (!job) return hide();
    watch(job);
    if (!isActive(job)) finished(job);
  } catch {
    timer = setTimeout(poll, 3000);
  }
}

function hide() { panel.hidden = true; fill(panel); seen = ''; }

function finished(job) {
  context.refreshCount();
  if (['/', '/library'].includes(location.pathname) || location.pathname.startsWith('/review')) context.reload();
  if (job.state === 'finished' && !job.unfinished) toast(`${plural(job.created, 'test case')} ready to review.`);
}

function draw(job) {
  const print = JSON.stringify(job);
  if (print === seen) return;
  seen = print;
  const open = panel.querySelector('details')?.open;
  const done = job.parts.filter((part) => part.state === 'done' || part.state === 'failed').length;
  const working = job.parts.find((part) => part.state === 'working');
  const titles = { running: 'Writing test cases', stopping: 'Stopping', finished: 'Test cases are ready', stopped: 'Stopped', failed: 'Not everything was finished' };
  const marks = { done: 'accepted', failed: 'flag', working: 'spinner', waiting: 'pending' };
  const one = new Set(job.parts.map((part) => part.label)).size === 1;
  const actions = [];
  if (job.state === 'running') actions.push(button('Stop', attempt(async () => watch((await api.post('/api/job/stop')).job)), { name: 'rejected' }));
  if (!isActive(job)) {
    if (job.group_ids.length) actions.push(button('Review them', () => { hide(); context.go(`/review/${job.group_ids[0]}`); }, { kind: 'primary' }));
    if (job.unfinished) actions.push(button('Continue', attempt(() => carryOn(job)), { kind: job.group_ids.length ? '' : 'primary' }));
    actions.push(button('Close', hide));
  }
  fill(panel, 
    h('div', { cls: 'row' }, isActive(job) && icon('spinner', 'spin'), h('h2', { cls: 'grow' }, titles[job.state])),
    h('progress', { max: job.parts.length, value: done, 'aria-label': 'Progress' }),
    h('p', { cls: 'muted small' }, working && isActive(job) ? `${working.label}: ${TYPES[working.type].toLowerCase()} tests` : `${plural(job.created, 'case')} saved${job.unfinished ? `, ${plural(job.unfinished, 'part')} not finished` : ''}`),
    job.error && h('p', { cls: 'note error', role: 'alert' }, icon('flag'), h('span', {}, job.error.message)),
    h('details', { open }, h('summary', { cls: 'small' }, 'Show details'),
      h('ul', {}, job.parts.map((part) => h('li', {}, icon(marks[part.state], part.state === 'working' ? 'spin' : ''),
        h('span', {}, one ? `${TYPES[part.type]}: ` : `${part.label}, ${TYPES[part.type].toLowerCase()}: `, { done: plural(part.count, 'case'), failed: part.message, working: 'writing now', waiting: isActive(job) ? 'waiting' : 'not written' }[part.state]))))),
    actions.length > 0 && h('div', { cls: 'row wrap job-actions' }, actions),
  );
  panel.hidden = false;
}

async function carryOn(job) {
  const { providers } = await api.get('/api/models');
  const ready = providers.filter((p) => !p.problem);
  if (!ready.length) return toast('No AI model is ready. Set one up on the AI models page.', { error: true, action: 'Open', run: () => context.go('/models') });
  // Each provider's other models are offered too: when one is overloaded, its sibling often works.
  const options = ready.flatMap((p) => [p.model, ...p.choices.filter((name) => name !== p.model && name !== `${p.model}:latest`)].map((model) => ({ provider: p.id, model })));
  const choice = h('select', { cls: 'input', id: 'continue-model' }, options.map((o, i) => h('option', { value: i }, `${PROVIDERS[o.provider]} (${o.model})`)));
  const chosen = await ask({
    title: 'Continue where it stopped',
    body: [h('p', {}, `${plural(job.created, 'finished case')} stay as they are. Only the missing parts are written.`),
      h('label', { cls: 'field' }, h('span', {}, 'Use this model'), choice)],
    actions: [{ label: 'Continue', value: true }],
  });
  if (!chosen) return;
  const next = await withConsent('/api/job/continue', options[choice.value]);
  if (next) watch(next);
}

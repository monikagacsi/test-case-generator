import { api, attempt, button, h, icon, linkButton, plural, today, toast, when } from '../core.js';

export const downloadBackup = attempt(async () => {
  await api.download('/api/backup', {}, `test-cases-backup-${today()}.sqlite3`);
  toast('Backup download started. Keep the file somewhere safe.');
});

export default async function home(view, { reload }) {
  const data = await api.get('/api/home');
  if (!data.stories) return welcome(view, data);

  const hero = data.waiting
    ? h('div', { cls: 'hero' }, h('span', { cls: 'big', 'aria-hidden': 'true' }, data.waiting),
      h('div', { cls: 'grow' }, h('h1', { tabindex: -1 }, h('span', { cls: 'sr' }, `${data.waiting} `), `test ${data.waiting === 1 ? 'case is' : 'cases are'} waiting for your review`),
        h('p', {}, `Across ${plural(data.waiting_stories, 'story', 'stories')}`)),
      linkButton('Start reviewing', '/review', { kind: 'primary' }))
    : h('div', { cls: 'hero' }, h('div', { cls: 'grow' }, h('h1', { tabindex: -1 }, 'Everything is reviewed'),
      h('p', {}, data.ready_to_export ? `${plural(data.ready_to_export, 'accepted case')} not exported yet.` : 'Nothing is waiting for you.')),
    data.ready_to_export ? linkButton('Export them', '/export', { kind: 'primary' }) : linkButton('Generate more', '/generate', { kind: 'primary' }));

  view.append(hero, h('div', { cls: 'home' },
    h('section', {}, h('h2', {}, 'Your stories'),
      h('ul', { cls: 'lines', id: 'progress' }, data.recent.map(story)),
      h('div', { cls: 'after row wrap wide-row' }, linkButton('Generate from a new story', '/generate', { name: 'plus' }), data.stories > data.recent.length && h('a', { href: '/library' }, `See all ${data.stories} in Library`))),
    h('section', { cls: 'panel stack' }, h('h2', {}, 'Your work is saved'),
      h('p', {}, "Everything stays on this computer until you delete it, even if you never export. It isn't copied anywhere else, so a backup protects you if the computer fails."),
      button('Download a backup', async () => { await downloadBackup(); reload(); }, { name: 'export' }),
      h('p', { cls: 'muted small' }, data.last_backup_at ? `Last backup: ${lower(when(data.last_backup_at))}` : 'No backup yet'))));
}

function story(g) {
  const kinds = [['pending', g.pending_count, 'to review'], ['accepted', g.accepted_count, 'accepted'], ['rejected', g.rejected_count, 'rejected']].filter(([, count]) => count);
  const meter = h('div', { cls: 'meter', 'aria-hidden': 'true' }, kinds.map(([kind, count]) => { const part = h('i', { cls: kind }); part.style.flexGrow = count; return part; }));
  const action = g.pending_count ? 'Review' : 'Open';
  return h('li', {}, h('div', { cls: 'grow' }, h('h3', {}, g.title), meter,
    h('p', { cls: 'muted small' }, kinds.length ? kinds.map(([, count, label]) => `${count} ${label}`).join(', ') : 'No cases left', `. Created ${lower(when(g.created_at))}.`),
    g.untested > 0 && h('p', { cls: 'small gap-link' }, h('a', { href: `/review/${g.id}?view=coverage` }, `${plural(g.untested, g.kind === 'api' ? 'endpoint' : 'requirement')} ${g.untested === 1 ? 'has' : 'have'} no test`))),
  h('a', { cls: 'btn', href: `/review/${g.id}`, 'aria-label': `${action} ${g.title}` }, action));
}

const lower = (text) => (/^(Today|Yesterday)$/.test(text) ? text.toLowerCase() : text);

async function welcome(view, data) {
  const ready = Boolean(data.provider);
  view.append(
    h('div', { cls: 'hero' }, h('div', { cls: 'grow' }, h('h1', { tabindex: -1 }, 'Turn a user story into test cases'),
      h('p', {}, 'An AI writes the drafts. You check, change and export them.'))),
    h('ol', { cls: 'steps-setup' },
      h('li', { cls: ready && 'done' }, h('div', {}, h('h2', {}, 'Choose an AI model'), h('p', { cls: 'muted' }, ready ? 'Done. You can change it any time.' : 'Free options: a private model on this computer, or Google Gemini.')),
        linkButton(ready ? 'Change' : 'Set up', '/models', { kind: ready ? '' : 'primary' })),
      h('li', {}, h('div', {}, h('h2', {}, 'Add a story'), h('p', { cls: 'muted' }, 'Paste your own, or try a sample first.')),
        h('div', { cls: 'row wrap' }, linkButton('Try a sample', '/generate?sample=1'), linkButton('Add a story', '/generate', { kind: ready ? 'primary' : '' }))),
      h('li', {}, h('div', {}, h('h2', {}, 'Review and export'), h('p', { cls: 'muted' }, 'Accept the good ones, fix the rest, and download them for your team.')))),
    h('p', { cls: 'note' }, icon('lock'), h('span', {}, 'This app runs on your computer, with no account and no tracking. ', h('a', { href: '/privacy' }, 'See what happens to your data'))),
  );
}

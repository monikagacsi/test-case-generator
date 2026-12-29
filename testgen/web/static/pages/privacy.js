import { api, ask, attempt, button, h, plural, toast, when } from '../core.js';
import { downloadBackup } from './home.js';

export default async function privacy(view, { go, reload }) {
  const data = await api.get('/api/data');
  const file = h('input', { type: 'file', id: 'restore', cls: 'sr', accept: '.sqlite3', onchange: attempt(async () => {
    const [chosen] = file.files;
    file.value = '';
    if (!chosen) return;
    const sure = await ask({ title: 'Replace everything with this backup?', body: [h('p', {}, `The ${plural(data.stories, 'story', 'stories')} here now will be replaced by what is in “${chosen.name}”. A copy of your current data is kept in the backups folder first.`)], actions: [{ label: 'Restore backup', value: true }] });
    if (!sure) return;
    const { stories } = await api.upload('/api/restore', chosen);
    await reload();
    toast(`Backup restored: ${plural(stories, 'story', 'stories')}.`);
  }) });
  const erase = attempt(async () => {
    const typed = h('input', { cls: 'input', id: 'confirm-erase', autocomplete: 'off', oninput: () => { document.getElementById('erase-now').disabled = typed.value.trim().toLowerCase() !== data.phrase; } });
    const sure = await ask({ title: 'Delete everything?', body: [
      h('p', {}, `This deletes ${plural(data.stories, 'story', 'stories')}, ${plural(data.cases, 'test case')}${data.automatic_backups ? ` and ${plural(data.automatic_backups, 'automatic backup')}` : ''} for good. Backups you downloaded and your AI keys are not touched.`),
      h('label', { cls: 'field' }, h('span', {}, `Type “${data.phrase}” to confirm`), typed)], actions: [{ label: 'Delete everything', value: true, kind: 'primary danger', disabled: true, id: 'erase-now' }] });
    if (!sure) return;
    await api.post('/api/erase-everything', { confirm: typed.value });
    await go('/');
    toast('Everything was deleted.');
  });
  const row = (...cells) => h('tr', {}, h('td', {}, h('b', {}, cells[0])), cells.slice(1).map((c) => h('td', {}, c)));

  view.append(h('div', { cls: 'prose' }, h('h1', { tabindex: -1 }, 'Data and privacy'),
    h('p', { cls: 'after' }, 'This app runs on your computer. There is no account and no tracking, and its makers never receive your stories or test cases.'),
    h('h2', {}, 'What leaves this computer'),
    h('div', { cls: 'table-wrap' }, h('table', {}, h('thead', {}, h('tr', {}, ['If you use', 'Your story goes to', 'Good to know'].map((t) => h('th', {}, t)))), h('tbody', {},
      row('A local model', 'Nowhere', 'Best for confidential work'),
      row('Gemini, free tier', 'Google', 'Google may use it to improve its products'),
      row('Claude', 'Anthropic', 'Paid, under your own agreement with Anthropic')))),
    h('p', { cls: 'after' }, 'Only the story or API description you generate from is sent, and only when you press Generate. The titles of tests that story already has are sent too, to avoid repeats. Everything else stays here, including your reviews, steps you edited and exports.'),
    h('h2', {}, 'How long things are kept'),
    h('p', {}, 'Until you delete them. Nothing is removed automatically, whether you exported it or not. Things you delete wait 30 days in ', h('a', { href: '/library?show=deleted' }, 'Recently deleted'), ', then they are gone for good.'),
    h('p', {}, 'Your cases are saved in ', h('code', {}, data.location), '. If that file is deleted or the computer fails, only a backup can bring them back.'),
    h('p', { cls: 'muted' }, data.last_backup_at ? `Last backup: ${when(data.last_backup_at)}` : 'You have no backup yet.'),
    h('div', { cls: 'row wrap' }, button('Download a backup', async () => { await downloadBackup(); reload(); }, { name: 'export' }), h('label', { cls: 'btn', for: 'restore' }, 'Restore a backup'), file, button('Delete everything', erase, { kind: 'quiet danger', name: 'bin', id: 'erase' })),
    h('h2', {}, 'Before you rely on these tests'),
    h('p', {}, "AI writes the drafts. They can be wrong or miss things, so a person should check every case before it's used. They don't replace your own test planning, or any legal, safety or security review."),
    h('p', {}, 'At work, check that your company allows you to send its requirements to the AI provider you choose. You are responsible for what you send and for how you use the results.'),
    h('p', {}, 'The app is provided as it is, without warranty, under the MIT licence. The full text is in the LICENSE file that comes with the app.')));
}

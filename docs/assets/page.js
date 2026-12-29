const buttons = [...document.querySelectorAll('[data-requirement]')];
const cards = [...document.querySelectorAll('[data-checks]')];
const found = document.getElementById('found');

for (const button of buttons) {
  button.addEventListener('click', () => {
    const chosen = button.getAttribute('aria-pressed') === 'true' ? null : button.dataset.requirement;
    for (const other of buttons) other.setAttribute('aria-pressed', String(other.dataset.requirement === chosen));
    for (const card of cards) card.classList.toggle('out', chosen !== null && card.dataset.checks !== chosen);
    const count = cards.filter((card) => !card.classList.contains('out')).length;
    found.textContent = chosen === null ? `${count} example test cases` : `${count} of ${cards.length} example cases ${count === 1 ? 'checks' : 'check'} this`;
  });
}

const copy = document.getElementById('copy');
copy.addEventListener('click', async () => {
  try {
    await navigator.clipboard.writeText(document.getElementById('commands').textContent);
    copy.textContent = 'Copied';
  } catch {
    getSelection().selectAllChildren(document.getElementById('commands'));
    copy.textContent = 'Selected. Copy with your keyboard';
  }
  setTimeout(() => { copy.textContent = 'Copy commands'; }, 2500);
});

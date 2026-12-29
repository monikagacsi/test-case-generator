<img src="testgen/web/static/logo-cards.svg" alt="" width="72">

# Test Case Generator

Turn user stories and OpenAPI files into test cases you can check, edit and
export. An AI writes the drafts, and you decide what is good enough to keep.

The app runs on your own computer. It has no account and no tracking, and it
works with a free local model, Google Gemini's free tier, or Claude.

[Project page](https://monikagacsi.github.io/test-case-generator/) |
[Latest release](https://github.com/monikagacsi/test-case-generator/releases/latest) |
[What changed](./CHANGELOG.md)

![Reviewing a test case next to the requirement it checks](docs/images/review.png)

## Start

You need Python 3.11 or later.

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m testgen
```

On Windows, use `py -m venv .venv` and `.venv\Scripts\activate` for the first two
lines.

Your browser opens `http://127.0.0.1:8321`. Press Ctrl+C in the terminal to stop.
Use `python -m testgen --help` to see the options, such as another port.

If you used the earlier Streamlit version, your cases are still there. The app
copies your old data to `output/backups` before it upgrades it.

## Choose an AI model

Open **AI models** in the app. You need one of these:

| Model | Cost | Where your story goes |
| --- | --- | --- |
| Local model, through [Ollama](https://ollama.com/download) | Free | Stays on your computer |
| [Google Gemini](https://aistudio.google.com/apikey) | Free tier with limits | Google, which may use free-tier content to improve its products |
| [Claude](https://platform.claude.com/settings/keys) | Paid | Anthropic |

**Local model:** install Ollama and run `ollama pull phi4-mini`. To use another
model, download it and type its name on the AI models page. You look after your own
Ollama setup, including whether your computer has enough memory for the model.
Models with `cloud` in their name run on Ollama's servers, so your story is sent there.

**Gemini or Claude:** paste your API key on the AI models page. Keys are saved in
`.env`, which git ignores.

If a model is too busy, the app tries again twice. If it still fails, the app keeps
the finished cases and lets you continue later or with another model. It never
switches by itself. When `gemini-3.8-flash` is overloaded, `gemini-3.5-flash-lite`
is worth a try.

## What you can do

- **Home** shows what is waiting for review, how far each story is, and which
  stories have requirements without a test.
- **Generate** from a pasted story, a Markdown file with many stories, or an
  OpenAPI 3 file. Stories get functional, negative, edge and boundary cases, and
  OpenAPI files get API cases. You see what was found before anything is sent.
- **Review** each case next to the requirement it checks. Click any text with a
  dashed line to edit it. Possible duplicates and vague cases are marked for a
  closer look. Shortcuts: `A` accept, `R` reject, `J` next, `K` back, `U` undo.
- **Coverage** shows which requirements have no test yet, and can add one.
- **Library** keeps every story until you delete it. Deleted items can be restored
  for 30 days.
- **Export** accepted cases as a spreadsheet (CSV with one row per case), CSV for
  test tools (one row per step), Markdown or JSON.
- **Analysis** shows how many cases were created, accepted, edited and rejected,
  and which type of test needs the most correction.

![Which requirements have tests](docs/images/coverage.png)

Files to try are in [`samples`](./samples/).

## Your data

- Cases are saved in `output/review_queue.sqlite3` on your computer. They stay until
  you delete them, whether you exported them or not. Deleted items are removed for
  good after 30 days.
- That file is the only up-to-date copy. Use **Download a backup** in the app from
  time to time. You can restore a backup under **Data and privacy**.
- Only the story or API description you generate from, and the titles of tests it
  already has, are sent to the model you chose. The first time you use an online
  model, the app asks for permission.
- The app only accepts connections from your own computer, and refuses requests
  from other websites.

## Limits

- AI drafts can be wrong or incomplete. A person must check every case before use.
- The app writes test cases. It does not run them.
- It is made for one person on one computer, without accounts or sharing.
- A story can have up to 10,000 characters, and a file up to 2.5 MB.
- OpenAPI endpoints that don't say what success looks like are skipped and listed.
- At work, check that your company allows you to send its requirements to the AI
  provider you choose.

## Run the tests

```sh
python -m pip install -r requirements-dev.txt
python -m playwright install chromium
python -m pytest -q
```

The tests cover the logic, storage and upgrades, each AI provider, every web
address with its protections, and the whole app in a real browser, including
accessibility. AI answers are simulated, so no key is needed and nothing is sent.
They can't tell you how good a real model's answers are.

## Licence

[MIT](./LICENSE), provided as is and without warranty. The Figtree font is included
under the [SIL Open Font License](./testgen/web/static/fonts/OFL.txt).

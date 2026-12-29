# What changed

## 1.0.0

The first full release. The earlier Streamlit version has been replaced by a new app
that runs on your own computer.

**What it does**

- Writes functional, negative, edge and boundary test cases from user stories, and API
  cases from OpenAPI 3 files.
- Shows each case next to the requirement it checks, so you can accept, edit or
  reject it. Coverage shows which requirements have no test yet.
- Exports accepted cases as CSV, Markdown or JSON.
- Works with a free local Ollama model, Google Gemini's free tier, or Claude.
- Keeps your cases on your computer, with backups, undo and 30 days to restore
  deleted items.

**Start it**

You need Python 3.11 or later. Download the source code below, open a terminal in its
folder, and run:

```sh
python3 -m venv .venv
source .venv/bin/activate
python -m pip install -r requirements.txt
python -m testgen
```

**Coming from the Streamlit version?** Copy your `output` folder and your `.env` file
into the new folder. Your cases are backed up before they are upgraded.

**Good to know**

- AI drafts can be wrong or incomplete. A person must check every case before use.
- The app writes test cases. It does not run them.
- It is made for one person on one computer, without accounts or sharing.

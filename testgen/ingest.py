import re
import sys
from uuid import uuid4
from collections import Counter
from pathlib import Path

from pydantic import BaseModel, Field

ID_PATTERN = re.compile(r"\b([A-Za-z]{1,6}-\d+)\b")
HEADING = re.compile(r"^(#{1,6})\s+(.*\S)\s*$")
NUMBERED = re.compile(r"^\s*\d+[.)]\s+(.*\S)\s*$")
LEADING_NUM = re.compile(r"^\s*(\d+)[.)]\s*")
RULE = re.compile(r"^\s*(-{3,}|\*{3,}|_{3,})\s*$")
MAX_STORY_TITLE_CHARS = 200
MAX_STORY_TEXT_CHARS = 10_000


class Story(BaseModel):
    id: str = Field(min_length=1, max_length=64)
    title: str = Field(min_length=1, max_length=MAX_STORY_TITLE_CHARS)
    text: str = Field(min_length=1)
    domain: str = Field(default="", max_length=MAX_STORY_TITLE_CHARS)

    @property
    def criteria(self) -> list[str]:
        return extract_criteria(self.text)


_CRITERIA_LABEL = re.compile(
    r"^\s*(?:[-*+]\s+)?(?:#{1,6}\s+)?[*_]{0,2}acceptance criteria\s*:?\s*[*_]{0,2}\s*:?\s*(.*)$",
    re.IGNORECASE,
)
_LIST_ITEM = re.compile(r"^(\s*)(?:[-*+•]|\d+[.)])\s+(?:\[[ xX]\]\s+)?(.*\S)\s*$")
_STORY_SENTENCE = re.compile(r"^[*_]*(as an?|i want|so that|in order to)\b", re.IGNORECASE)
MAX_CRITERIA = 40


def _plain(text: str) -> str:
    text = re.sub(r"(\*\*|__)(.+?)\1", r"\2", text)
    return re.sub(r"\s+", " ", text).strip()


def extract_criteria(text: str) -> list[str]:
    """Return the acceptance criteria in a story, or an empty list if none are clear."""
    lines = text.splitlines()
    label = next(((i, m) for i, l in enumerate(lines) if (m := _CRITERIA_LABEL.match(l))), None)
    items: list[tuple[int, str]] = []
    if label is not None:
        index, match = label
        if match.group(1).strip():
            items.append((0, match.group(1).strip()))
        for line in lines[index + 1:]:
            if HEADING.match(line) or RULE.match(line):
                break
            if m := _LIST_ITEM.match(line):
                items.append((len(m.group(1).expandtabs(4)), m.group(2)))
            elif not line.strip():
                continue
            elif re.match(r"^\s*\*\*[^*]+:\*\*\s*$", line):
                break  # another bold label starts a new section
            elif items and line[:1].isspace():
                items[-1] = (items[-1][0], f"{items[-1][1]} {line.strip()}")
            else:
                items.append((0, line.strip()))
    else:
        items = [
            (len(m.group(1).expandtabs(4)), m.group(2))
            for line in lines
            if (m := _LIST_ITEM.match(line)) and not _STORY_SENTENCE.match(m.group(2))
        ]
        if len(items) < 2:
            return []
    # Nested bullets explain the one above them, so they are not separate criteria.
    top = min((indent for indent, _ in items), default=0)
    criteria: list[str] = []
    for indent, value in items:
        if indent > top + 1 and criteria:
            criteria[-1] = f"{criteria[-1]} {_plain(value)}"
        else:
            criteria.append(_plain(value))
    return criteria[:MAX_CRITERIA]


# (heading text, body lines, domain)
Block = tuple[str, list[str], str]


def _blocks_by_heading(lines: list[str]) -> list[Block]:
    levels = Counter(len(m.group(1)) for l in lines if (m := HEADING.match(l)))
    if sum(levels.values()) < 2:
        return []
    # Story level = the most common heading level; ties go to the shallowest
    story_level = sorted(levels, key=lambda lv: (-levels[lv], lv))[0]

    blocks: list[Block] = []
    current: Block | None = None
    domain = ""
    for line in lines:
        m = HEADING.match(line)
        if m:
            level = len(m.group(1))
            if level == story_level:
                current = (m.group(2), [], domain)
                blocks.append(current)
                continue
            if level < story_level:
                current = None  # a higher-level heading ends the current story
                if level == story_level - 1 and level >= 2:
                    domain = m.group(2)
                continue
        if current is not None:
            current[1].append(line)
    return blocks


def _blocks_by_number(lines: list[str]) -> list[Block]:
    blocks: list[Block] = []
    current: Block | None = None
    for line in lines:
        m = NUMBERED.match(line)
        if m:
            current = (m.group(1), [], "")
            blocks.append(current)
        elif current is not None:
            current[1].append(line)
    return blocks if len(blocks) >= 2 else []


def _blocks_by_paragraph(text: str) -> list[Block]:
    paras = [p.strip() for p in re.split(r"\n\s*\n", text) if p.strip()]
    return [(p.splitlines()[0], p.splitlines()[1:], "") for p in paras]


def _labeled_user_story_block(text: str) -> Block | None:
    lines = text.splitlines()
    label_pattern = re.compile(r"^\s*\*\*User Story:\*\*\s*(.*)$", re.IGNORECASE)
    label = next(
        (
            (index, match)
            for index, line in enumerate(lines)
            if (match := label_pattern.match(line))
        ),
        None,
    )
    if label is None:
        return None

    label_index, match = label
    story_lines = [match.group(1).strip()] if match.group(1).strip() else []
    for line in lines[label_index + 1:]:
        stripped = line.strip()
        if not stripped:
            if story_lines:
                break
            continue
        if re.match(r"^\*{0,2}Acceptance Criteria:\*{0,2}$", stripped, re.IGNORECASE):
            break
        story_lines.append(stripped)

    story_sentence = " ".join(story_lines)
    title = suggest_title(story_sentence)
    body = "\n".join(
        line for index, line in enumerate(lines)
        if index != label_index
    ).strip()
    return (title or "User Story", body.splitlines(), "")


def _single_story_block(text: str) -> list[Block]:
    """Keep one unlabelled story and its acceptance criteria together."""
    if sum(bool(_CRITERIA_LABEL.match(l)) for l in text.splitlines()) != 1:
        return []
    lines = [l for l in text.splitlines() if l.strip()]
    if _CRITERIA_LABEL.match(lines[0]):
        return []
    head = HEADING.match(lines[0])
    title = _plain(head.group(2) if head else lines[0])[:MAX_STORY_TITLE_CHARS]
    return [(title, lines[1:] if head else lines, "")]


def parse_stories(text: str) -> list[Story]:
    lines = text.splitlines()
    labeled_story = _labeled_user_story_block(text)
    blocks = (
        _blocks_by_heading(lines)
        or _blocks_by_number(lines)
        or ([labeled_story] if labeled_story is not None else [])
        or _single_story_block(text)
        or _blocks_by_paragraph(text)
    )

    stories: list[Story] = []
    seen: set[str] = set()
    for i, (head, body_lines, domain) in enumerate(blocks, start=1):
        body = "\n".join(l for l in body_lines if not RULE.match(l)).strip()

        num = LEADING_NUM.match(head)
        title = LEADING_NUM.sub("", head).strip()
        story_id = f"US-{int(num.group(1)):02d}" if num else f"US-{i:02d}"

        m = ID_PATTERN.search(title)
        if m:  # an explicit ID like "US-07: Login" wins
            story_id = m.group(1)
            title = (title[: m.start()] + title[m.end():]).strip(" :-–—.")
        if story_id in seen:
            story_id = f"{story_id}-{i}"
        seen.add(story_id)

        if not title:
            title = (body or head)[:60]
        story_text = f"{title}\n{body}".strip()
        if len(story_text) > (
            MAX_STORY_TEXT_CHARS + MAX_STORY_TITLE_CHARS + 1
        ):
            raise ValueError(
                "Each Markdown user story must be "
                f"{MAX_STORY_TEXT_CHARS:,} characters or fewer."
            )
        stories.append(
            Story(id=story_id, title=title, text=story_text, domain=domain)
        )
    return stories


def suggest_title(text: str) -> str:
    """Name a story from its "I want to ..." part, or else its first line."""
    flat = _plain(re.sub(r"(?m)^\s*(?:[-*+]\s+|#{1,6}\s+)", "", text.split("Acceptance")[0]))
    want = re.search(r"\bI want (?:to )?(.+?)(?:,?\s*so that\b|[.]|$)", flat, re.IGNORECASE)
    first = next((_plain(l.lstrip("#*- ")) for l in text.splitlines() if l.strip()), "")
    title = (want.group(1) if want else first).strip(" ,.*")
    title = title[:1].upper() + title[1:]
    if len(title) > 80:
        title = title[:80].rsplit(" ", 1)[0] + "…"
    return title


def story_from_text(title: str, text: str) -> Story:
    """Create one uniquely identified story from user-provided text."""
    normalized_text = text.strip()
    normalized_title = title.strip() or suggest_title(normalized_text)
    if not normalized_text:
        raise ValueError("User story text cannot be empty.")
    if len(normalized_text) > MAX_STORY_TEXT_CHARS:
        raise ValueError(
            f"User story text must be {MAX_STORY_TEXT_CHARS:,} characters or fewer."
        )
    return Story(
        id=f"US-TEXT-{uuid4().hex[:8]}",
        title=normalized_title[:MAX_STORY_TITLE_CHARS],
        text=normalized_text,
    )


def load_stories(path: str | Path) -> list[Story]:
    return parse_stories(Path(path).read_text(encoding="utf-8"))


if __name__ == "__main__":
    for s in load_stories(sys.argv[1]):
        print(f"{s.id:6} | {s.domain[:28]:28} | {s.title[:50]}")

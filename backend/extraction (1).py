"""Turn an uploaded consent form into numbered sections the model can cite.

Steps:
1. Get raw text out of a PDF (one string per page) or pasted text.
2. Split that text into sections, using headings when the form has them
   and falling back to paragraph-sized chunks when it doesn't.
3. Give every section a short id ("S1", "S2", ...) so the model can cite it
   and the UI can show the original wording.
"""

from __future__ import annotations

import io
import re
from dataclasses import dataclass, asdict

import pdfplumber

# Keep prompts small and cheap. Forms longer than this get truncated (and the
# response says so) rather than sending a huge request.
MAX_WORDS = 16000
# When a form has no headings, chunk paragraphs into roughly this many words.
CHUNK_WORDS = 160


@dataclass
class Section:
    id: str
    title: str
    text: str
    page: int | None = None

    def to_dict(self) -> dict:
        return asdict(self)


# A line counts as a heading if it is short and looks like one of:
#   "1. Risks"  "2) Benefits"  "III. ALTERNATIVES"  "RISKS OF ANESTHESIA"  "Risks:"
_NUMBERED = re.compile(r"^\s*(\d{1,2}|[IVX]{1,5}|[A-H])[.)]\s+\S")
_TRAILING_COLON = re.compile(r"^[A-Z][A-Za-z ,/&()'-]{2,60}:\s*$")


def is_heading(line: str) -> bool:
    line = line.strip()
    if not line or len(line) > 80:
        return False
    words = line.split()
    # Numbered headings can be long questions ("3. What will happen if I take part in this study?")
    if _NUMBERED.match(line) and not line.endswith(".") and len(words) <= 16:
        return True
    if len(words) > 10:
        return False
    letters = [c for c in line if c.isalpha()]
    if len(letters) >= 4 and all(c.isupper() for c in letters):
        return True
    if _TRAILING_COLON.match(line):
        return True
    return False


def extract_pdf_pages(data: bytes) -> list[str]:
    """Return the text of each page. Scanned PDFs with no text layer return ''."""
    pages: list[str] = []
    with pdfplumber.open(io.BytesIO(data)) as pdf:
        for page in pdf.pages:
            pages.append(page.extract_text() or "")
            page.close()  # free each page's memory right away; long PDFs can exceed a small server's RAM
    return pages


def _clean(text: str) -> str:
    text = text.replace("\r\n", "\n").replace("\r", "\n")
    text = re.sub(r"[ \t]+", " ", text)
    # Re-join words hyphenated across a line break: "anes-\nthesia" -> "anesthesia"
    text = re.sub(r"(\w)-\n(\w)", r"\1\2", text)
    return text.strip()


def split_sections(pages: list[str]) -> list[Section]:
    """Split page texts into titled sections. Page numbers are 1-based."""
    raw: list[tuple[str, list[str], int]] = []  # (title, lines, page)
    title, lines, start_page = "Introduction", [], 1

    for page_no, page_text in enumerate(pages, start=1):
        for line in _clean(page_text).split("\n"):
            if is_heading(line):
                if any(l.strip() for l in lines):
                    raw.append((title, lines, start_page))
                title = line.strip().rstrip(":")
                lines, start_page = [], page_no
            else:
                lines.append(line)
    if any(l.strip() for l in lines):
        raw.append((title, lines, start_page))

    # If we found almost no headings, chunk by paragraphs instead so citations
    # still point somewhere useful.
    if len(raw) <= 1:
        return _chunk_paragraphs(pages)

    # Research forms often list visits as labelled paragraphs inside one section
    # ("Screening Visit (Day -28 to Day -1): This visit will..."). Give each its
    # own section so citations point at the exact visit.
    pieces: list[tuple[str, str, int]] = []
    for t, ls, p in raw:
        body = _join_lines(ls)
        paragraphs = body.split("\n\n")
        labelled = [_is_label_par(par) for par in paragraphs]
        if sum(labelled) < 2:
            # PDFs lose blank lines, so also try breaking where a label starts right after a sentence.
            alt = [x.strip() for x in _LABEL_AFTER_SENTENCE.split(body) if x.strip()]
            alt_labelled = [_is_label_par(par) for par in alt]
            if sum(alt_labelled) >= 2:
                paragraphs, labelled = alt, alt_labelled
        if sum(labelled) >= 2:
            # keep any intro paragraphs that come before the first label under the section title
            first = labelled.index(True)
            if first:
                pieces.append((t, "\n\n".join(paragraphs[:first]), p))
            for par, is_l in zip(paragraphs[first:], labelled[first:]):
                if is_l:
                    label = _LABEL.match(par).group(1).strip()
                    pieces.append((label, par, p))
                else:  # an unlabelled paragraph after a label belongs to that label's section
                    title, prev, pg = pieces[-1]
                    pieces[-1] = (title, prev + "\n\n" + par, pg)
        else:
            pieces.append((t, body, p))

    return [Section(id=f"S{i}", title=t, text=b, page=p if len(pages) > 1 else None)
            for i, (t, b, p) in enumerate(pieces, start=1)]


# "Screening Visit (Day -28 to Day -1): text..." -> label before the colon, at most 10 words
_LABEL = re.compile(r"^([A-Z][^:\n]{2,80}?):\s+\S")
_LABEL_AFTER_SENTENCE = re.compile(r"(?<=[.!?])\s+(?=[A-Z][^:.!?\n]{2,80}:\s)")


def _is_label_par(par: str) -> bool:
    m = _LABEL.match(par)
    return bool(m) and len(m.group(1).split()) <= 10


def _join_lines(lines: list[str]) -> str:
    """Join wrapped lines into paragraphs; blank lines separate paragraphs."""
    paragraphs, current = [], []
    for line in lines:
        if line.strip():
            current.append(line.strip())
        elif current:
            paragraphs.append(" ".join(current))
            current = []
    if current:
        paragraphs.append(" ".join(current))
    return "\n\n".join(paragraphs)


def _chunk_paragraphs(pages: list[str]) -> list[Section]:
    sections: list[Section] = []
    buf: list[str] = []
    buf_page = 1
    count = 0

    def flush():
        nonlocal buf, count
        if buf:
            n = len(sections) + 1
            text = "\n\n".join(buf)
            first_words = " ".join(text.split()[:6])
            sections.append(Section(id=f"S{n}", title=f"Part {n}: {first_words}...", text=text,
                                    page=buf_page if len(pages) > 1 else None))
        buf, count = [], 0

    for page_no, page_text in enumerate(pages, start=1):
        for para in re.split(r"\n\s*\n", _clean(page_text)):
            para = " ".join(para.split())
            if not para:
                continue
            if not buf:
                buf_page = page_no
            buf.append(para)
            count += len(para.split())
            if count >= CHUNK_WORDS:
                flush()
    flush()
    return sections


def truncate(sections: list[Section], max_words: int = MAX_WORDS) -> tuple[list[Section], bool]:
    """Keep whole sections until the word budget runs out."""
    kept, total = [], 0
    for s in sections:
        n = len(s.text.split())
        if kept and total + n > max_words:
            return kept, True
        kept.append(s)
        total += n
    return kept, False


def load_document(*, pdf_bytes: bytes | None = None, text: str | None = None) -> list[Section]:
    if pdf_bytes is not None:
        pages = extract_pdf_pages(pdf_bytes)
    elif text is not None:
        pages = [text]
    else:
        raise ValueError("Provide a PDF or text.")
    if not any(p.strip() for p in pages):
        raise ValueError(
            "No text found. If this is a scanned PDF or photo, try pasting the text instead "
            "(photo upload is planned for a later prototype)."
        )
    return split_sections(pages)

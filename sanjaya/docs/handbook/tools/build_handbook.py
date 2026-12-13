"""Builds the handbook HTML from the chapter files in ../src (standard library only).

Markup understood in chapter files:
  # Chapter title     starts a new page and appears in the contents
  ## / ###            section headings
  - item, 1. item     lists (indent two spaces to nest)
  | a | b |           tables (second line is the |---| separator)
  ```                 code block
  ::: kind Title      boxed note (kind: idea, term, warn, check, source), closed by :::
  {{screen:id}}       labelled screenshot with its legend table
  {{demo:2,3}}        Guided Demo step screenshots
  {{diagram:name}}    diagram from diagrams.py
  {{table:name}}      generated data table from diagrams.py
  [PUBLIC] [PREDICTED] [SIMULATED]   data labels
  [CONFIRM: text]     visible placeholder for an unconfirmed fact
"""

from __future__ import annotations

import html
import json
import re
from pathlib import Path

import diagrams

HERE = Path(__file__).resolve().parent
BOOK = HERE.parent
SHOTS = BOOK / "screenshots"
BUILD = BOOK / "build"

DATA_LABELS = {"PUBLIC": "public", "PREDICTED": "predicted", "SIMULATED": "simulated"}


def inline(text: str) -> str:
    codes: list[str] = []

    def keep(match: re.Match) -> str:
        codes.append(f"<code>{html.escape(match.group(1))}</code>")
        return f"\x00{len(codes) - 1}\x00"

    text = re.sub(r"`([^`]+)`", keep, text)
    text = html.escape(text, quote=False)
    text = re.sub(r"\*\*(.+?)\*\*", r"<strong>\1</strong>", text)
    text = re.sub(r"(?<![\w*])\*(?!\s)(.+?)(?<!\s)\*(?![\w*])", r"<em>\1</em>", text)
    text = re.sub(r"\[CONFIRM:\s*([^\]]+)\]", r'<span class="confirm">[CONFIRM: \1]</span>', text)
    for word, css in DATA_LABELS.items():
        text = text.replace(f"[{word}]", f'<span class="tag {css}">{word}</span>')
    return re.sub(r"\x00(\d+)\x00", lambda m: codes[int(m.group(1))], text)


class Builder:
    def __init__(self) -> None:
        self.manifest = json.loads((SHOTS / "manifest.json").read_text(encoding="utf-8"))
        self.figure = 0
        self.chapters: list[tuple[str, str, list[tuple[str, str]]]] = []
        self.used_screens: set[str] = set()

    def caption(self, text: str) -> str:
        self.figure += 1
        return f"<figcaption><b>Figure {self.figure}.</b> {inline(text)}</figcaption>"

    def screen(self, ident: str) -> str:
        spec = self.manifest[ident]
        self.used_screens.add(ident)
        from_top = f"../screenshots/{ident}.jpg"
        width, height = jpeg_size(SHOTS / f"{ident}.jpg")
        # Keep tall, narrow panels from being blown up to the full page width.
        ratio = width / height
        percent = 94 if ratio >= 1.45 else 76 if ratio >= 1.0 else 58 if ratio >= 0.7 else 42
        rows = "".join(
            f'<tr><td class="num"><span>{i}</span></td><td><strong>{inline(name)}</strong></td><td>{inline(meaning)}</td></tr>'
            for i, (name, meaning) in enumerate(spec["items"], 1)
        )
        return (
            f'<figure class="screen"><img src="{from_top}" style="width:{percent}%" alt="{html.escape(spec["title"])}">'
            f'{self.caption(spec["title"])}</figure>'
            f'<table class="legend"><thead><tr><th>No.</th><th>Item</th><th>What it means and does</th></tr></thead><tbody>{rows}</tbody></table>'
        )

    def demo(self, numbers: str) -> str:
        parts = []
        for number in numbers.split(","):
            parts.append(
                f'<figure class="demo"><img src="../screenshots/demo{number}.jpg" alt="Guided Demo step {number}">'
                f"{self.caption(f'Guided Demo, step {number}')}</figure>"
            )
        return "".join(parts)

    def diagram(self, name: str) -> str:
        title, svg = diagrams.DIAGRAMS[name]()
        return f'<figure class="diagram">{svg}{self.caption(title)}</figure>'

    def convert(self, text: str, chapter_id: str) -> str:
        lines = text.split("\n")
        out: list[str] = []
        paragraph: list[str] = []
        lists: list[str] = []
        boxes = 0
        sections: list[tuple[str, str]] = []
        title = chapter_id
        i = 0

        def flush() -> None:
            if paragraph:
                out.append(f"<p>{inline(' '.join(paragraph))}</p>")
                paragraph.clear()

        def close_lists(depth: int = 0) -> None:
            while len(lists) > depth:
                out.append(f"</li></{lists.pop()}>")

        while i < len(lines):
            line = lines[i].rstrip()
            bullet = re.match(r"^(\s*)([-*]|\d+\.)\s+(.*)$", line)
            if line.startswith("```"):
                flush(), close_lists()
                block = []
                i += 1
                while not lines[i].startswith("```"):
                    block.append(lines[i])
                    i += 1
                out.append(f"<pre><code>{html.escape(chr(10).join(block))}</code></pre>")
            elif line.startswith(":::"):
                flush(), close_lists()
                head = line[3:].strip()
                if head:
                    kind, _, box_title = head.partition(" ")
                    out.append(f'<div class="box {kind}">' + (f'<div class="box-title">{inline(box_title)}</div>' if box_title else ""))
                    boxes += 1
                else:
                    out.append("</div>")
                    boxes -= 1
            elif line.startswith("{{"):
                flush(), close_lists()
                kind, _, arg = line.strip("{}").partition(":")
                if kind == "screen":
                    out.append(self.screen(arg))
                elif kind == "demo":
                    out.append(self.demo(arg))
                elif kind == "diagram":
                    out.append(self.diagram(arg))
                elif kind == "table":
                    out.append(diagrams.TABLES[arg]())
                else:
                    raise ValueError(f"unknown directive {line}")
            elif line.startswith("#"):
                flush(), close_lists()
                level = len(line) - len(line.lstrip("#"))
                heading = line[level:].strip()
                if level == 1:
                    title = heading
                    out.append(f'<h1 id="{chapter_id}">{inline(heading)}</h1>')
                elif level == 2:
                    anchor = f"{chapter_id}-s{len(sections) + 1}"
                    sections.append((anchor, heading))
                    out.append(f'<h2 id="{anchor}">{inline(heading)}</h2>')
                else:
                    out.append(f"<h{level}>{inline(heading)}</h{level}>")
            elif line.startswith("|"):
                flush(), close_lists()
                rows = []
                while i < len(lines) and lines[i].startswith("|"):
                    rows.append([c.strip().replace("\\|", "|") for c in re.split(r"(?<!\\)\|", lines[i].strip())[1:-1]])
                    i += 1
                i -= 1
                head = "".join(f"<th>{inline(c)}</th>" for c in rows[0])
                body = "".join("<tr>" + "".join(f"<td>{inline(c)}</td>" for c in r) + "</tr>" for r in rows[2:])
                out.append(f"<table><thead><tr>{head}</tr></thead><tbody>{body}</tbody></table>")
            elif bullet:
                flush()
                depth = len(bullet.group(1)) // 2 + 1
                tag = "ul" if bullet.group(2) in "-*" else "ol"
                if depth > len(lists):
                    start = "" if tag == "ul" or bullet.group(2) == "1." else f' start="{bullet.group(2)[:-1]}"'
                    out.append(f"<{tag}{start}><li>")
                    lists.append(tag)
                else:
                    close_lists(depth)
                    out.append("</li><li>")
                out.append(inline(bullet.group(3)))
            elif not line:
                flush()
                following = next((l for l in lines[i + 1:] if l.strip()), "")
                if not re.match(r"^\s*([-*]|\d+\.)\s+", following):
                    close_lists()
            elif lists and line.startswith("  "):
                out.append(" " + inline(line.strip()))
            else:
                close_lists()
                paragraph.append(line.strip())
            i += 1
        flush(), close_lists()
        assert boxes == 0, f"unclosed ::: box in {chapter_id}"
        self.chapters.append((chapter_id, title, sections))
        return f'<section class="chapter">{"".join(out)}</section>'


def jpeg_size(path: Path) -> tuple[int, int]:
    data = path.read_bytes()
    i = 2
    while i < len(data):
        marker = data[i + 1]
        length = int.from_bytes(data[i + 2:i + 4], "big")
        if marker in (0xC0, 0xC1, 0xC2):
            return int.from_bytes(data[i + 7:i + 9], "big"), int.from_bytes(data[i + 5:i + 7], "big")
        i += 2 + length
    raise ValueError(path)


def contents(builder: Builder, pages: dict[str, int]) -> str:
    rows = []
    for chapter_id, title, sections in builder.chapters:
        rows.append(f'<li class="toc-chapter"><a href="#{chapter_id}"><span>{inline(title)}</span><b>{pages.get(chapter_id, "")}</b></a></li>')
        for anchor, heading in sections:
            rows.append(f'<li class="toc-section"><a href="#{anchor}"><span>{inline(heading)}</span><b>{pages.get(anchor, "")}</b></a></li>')
    return f'<section class="chapter toc"><h1>Contents</h1><ul>{"".join(rows)}</ul></section>'


def main() -> None:
    BUILD.mkdir(exist_ok=True)
    builder = Builder()
    bodies = [builder.convert(path.read_text(encoding="utf-8"), f"c{path.stem.split('_')[0]}")
              for path in sorted((BOOK / "src").glob("*.md")) if not path.stem.startswith("00")]
    cover_path = BOOK / "src" / "00_cover.html"
    cover = cover_path.read_text(encoding="utf-8") if cover_path.exists() else ""
    pages_path = BUILD / "pages.json"
    pages = json.loads(pages_path.read_text(encoding="utf-8")) if pages_path.exists() else {}
    css = (HERE / "handbook.css").read_text(encoding="utf-8")
    document = (
        '<!doctype html><html lang="en"><head><meta charset="utf-8"><title>SANJAYA Project Handbook</title>'
        f"<style>{css}</style></head><body>{cover}{contents(builder, pages)}{''.join(bodies)}</body></html>"
    )
    (BUILD / "handbook.html").write_text(document, encoding="utf-8")
    unused = sorted(set(builder.manifest) - builder.used_screens)
    print(f"chapters={len(builder.chapters)} figures={builder.figure} unused_screens={unused}")


if __name__ == "__main__":
    main()

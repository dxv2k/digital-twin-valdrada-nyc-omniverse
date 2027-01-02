"""Checks the wording of the built deck and report against the glossary.

    uv run python docs/spatialos/slides/terms.py        (after build.sh)

Main slides: no synonym of a glossary term, no internal label or code identifier, at most 40 words of running
text (`\\rt{...}`). Report: the same synonyms, outside the glossary table and the references.
"""
from __future__ import annotations

import re
import subprocess
import sys
from pathlib import Path

HERE = Path(__file__).resolve().parent
LIMIT = 40
SYNONYMS = r"""voxels?|ticks?|claim(?:s|ed)?|bod(?:y|ies)|intrusions?|kernels?|spatial\ os|owners?\ of\ the\ space|owners?
    |box(?:es)?|blocks?|keep-out|closed\ volumes?|decision\ rounds?|supervisor|given\ up|gave\ up|refus\w+
    |silent|lost\ drones?|programs?|contingency\ volumes?|blocking\ intervals?|in\ the\ air|notices?|pads?|managed\ unit
    |reservation\ services?|drones?|flight-centric|intended\ airborne|given\ flights?"""
LABELS = r"""SIG_\w+|-?E(?:BUSY|ACCES|AGAIN|PERM)|\w+\(\)|\bC\d{1,2}\b|introduced|unix|system\ calls?|cascades?|our\ view
    |novel\w*|powerful|simply|COMMITTED|LOST|s_small|s1k|s10k|!"""


# proper names of venues and repositories, not terms of this study
VENUES = r"Drones \(MDPI\)|dos-kernel"


def pages(pdf: str) -> list[str]:
    out = subprocess.run(["pdftotext", str(HERE / pdf), "-"], capture_output=True, text=True, check=True).stdout
    return [re.sub(r"\s+", " ", p) for p in out.split("\f")]


def hits(text: str) -> list[str]:
    return ([m.group(0) for m in re.finditer(rf"\b(?:{SYNONYMS})\b", text, re.X | re.I)]
            + [m.group(0) for m in re.finditer(rf"(?:{LABELS})", text, re.X | (0 if text.isupper() else re.I))
               if m.group(0) not in ("lost", "Lost", "committed")])


def macro_args(src: str, name: str) -> list[str]:
    found, i = [], 0
    while (i := src.find(name + "{", i)) >= 0:
        j = i = i + len(name) + 1
        depth = 1
        while depth:
            depth += {"{": 1, "}": -1}.get(src[j], 0) if src[j - 1] != "\\" else 0
            j += 1
        found.append(src[i:j - 1])
    return found


def words(tex: str) -> int:
    tex = re.sub(r"(?<!\\)%.*", "", tex)  # source comments are not on the slide
    tex = re.sub(r"\\(?:paren|text)?cite\{([^}]*)\}", lambda m: " ".join("Author Year" for _ in m[1].split(",")), tex)
    tex = re.sub(r"\\N\{[^}]*\}", "9", tex)
    tex = re.sub(r"\$[^$]*\$", "x", tex)
    tex = re.sub(r"\\[a-zA-Z]+|\\.|[{}~]", " ", tex)
    return sum(bool(re.search(r"\w", w)) for w in tex.split())


def main() -> None:
    main_part = (HERE / "deck.tex").read_text().split("%%BODY", 1)[1].split("\\appendix", 1)[0]
    main_part = re.sub(r"\\input\{((?:lit|part1|part2|method|eval)/[^}]+)\}", lambda m: (HERE / f"{m[1].removesuffix('.tex')}.tex").read_text(), main_part)
    frames = re.findall(r"\\begin\{frame\}(.*?)\\end\{frame\}", main_part, re.S)
    text = pages("spatialos-slides.pdf")
    bad, counts = 0, []
    for n, (src, page) in enumerate(zip(frames, text), 1):
        title = re.match(r"\[[^]]*\]\{(.*)\}", src)
        title = title[1] if title else "Title"
        page_hits = [] if title in ("Title", "Glossary") else hits(re.sub(VENUES, "", page))
        k = sum(words(a) for a in macro_args(src, "\\rt"))
        if n > 1:
            counts.append(k)
        bad += len(page_hits) + (k > LIMIT)
        print(f"{n:2d}  {k:2d} words  {title}  {page_hits or ''}")
    print(f"running text per main slide: max {max(counts)}, median {sorted(counts)[len(counts) // 2]}")
    report = " ".join(pages("spatialos-report.pdf"))
    a = re.search(r"Table \d+: Glossary", report).start()
    b = report.index("Literature review", a)
    body = report[report.index("Abstract"):a] + report[b:report.rindex("References ")]
    found = [h for h in hits(body) if h.lower() not in ("unix", "system calls", "introduced", "s1k")]
    print(f"main slides: {bad} findings; report: {len(found)} findings {found or ''}")
    sys.exit(bool(bad or found))


if __name__ == "__main__":
    main()

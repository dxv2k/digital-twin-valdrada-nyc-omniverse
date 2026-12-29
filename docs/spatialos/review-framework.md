# Spatial OS: review framework for AI-assisted research

A check every deck, report and proposal of this project must pass before it goes to the professor or a venue.
It turns the six "AI fingerprints" a paper reviewer described into checks on our own artefacts.

| | |
|---|---|
| Source | Reel by gukuma (reviewer for CHI, UbiComp, DIS, IUI, DRS, ICED, AI EDAM, Frontiers in AI), posted 2026-12-28, https://www.instagram.com/reel/DherTcKKBJl/ |
| His rule | "Using AI to polish and edit your writing? Totally fine. But if AI is doing your methods, your analysis, your results, then you're screwed." |
| Why it matters | He does not reject a paper for the signs; he rejects it because the signs show "a really interesting idea, badly tested". |
| Applies to | `slides/spatialos-slides.pdf` (deck), `slides/spatialos-report.pdf` (report), `slides/spatialos-proposals.pdf` (proposals), `slides/concepts.md`, the code under `spatialos/` |
| Written | 2026-12-29 |

## Rule 0: who owns what

```mermaid
flowchart LR
  A["Authors decide<br/>question, method, analysis,<br/>what a result means"] --> P["Deck / report / proposals"]
  AI["AI agents<br/>draft text, figures, code,<br/>literature notes"] --> C{"Author checked it?<br/>(can explain it without<br/>the AI text)"}
  C -->|yes| P
  C -->|no| X["Not used"]
```

| Part | AI may | An author must |
|---|---|---|
| Wording, layout, figures | draft and polish | read every slide and every sentence |
| Literature notes | find papers, draft the four fields | open the paper and confirm the sentence we cite it for |
| Method | propose options | choose it, and write why (check 1) |
| Code and runs | write code, run it | know what each condition and metric measures |
| Results and claims | draft the sentence | match the claim to the question and the evidence (check 5) |

## The six checks

Each check: the reviewer's sign, how it would show in this project, how to check it, when it passes.

### Check 1: why this method?

Sign: "We tried this, then this, then this, and this is the result. But why did you try this? What did you expect to see? Nobody says."

Where it can show here:
- The OS parts behind RQ1-RQ6: cells and reservations (RQ1), one OS state with towers and notification (RQ2), lost link and unknown objects (RQ3), scheduler order (RQ4), exclusive reservation (RQ5), score and budget (RQ6).
- Run conditions A-E and the scenarios (synthetic city, NYC 4x4 km, NYC 10 km).
- Proposals: ray casting for line of sight, Monte Carlo runs, min-max scaling, weighted sum, pairwise weights.

Check: fill one row per method; a row with an empty "why" or "expected before running" fails.

| RQ / proposal | Method | Why this one, against which alternative | Expected result, written before the run | Result |
|---|---|---|---|---|

Pass: every row filled; any method added after a first one failed is said so in the deck.

### Check 2: notation left unexplained

Sign: "M1 moderates the effect of T1 on C1 (see Table 3)", with T1 never defined.

Where it can show here:
- Symbols: RQ1-RQ6, V(b), S(b), a(b), p(b), x_k, w_k, C_b, K(P), lambda_b, s (block edge), N, and the numbers from `numbers.tex`.
- Code names leaking into slides: claim, voxel, tick, intrusion, kernel, `SIG_*`, `-EBUSY`, C1-C27 concept labels. `terms.py` already fails the build on these (`SYNONYMS`, `LABELS`); the term table is in `slides/concepts.md`.

Check: list every symbol in the PDF; for each, find the first slide where it appears and confirm the body text or the glossary defines it there or earlier.

Pass: every symbol defined at first use; `terms.py` reports 0 findings.

### Check 3: in the table, not in the text

Sign: a term pops up in a table or figure; searching the text for it gives nothing.

Where it can show here:
- The framework table (Problem, Method, Evaluation, Gap), the source-quality tables (S2 / OA, peer-reviewed), the evaluation tables (loss of separation, served share, computing time per step, real-time factor), the figure labels and axis names.

Check: for each column header, row label, axis label and legend entry, search `pdftotext` of the running text (`\rt{}` lines and the report body). A term found only inside tables and figures fails.

Pass: every table and figure term is explained once in running text or in the glossary.

### Check 4: the same caution everywhere

Sign: "Interpret with caution" once in the methods, once in the results, again in the limitations, almost word for word.

Where it can show here:
- "designed, not built", "proposed", "not tested", "example", "our assumption" on many slides.

Check: count each hedge phrase across the PDF. Keep one convention for status (orange = designed or proposed, said once on the title slide) and put the real limitations, each stated once and specifically, on "Threats to validity".

Pass: no hedge sentence repeated word for word; each limitation names what it affects and by how much.

### Check 5: the analysis answers a different question

Sign: the question is "why do people stop using the app?", the analysis answers "how often do they open it?", and the claim then says it explained why.

Check: one row per research question; the question, the metric and the claim must ask the same thing.

| RQ | Question as asked | What was measured | Claim on the conclusion slide | Same question? |
|---|---|---|---|---|

Risks already known in this project:
- **RQ5** asks how much demand exclusive reservation admits; the runs measure the served share in our synthetic and NYC scenarios. A claim about city airspace capacity in general would overreach.
- **RQ6** (score and budget) is designed, not built: no measured claim may be made for it.
- **Scale:** in the demo, 10,000 is the number of agents registered (9,251 delivered), not the number airborne at once. The deck's agent-view slide gives timing for a run with 732 airborne and says 10,000 was not tested; claims must keep that distinction.
- **Report:** `report.tex` still describes prices, while the deck now asks for a score; the two must ask the same question.
- **Proposals A:** the question is "how many people pay attention to this space?"; until gaze is measured, the analysis measures line of sight only, so the claim must be visibility, not attention.

Pass: every row says "same"; any narrower measurement is stated as narrower in the claim.

### Check 6: citations that say less than we claim

Sign: "AI improves learning for all students [12]", where [12] studied one class of 24 students for one semester. "I actually read the papers you cite."

Where it can show here:
- The 23 reviewed works and every `\cite` in the deck, the report and the proposals.
- Already done: venue, peer review and citation counts on every paper slide and on the two source-quality slides; non-peer-reviewed works marked with a dagger.
- Not yet done: a record of how deeply each source was read. Known shallow reads: Basch 2014 and Dalton 2015 (abstract only), Saaty 1990 (bibliographic record only), ITF 2024 canal fee (search extract only).

Check: one row per cited claim.

| Key | Our sentence | What the source says (quote, page) | Read level: full text / abstract / record | Scope matches? |
|---|---|---|---|---|

Pass: every claim we rest an argument on is backed by a full-text read and a quote; abstract-only or record-only sources support only background, never a result or a number.

## Gate before anything leaves the team

| # | Check | Evidence that it passed | Checked by | Date |
|---|---|---|---|---|
| 0 | Every author can explain every method, result and claim without the AI text | | | |
| 1 | Why-this-method table filled | | | |
| 2 | Every symbol defined at first use; `terms.py` 0 findings | | | |
| 3 | No table or figure term missing from the text | | | |
| 4 | No repeated hedge; limitations once, specific | | | |
| 5 | Question = metric = claim for RQ1-RQ6 and each proposal | | | |
| 6 | Claim-to-source table done; no result rests on a shallow read | | | |
| + | Build exit 0, no overfull pages, every changed slide looked at | | | |

## Status on 2026-12-29

| # | Deck | Report | Proposals |
|---|---|---|---|
| 1 | Method slides give a reason per OS part; expected results before the runs not stated | not checked | reason for attention first given; ray casting and Monte Carlo against alternatives not given |
| 2 | `terms.py` 0 findings; symbol-by-symbol check not run | not checked | not checked |
| 3 | not checked | not checked | not checked |
| 4 | status markers repeat on many slides; not counted | not checked | not checked |
| 5 | risks listed under check 5; table not filled | known mismatch: prices against score | visibility against attention risk named |
| 6 | venue, peer review and citations shown; read level not recorded | not checked | 4 shallow reads named |

Proposals after two review rounds (29 Dec; reviews in `spatialos-reviews/proposals-r1/`: `review.md`, `citations.md`, `review-r2.md`): round 1 found 8 blockers, 18 major, 13 citation findings; round 2 found 27 of 37 fixed, 3 new blockers; all fixed in the rebuilt deck (21 slides). Open: check 0 (authors), choices marked ‡ to confirm, AdvMOB read from a summary only, Kennedy 2001 abstract only, M2 not yet passed on the north wall alone. No third review run.

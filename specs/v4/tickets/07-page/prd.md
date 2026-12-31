# 07 The page

`src/lyra/page.py` makes one HTML file from a run, written as `page.html` beside it as soon as all are judged, and again after a label changes.

1. **On top:** the table, the verdicts and the notes, as in the terminal.
2. **Then, for each variant, the answers that decided:** the questions whose `right` or `made_up` differs from the first row, won and lost apart. Side by side: both answers, with the serious additions marked and the small ones marked lighter, the label, who gave it, and the id. Under them, folded: the expected quote, and what each was given.
3. **Then, folded:** all other answers that have a serious addition, by row, and the pairs on which the judge disagreed with itself.
4. **How to disagree** stands on it once: tell Claude the id and what is right, for instance `k3f9ab isn't made up`.
   A question that is won in one of the two and lost in the other stands in a group of its own. The top links to each group.
5. If nothing decided: it says so, and shows the rest.
6. **One file without scripts, that loads nothing.** Every text from the target, the questions and the judge is escaped, and a `Content-Security-Policy` forbids everything but its own styles. Texts over 3,000 characters fold.
7. Readable at 400 pixels and at 1,600, in a light and a dark system, and with colour not the only mark.
8. It says on top that it holds texts of the project's documents.

**May touch:** `src/lyra/page.py`, `src/lyra/report.py`, `src/lyra/measure.py`, `src/lyra/answers.py`, `src/lyra/judging.py` and `src/lyra/cli.py` (only as in the amendment), `tests/unit/test_page.py`, `tests/unit/test_judging.py`, `tests/unit/test_cli.py`

**Must not touch:** `src/lyra/server.py`

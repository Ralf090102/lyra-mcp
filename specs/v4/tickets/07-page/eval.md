# 07 Eval

- **Claude-runs:** the run of 06 that was worked out by hand: the page has exactly the questions that decided, on the right side, with the right words marked.
- **Claude-runs, hostile texts:** answers, documents, questions and judge's words with `<script>`, an event handler in an attribute, a closing `</details>`, a `javascript:` link, a right-to-left mark and a null byte: opened in a real browser, nothing runs, nothing is loaded, and the text is there as text.
- **Claude-runs, looked at** in a real browser, light and dark, 400 and 1,600 pixels wide: nothing overlaps or runs out of the page. A word that spans Markdown or a line break is marked whole.
- **Claude-runs, size:** 108 questions, 4 rows and 5 passages of 1,000 characters each: under 5 MB, and it opens within 2 s.
- **Claude-runs, edge cases:** nothing decided; a variant whose rows all failed; one answer per question and three.
- **User-checks (in 13):** the user finds the reason for a verdict on it without help.

Done when every Claude-runs item passes.

# Real run on Orion, 2026-12-28

On the owner's machine (Windows), read-only towards Orion. No query, quote, document text, answer or path is in here: the repo is public.

## Decided before the first run

Committed before Orion was asked any of these questions.

- **Questions:** 84 with an answer and 24 without, in `~/.lyra/questions/orion.toml` (SHA-256 `35d670591c7e1daa01f8424004c0709418caa80cb8c19cd33bb23bb805001df2`).
  - The passages come from Orion's index, 232 of them. Its sources were copied from many places, and the index shows which passages there are. So what ingestion lost can't be seen in this run.
  - The 24 passages of the spike were left out. The other 208 were shuffled once with seed 10, and the first 84 got one question each. None was skipped.
  - The questions were written from the passages, before anything was retrieved. Three have a quote from a second passage that answers them too. No passage is right for two questions, and none is one of the spike's.
  - Of the 24 without an answer, 16 are near misses on the documents' own subjects and 8 are about something else. For each near miss, the index was read and searched for an answer.
- **The one comparison:** the variant `wider` against the baseline. 20 candidates instead of 5, no diversity step (MMR), and a cutoff of −3 instead of 0. Everything else is as in the manifest.
- **What counts:** the verdict on `found`. `silent` is reported beside it.
- **One difference from the spike:** its rerank step returned up to 5 passages. The owner's manifest says 3, and it stays 3 in both rows, since the ticket names three changes and this isn't one.

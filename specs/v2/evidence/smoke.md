# Smoke run, 2026-12-26

On the owner's Windows machine (16 GB of memory), with `lyra 0.2.0` installed from the built wheel by `uv tool install` and registered with `claude mcp add --scope user lyra -- <full path of lyra> serve`. Every session below is a new `claude -p`, started in an empty folder. Paths and long metadata are left out.

## 1. Installed and registered
`claude mcp get lyra`: `Scope: User config`, `Command: <…>/lyra.exe`, `Args: serve`. The old project-scoped entry was shown to the user. It leaves with the merge into `main`, which removes `.mcp.json`.

## 2. Orion
| Call | Result |
|---|---|
| `list_projects` | `orion-api`, `orion`, `wiqas` with their stages, pipelines and locks |
| `describe_stage` orion retrieve | the function, `k=5, enable_reranking=false`, six parameters, `checked` |
| `run_pipeline` query | retrieve 0.799, 0.667, 0.525; rerank 8.85, 4.43, 1.48; cold, about 84 s |
| the same with `retrieve.k=2`, `rerank.top_k=1` | two documents, then one with 8.85; rerank took 0.03 s |
| `run_stage` rerank, another question, `documents_from` the first retrieve | 9.30, 6.52, 2.97: three documents, so `top_k=1` was for that one run |
| `stop_project` | `was_running: true` |

## 3. WiQAS
| Call | Result |
|---|---|
| `run_pipeline` query | ten documents, then five: 0.980, 0.980, 0.970, 0.889, 0.889; cold, 144 s |
| the same with `retrieve.k=3`, `rerank.top_k=2` | 0.980, 0.980; rerank took 0.56 s |
| `run_stage` rerank, another question, `documents_from` | 0.537, 0.537: WiQAS drops what scores under 0.5 |
| `stop_project` | `was_running: true` |

Free memory went from 9.7 GB to 0.9 GB.

## 4. Drift, in a copy of Orion's code
After `enable_reranking` was removed from the function:
- `lyra check --signatures`: ``orion.retrieve FAILED: `enable_reranking` is gone``, exit 1.
- `run_stage`: ``orion.retrieve no longer has `enable_reranking`, seen at its check of 2026-12-26. It accepts: query_text, k, search_type, enable_mmr, request_id, trace``.

## 5. The other account
A delegate on the second account, with a home folder of its own: `lyra check toy` 3 ok; in a new session `list_projects` gave `toy` and nothing else, and `run_stage` returned the documents `cat` and `dog`.

## 6. Strangers' code
[ollama_pdf_rag](https://github.com/tonykipkemboi/ollama_pdf_rag) (MIT, no API key), read before it was run, in a folder of its own, with one of its sample PDFs loaded. A fresh agent got the README and nothing else of Lyra.
- `lyra check` exited 0 on its first run: retrieve (5 or 6 documents, from the target's multi-question retriever) and generate. Run again by the coordinator: `2 ok`.
- Manifest and hooks: 37 lines. The checksums of the installed Lyra and `git status` of the target were the same before and after.
- Where it got stuck: `lyra init` found no stage and said no more than that (backlog); the README didn't say what a hook gets as `documents`, nor that `lyra check` hands results on (both added).

## 7. The server killed in mid-call
The server process was ended 12 s into a cold `retrieve` on Orion. None of its processes was left at the first look, half a second later.

## A question
"What is Drylab 3.0, and when will it launch?", with Lyra's tools and no others: September 2017, at a trade fair in Amsterdam, from `drylab.pdf`, page 3. The answer also said what the passages don't tell.

## The user's own question
In a session of their own, the user asked "Using lyra, what is drylab 3.0?". Seven calls: `list_projects`, three pipeline runs, `describe_stage`, and two `retrieve` runs with other arguments, one of them refused by Orion for a value it doesn't know. The answer had the launch, the delay and its source, and said what the passages leave out. It also pointed at a weakness of Orion's (a reranker that dropped every passage), which Claude suspected and could not prove. That is what v3 starts from.

## Found and fixed
- `list_projects` showed `running` for a project that is only a service, although the service was down, and a session called it. It now shows `none`, and such stages say `over HTTP`. Lyra still can't know whether a service is up, so a client may try it.

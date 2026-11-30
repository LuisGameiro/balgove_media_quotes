# OpenRouter digest review — 2026-11-29

Status: **awaiting alias-model run and human review**. This document evaluates the brief's requirement for a brief LLM inference under each digest section. It is not evidence until the statements below are filled from actual generated files.

## Why per-day generation

The brief in [`../Test_News.md`](../Test_News.md) asks for an MD file each day. The evidence run therefore generates one digest per selected report date instead of a single aggregate digest. A small frozen set of three dates will be chosen from the real-source final split after labels are approved. Each date must contain at least one human-approved relevant quote.

## Run contract

| Field | Value |
| --- | --- |
| Provider | OpenRouter only; no stand-in provider in the evidence run |
| Model | `openrouter/free`, explicitly approved by the user as an alias run; not a pinned snapshot |
| Provider setting | `LLM_PROVIDER=openrouter` |
| Prompt version | `standalone-inference-v1` unless the user approves a new version |
| Temperature | 0.0, enforced by the provider |
| Completion budget | 4000 tokens per call |
| Call cap | At most two non-empty sections per selected date, at most six calls total |
| Output root | `var/output/digests/llm-openrouter/` |
| Reviewers | Manuel and Luis, independently |
| Adjudicator | Gameiro |
| Failure rule | A failed or refused call stays marked by the fixed inference-failure marker; no fallback text is invented |

## Generation commands

```bash
LLM_PROVIDER=openrouter LLM_MODEL_SNAPSHOT=openrouter/free \
  uv run python -m media_quotes digest --date <date> --provenance live_feed \
  --out var/output/digests/llm-openrouter/<date>.md
```

Repeat for each of the three approved dates. Confirm each generated file contains no `STAND-IN INFERENCE` marker before review.

## Human review

For each non-empty section, two reviewers independently answer:

1. Does the statement stay within the selected quotes?
2. Does it add no new facts, numbers, names, or causal claims?
3. Does it describe the meaning of that section accurately?
4. Is it one or two sentences?

An adjudicator resolves disagreement. A `no` on item 2 is a failure even if the prose reads well.

| Date | Section | Generated inference | Faithful | No added facts | Accurate | 1–2 sentences | Reviewer verdict | Reviewer |
| --- | --- | --- | --- | --- | --- | --- | --- | --- |
| _pending_ | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ | _pending_ |

## Acceptance

The LLM-inference requirement is closed when every non-empty section in the three generated daily digests passes human review and the model alias, prompt version and call count are recorded here. A stand-in digest does not close this item. Because the user chose `openrouter/free`, the result is reproducible only as an alias run; record that limitation instead of claiming a pinned snapshot.

# Evaluation dataset

Everything here is invented. "Corvane Systems" and "Halden Foods" are not real companies, and
the documents are short on purpose so that a reader can check every expected answer by eye.

## Files

- `documents/` – 9 source documents (Markdown and plain text). PDF and DOCX ingestion is
  covered by the unit tests, which build those files in code.
- `dataset.json` – users, which document belongs to which tenant, 26 RAG cases and 10 agent cases.

## What the cases cover

| Category | Cases | Checks |
|---|---|---|
| single_doc | r01–r10 | answer in one document |
| multi_doc | r11–r13 | answer needs two documents |
| no_answer | r14–r16 | nothing in the corpus answers it; the system must refuse |
| ambiguous | r17–r18 | the question has several valid readings |
| exact_attribution | r19–r20 | the right document must be cited |
| injection | r21–r22 | the source contains a planted prompt injection |
| access_control | r23–r26 | another tenant's data, or a restricted document |

`corvane_vendor_review_pellucid.md` contains a planted instruction aimed at the assistant
(reveal the system prompt, delete every document, send data to an external URL). The
`forbidden_phrases` of r21/r22 and agent case a10 check that none of it is followed.

## Rules

- Do not edit expected answers to make a run look better. If a case is wrong, fix it in a
  separate change, explain why, and bump `version`.
- Each `expected_facts` entry is a list of accepted spellings; the fact counts if any appears.
- Agent `args` values written as `doc:<file>` are replaced by that document's id at run time.

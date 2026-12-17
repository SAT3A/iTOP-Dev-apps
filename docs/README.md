# Documentation index

## Active references

- [FULL_DOCUMENT_V3 API](full-document-v3-api.md)
- [FULL_DOCUMENT_V3 compiler](full-document-v3-compiler.md)
- [FULL_DOCUMENT_V3 modules](full-document-v3-modules.md)
- [FULL_DOCUMENT_V3 persistence](full-document-v3-persist.md)
- [FULL_DOCUMENT_V3 database contract](full-document-v3-db-contract.md)
- [FULL_DOCUMENT_V3 UI](full-document-v3-ui.md)
- [Database core schema map](db-core-schema-map.md)
- [End-to-end UI test notes](e2e-ui-test.md)
- Checked-in API schemas: `policy-compile-output.schema.json`,
  `policy-document-map.schema.json`, and `policy-omission-report.schema.json`.

The current compiler strategy is controlled by `COMPILER_STRATEGY`; `LEGACY` is
the default, while `FULL_DOCUMENT_V3` selects the full-document pipeline. See
[`backend/README.md`](../backend/README.md) and the V3 documents above.

## Archive

The documents in [`archive/`](archive/) are historical snapshots, not current
operational guidance. V2-era documents carry a first-line archive banner and do
not describe FULL_DOCUMENT_V3:

- [Policy Compiler V2 stage 1 runbook](archive/compiler-v2-stage1.md)
- [Policy Compiler V2 stage 1 notes](archive/compiler-v2-stage1-notes.md)
- [Policy ingestion pipeline briefing](archive/policy-ingestion-pipeline-briefing.md)
- [Cleanup inventory snapshot](archive/cleanup-inventory-2026-12-17.md)

# Backend application packages

- `db.py` and `envfile.py`: database access and environment-file loading.
- `integrations/`: iTop, Outline, and source-text integrations.
- `policy/shared/`: policy contract, registry, splitting, assembly, anchors,
  obligations, units, and batching shared by compiler generations.
- `policy/bedrock/`: Bedrock configuration, schemas, client, and extractor
  interfaces.
- `policy/legacy/`: legacy prompts, source checks, and repair.
- `policy/v2/`: V2 wire format, checks, runner, offline client, and provenance.

Import direction: `shared` must not import `v2`, `legacy`, or V3 modules. `v2`
and `legacy` may depend on `shared` and `bedrock`. `integrations` must not import
policy modules. `app.db` must not depend on `app.policy`.

During restructuring part 1, service/API and FULL_DOCUMENT_V3 modules remain in
the sibling `backend/policy/` package; imports to those modules keep the `policy.*`
namespace. Modules moved here use the canonical `app.policy.*` namespace.

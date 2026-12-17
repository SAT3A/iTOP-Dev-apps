"""Full-document compiler V3: additive schema, review events, computed activation readiness, stronger guards.

Design owner: database (see docs/full-document-v3-db-contract.md).

What this revision does (additive; nothing is dropped, no applied migration is edited):
- compile_runs.compiler_strategy (LEGACY or FULL_DOCUMENT_V3). Existing runs stay LEGACY (no guessing V1 vs V2).
- policy_rules.source_refs (jsonb array of verified source links) with a row-level validity check that also forces the
  PRIMARY link to equal the legacy primary columns (section_id, line_start, line_end, source_quote).
- policy_unresolved_items.issue_code and candidate_key (an issue can point at a raw scan candidate).
- policy_review_events: append-only history of admin decisions and document-level attestation.
- policy_version_status_history and policy_review_events are append-only (UPDATE, DELETE and TRUNCATE are rejected).
- Computed activation readiness: policy_state_fingerprint(), policy_activation_blockers(), policy_activation_readiness().
  policy_version_guard now evaluates the real data for IN_REVIEW to ACTIVE; cached flags only matter for LEGACY runs.
- Source snapshot is locked once a version leaves DRAFT; source_hash must equal SHA-256 of source_markdown on INSERT or
  when those columns are updated (existing rows are not re-checked: 40 legacy test rows carry random hashes).

Deliberately NOT done here (later migrations, after the dependency matrix is approved): replacing ref_* tables by CHECK
constraints, retiring policy_version_flags, policy_version_status_transitions, policy_not_requirements and the pilot tables.

Notes for reviewers
- This file avoids percent signs and colon-name patterns, because Alembic passes it through SQLAlchemy text().
  PL/pgSQL record variables are used instead of the ROWTYPE attribute for that reason.
- Raising an exception without a SQLSTATE keeps the previous behaviour (P0001) so the API error mapping is unchanged.
"""

from alembic import op


revision = "0006_full_document_v3"
down_revision = "0005_policy_compiler"
branch_labels = None
depends_on = None


EVENT_TYPES = (
    "RULE_APPROVED", "RULE_EDITED", "RULE_REJECTED", "RULE_ADDED",
    "ISSUE_RESOLVED", "DOCUMENT_REVIEW_ATTESTED", "ATTESTATION_REVOKED",
)
ISSUE_CODES = (
    "SOURCE_UNVERIFIED", "SOURCE_AMBIGUOUS", "DOCUMENT_SCAN_INCOMPLETE", "DOCUMENT_TOO_LARGE",
    "CRITERIA_INCOMPLETE", "CONDITION_UNMAPPED", "ASSET_UNREADABLE", "ASSET_PENDING",
    "DUPLICATE_CANDIDATE", "COMPLETENESS_FINDING", "OBLIGATION_UNSUPPORTED", "NOT_STANDALONE",
    "MODEL_QUESTION", "MANUAL",
)


def sql_list(values):
    return ", ".join("'" + value + "'" for value in values)


# ---------------------------------------------------------------------------------------------- functions

FN_FORBID_MODIFY = """
CREATE FUNCTION audit_forbid_modify() RETURNS trigger LANGUAGE plpgsql AS $fn$
BEGIN
    RAISE EXCEPTION USING MESSAGE =
        'Tabel ' || TG_TABLE_NAME || ' bersifat append-only: UPDATE, DELETE, dan TRUNCATE tidak diizinkan';
END
$fn$
"""

FN_SOURCE_REFS_VALID = """
CREATE FUNCTION policy_source_refs_valid(refs jsonb, p_section text, p_start integer, p_end integer, p_quote text)
RETURNS boolean LANGUAGE plpgsql IMMUTABLE AS $fn$
DECLARE
    item jsonb;
    primaries integer := 0;
BEGIN
    IF refs IS NULL OR jsonb_typeof(refs) <> 'array' THEN
        RETURN false;
    END IF;
    IF jsonb_array_length(refs) = 0 THEN
        RETURN true;
    END IF;
    FOR item IN SELECT value FROM jsonb_array_elements(refs) LOOP
        IF jsonb_typeof(item) <> 'object' THEN
            RETURN false;
        END IF;
        IF (item ->> 'role') IS NULL OR (item ->> 'role') NOT IN ('PRIMARY', 'SUPPORT', 'CONTEXT') THEN
            RETURN false;
        END IF;
        IF coalesce(btrim(item ->> 'section_id'), '') = ''
           OR coalesce(btrim(item ->> 'exact_quote'), '') = ''
           OR coalesce(btrim(item ->> 'quote_hash'), '') = ''
           OR coalesce(btrim(item ->> 'source_hash'), '') = '' THEN
            RETURN false;
        END IF;
        IF jsonb_typeof(item -> 'line_start') <> 'number' OR jsonb_typeof(item -> 'line_end') <> 'number' THEN
            RETURN false;
        END IF;
        IF CAST(item ->> 'line_start' AS integer) < 1
           OR CAST(item ->> 'line_end' AS integer) < CAST(item ->> 'line_start' AS integer) THEN
            RETURN false;
        END IF;
        IF (item ->> 'role') = 'PRIMARY' THEN
            primaries := primaries + 1;
            IF (item ->> 'section_id') <> p_section
               OR CAST(item ->> 'line_start' AS integer) <> p_start
               OR CAST(item ->> 'line_end' AS integer) <> p_end
               OR (item ->> 'exact_quote') <> p_quote THEN
                RETURN false;
            END IF;
        END IF;
    END LOOP;
    RETURN primaries = 1;
END
$fn$
"""

FN_SOURCE_HASH_CHECK = """
CREATE FUNCTION policy_version_source_hash_check() RETURNS trigger LANGUAGE plpgsql AS $fn$
BEGIN
    IF NEW.source_markdown IS NOT NULL AND NEW.source_hash IS NOT NULL
       AND NEW.source_hash <> encode(sha256(convert_to(NEW.source_markdown, 'UTF8')), 'hex') THEN
        RAISE EXCEPTION USING MESSAGE = 'source_hash tidak sama dengan SHA-256 dari source_markdown';
    END IF;
    RETURN NEW;
END
$fn$
"""

# Authoritative fingerprint of the reviewable state of one version. Both the application (when it records an
# attestation) and the activation guard call this function; nobody recomputes it elsewhere.
FN_FINGERPRINT = """
CREATE FUNCTION policy_state_fingerprint(p_version_id bigint) RETURNS text LANGUAGE plpgsql STABLE AS $fn$
DECLARE
    head text;
    rules_part text;
    issues_part text;
BEGIN
    SELECT coalesce(v.source_hash, '') || '#' || coalesce(CAST(v.current_compile_run_id AS text), '')
      INTO head FROM policy_versions v WHERE v.id = p_version_id;
    SELECT coalesce(string_agg(
               r.rule_id || '|' || r.review_status || '|' || r.requirement || '|' || r.obligation || '|' || r.subject
               || '|' || r.evaluation_type || '|' || coalesce(r.validator_name, '')
               || '|' || CAST(r.validator_params AS text) || '|' || CAST(r.needs_validator AS text)
               || '|' || CAST(r.applicability AS text) || '|' || CAST(r.evidence_sources AS text)
               || '|' || CAST(r.criteria AS text) || '|' || coalesce(r.severity, '')
               || '|' || coalesce(CAST(r.mandatory AS text), '') || '|' || CAST(r.weight AS text)
               || '|' || r.quote_hash || '|' || CAST(r.source_refs AS text),
               chr(10) ORDER BY r.rule_id), '')
      INTO rules_part FROM policy_rules r WHERE r.policy_version_id = p_version_id;
    SELECT coalesce(string_agg(
               CAST(i.id AS text) || '|' || i.kind || '|' || coalesce(i.issue_code, '') || '|'
               || CAST(i.resolved_at IS NOT NULL AS text) || '|' || coalesce(i.resolution_note, ''),
               chr(10) ORDER BY i.id), '')
      INTO issues_part FROM policy_unresolved_items i WHERE i.policy_version_id = p_version_id;
    RETURN encode(sha256(convert_to(
        coalesce(head, '') || chr(10) || rules_part || chr(10) || issues_part, 'UTF8')), 'hex');
END
$fn$
"""

FN_BLOCKERS = """
CREATE FUNCTION policy_activation_blockers(p_version_id bigint) RETURNS jsonb LANGUAGE plpgsql STABLE AS $fn$
DECLARE
    v record;
    r_run record;
    blockers jsonb := '[]'::jsonb;
    strategy text := 'LEGACY';
    have_run boolean := false;
    att_type text;
    att_run bigint;
    att_fp text;
    n bigint;
BEGIN
    SELECT * INTO v FROM policy_versions WHERE id = p_version_id;
    IF NOT FOUND THEN
        RETURN jsonb_build_array(jsonb_build_object('code', 'VERSION_NOT_FOUND'));
    END IF;

    IF v.lifecycle_status <> 'IN_REVIEW' THEN
        blockers := blockers || jsonb_build_array(
            jsonb_build_object('code', 'NOT_IN_REVIEW', 'detail', v.lifecycle_status));
    END IF;

    IF v.current_compile_run_id IS NULL THEN
        blockers := blockers || jsonb_build_array(jsonb_build_object('code', 'RUN_MISSING'));
    ELSE
        SELECT * INTO r_run FROM compile_runs
         WHERE id = v.current_compile_run_id AND policy_version_id = v.id;
        IF NOT FOUND THEN
            blockers := blockers || jsonb_build_array(jsonb_build_object('code', 'RUN_NOT_OF_VERSION'));
        ELSE
            have_run := true;
            strategy := r_run.compiler_strategy;
            IF r_run.status <> 'SUCCEEDED' THEN
                blockers := blockers || jsonb_build_array(
                    jsonb_build_object('code', 'RUN_NOT_SUCCEEDED', 'detail', r_run.status));
            END IF;
        END IF;
    END IF;

    IF have_run AND strategy = 'FULL_DOCUMENT_V3' THEN
        IF v.source_markdown IS NULL OR v.source_hash IS NULL
           OR v.source_hash <> encode(sha256(convert_to(v.source_markdown, 'UTF8')), 'hex') THEN
            blockers := blockers || jsonb_build_array(jsonb_build_object('code', 'SOURCE_HASH_INVALID'));
        END IF;
        IF r_run.input_hash IS DISTINCT FROM v.source_hash THEN
            blockers := blockers || jsonb_build_array(jsonb_build_object('code', 'SOURCE_CHANGED_SINCE_SCAN'));
        END IF;
        IF coalesce(r_run.validation_report #>> '{scan,complete}', 'false') <> 'true' THEN
            blockers := blockers || jsonb_build_array(jsonb_build_object('code', 'SCAN_INCOMPLETE'));
        END IF;
        IF coalesce(r_run.validation_report #>> '{scan,truncated}', 'false') = 'true' THEN
            blockers := blockers || jsonb_build_array(jsonb_build_object('code', 'SCAN_TRUNCATED'));
        END IF;
    END IF;

    SELECT count(*) INTO n FROM policy_rules
     WHERE policy_version_id = v.id AND review_status IN ('APPROVED', 'EDITED');
    IF n = 0 THEN
        blockers := blockers || jsonb_build_array(jsonb_build_object('code', 'NO_ACCEPTED_RULE'));
    END IF;

    SELECT count(*) INTO n FROM policy_rules
     WHERE policy_version_id = v.id AND review_status = 'PROPOSED';
    IF n > 0 THEN
        blockers := blockers || jsonb_build_array(
            jsonb_build_object('code', 'RULES_PENDING_REVIEW', 'detail', n));
    END IF;

    SELECT count(*) INTO n FROM policy_rules
     WHERE policy_version_id = v.id AND review_status IN ('APPROVED', 'EDITED')
       AND (severity IS NULL OR mandatory IS NULL);
    IF n > 0 THEN
        blockers := blockers || jsonb_build_array(
            jsonb_build_object('code', 'SEVERITY_MISSING', 'detail', n));
    END IF;

    SELECT count(*) INTO n FROM policy_rules
     WHERE policy_version_id = v.id AND review_status IN ('APPROVED', 'EDITED') AND needs_validator;
    IF n > 0 THEN
        blockers := blockers || jsonb_build_array(
            jsonb_build_object('code', 'NEEDS_VALIDATOR', 'detail', n));
    END IF;

    SELECT count(*) INTO n FROM policy_rules
     WHERE policy_version_id = v.id AND review_status IN ('APPROVED', 'EDITED')
       AND (CASE WHEN jsonb_typeof(criteria -> 'pass_when') = 'array'
                 THEN jsonb_array_length(criteria -> 'pass_when') ELSE 0 END = 0
            OR CASE WHEN jsonb_typeof(criteria -> 'fail_when') = 'array'
                    THEN jsonb_array_length(criteria -> 'fail_when') ELSE 0 END = 0
            OR CASE WHEN jsonb_typeof(evidence_sources) = 'array'
                    THEN jsonb_array_length(evidence_sources) ELSE 0 END = 0);
    IF n > 0 THEN
        blockers := blockers || jsonb_build_array(
            jsonb_build_object('code', 'CRITERIA_INCOMPLETE', 'detail', n));
    END IF;

    IF have_run AND strategy = 'FULL_DOCUMENT_V3' THEN
        SELECT count(*) INTO n FROM policy_rules
         WHERE policy_version_id = v.id AND review_status IN ('APPROVED', 'EDITED')
           AND jsonb_array_length(source_refs) = 0;
        IF n > 0 THEN
            blockers := blockers || jsonb_build_array(
                jsonb_build_object('code', 'SOURCE_REFS_MISSING', 'detail', n));
        END IF;
    END IF;

    SELECT count(*) INTO n FROM policy_unresolved_items
     WHERE policy_version_id = v.id AND resolved_at IS NULL;
    IF n > 0 THEN
        blockers := blockers || jsonb_build_array(
            jsonb_build_object('code', 'OPEN_ISSUES', 'detail', n));
    END IF;

    IF have_run AND strategy = 'FULL_DOCUMENT_V3' THEN
        att_type := NULL;
        att_run := NULL;
        att_fp := NULL;
        SELECT e.event_type, e.compile_run_id, e.state_fingerprint INTO att_type, att_run, att_fp
          FROM policy_review_events e
         WHERE e.policy_version_id = v.id
           AND e.event_type IN ('DOCUMENT_REVIEW_ATTESTED', 'ATTESTATION_REVOKED')
         ORDER BY e.id DESC LIMIT 1;
        IF att_type IS DISTINCT FROM 'DOCUMENT_REVIEW_ATTESTED' THEN
            blockers := blockers || jsonb_build_array(jsonb_build_object('code', 'ATTESTATION_MISSING'));
        ELSIF att_run IS DISTINCT FROM v.current_compile_run_id THEN
            blockers := blockers || jsonb_build_array(jsonb_build_object('code', 'ATTESTATION_STALE_RUN'));
        ELSIF att_fp IS DISTINCT FROM policy_state_fingerprint(v.id) THEN
            blockers := blockers || jsonb_build_array(jsonb_build_object('code', 'ATTESTATION_STALE_STATE'));
        END IF;
    ELSIF NOT have_run OR strategy = 'LEGACY' THEN
        IF EXISTS (
            SELECT 1 FROM policy_version_flags f JOIN ref_flag_type t ON t.code = f.flag_type
             WHERE f.policy_version_id = v.id AND f.cleared_at IS NULL AND t.blocks_activation
        ) THEN
            blockers := blockers || jsonb_build_array(jsonb_build_object('code', 'LEGACY_BLOCKING_FLAGS'));
        END IF;
    END IF;

    RETURN blockers;
END
$fn$
"""

FN_READINESS = """
CREATE FUNCTION policy_activation_readiness(p_version_id bigint) RETURNS jsonb LANGUAGE plpgsql STABLE AS $fn$
DECLARE
    b jsonb;
BEGIN
    b := policy_activation_blockers(p_version_id);
    RETURN jsonb_build_object(
        'can_activate', jsonb_array_length(b) = 0,
        'blockers', b,
        'checked_at', now(),
        'fingerprint', policy_state_fingerprint(p_version_id));
END
$fn$
"""

FN_ATTEST_CHECK = """
CREATE FUNCTION policy_review_events_attest_check() RETURNS trigger LANGUAGE plpgsql AS $fn$
DECLARE
    v record;
    n bigint;
BEGIN
    IF NEW.event_type <> 'DOCUMENT_REVIEW_ATTESTED' THEN
        RETURN NEW;
    END IF;
    SELECT lifecycle_status, current_compile_run_id INTO v
      FROM policy_versions WHERE id = NEW.policy_version_id FOR SHARE;
    IF v.lifecycle_status IS DISTINCT FROM 'IN_REVIEW' THEN
        RAISE EXCEPTION USING MESSAGE = 'Attestation hanya boleh untuk versi IN_REVIEW';
    END IF;
    IF NEW.compile_run_id IS DISTINCT FROM v.current_compile_run_id THEN
        RAISE EXCEPTION USING MESSAGE = 'Attestation harus untuk compile run saat ini';
    END IF;
    SELECT count(*) INTO n
      FROM jsonb_array_elements(policy_activation_blockers(NEW.policy_version_id)) AS e(item)
     WHERE NOT starts_with(e.item ->> 'code', 'ATTESTATION');
    IF n > 0 THEN
        RAISE EXCEPTION USING MESSAGE = 'Attestation ditolak: masih ada blocker selain attestation';
    END IF;
    IF NEW.state_fingerprint IS DISTINCT FROM policy_state_fingerprint(NEW.policy_version_id) THEN
        RAISE EXCEPTION USING MESSAGE = 'Fingerprint attestation tidak cocok dengan keadaan saat ini';
    END IF;
    RETURN NEW;
END
$fn$
"""

FN_GUARD_NEW = """
CREATE OR REPLACE FUNCTION policy_version_guard() RETURNS trigger LANGUAGE plpgsql AS $fn$
DECLARE
    blockers jsonb;
BEGIN
    IF OLD.lifecycle_status <> 'DRAFT' AND (
        NEW.policy_id IS DISTINCT FROM OLD.policy_id
        OR NEW.version_no IS DISTINCT FROM OLD.version_no
        OR NEW.source_type IS DISTINCT FROM OLD.source_type
        OR NEW.source_markdown IS DISTINCT FROM OLD.source_markdown
        OR NEW.source_hash IS DISTINCT FROM OLD.source_hash
    ) THEN
        RAISE EXCEPTION USING MESSAGE = 'Sumber dan identitas versi tidak boleh diubah setelah keluar dari DRAFT';
    END IF;
    IF OLD.lifecycle_status IN ('ACTIVE', 'DEACTIVATED', 'DISCARDED')
       AND NEW.source_meta IS DISTINCT FROM OLD.source_meta THEN
        RAISE EXCEPTION USING MESSAGE = 'Sumber versi yang sudah ACTIVE, DEACTIVATED, atau DISCARDED tidak boleh diubah';
    END IF;
    IF NEW.lifecycle_status IS DISTINCT FROM OLD.lifecycle_status THEN
        IF NOT EXISTS (
            SELECT 1 FROM policy_version_status_transitions t
            WHERE t.from_status = OLD.lifecycle_status AND t.to_status = NEW.lifecycle_status
        ) AND NOT (OLD.lifecycle_status = 'DRAFT' AND NEW.lifecycle_status = 'ACTIVE' AND NEW.source_type IS NULL) THEN
            RAISE EXCEPTION USING MESSAGE =
                'Transisi status versi tidak diizinkan: ' || OLD.lifecycle_status || ' ke ' || NEW.lifecycle_status;
        END IF;
        IF OLD.lifecycle_status = 'IN_REVIEW' AND NEW.lifecycle_status = 'ACTIVE' THEN
            IF NEW.current_compile_run_id IS DISTINCT FROM OLD.current_compile_run_id THEN
                RAISE EXCEPTION USING MESSAGE = 'Run kompilasi tidak boleh diganti pada saat aktivasi';
            END IF;
            IF NEW.current_compile_run_id IS NULL THEN
                RAISE EXCEPTION USING MESSAGE = 'Versi tanpa hasil kompilasi tidak bisa diaktifkan';
            END IF;
            blockers := policy_activation_blockers(NEW.id);
            IF jsonb_array_length(blockers) > 0 THEN
                RAISE EXCEPTION USING MESSAGE = 'Versi tidak bisa diaktifkan: ' || CAST(blockers AS text);
            END IF;
        END IF;
        IF NEW.lifecycle_status = 'ACTIVE' THEN
            NEW.effective_from := COALESCE(NEW.effective_from, now());
        END IF;
    END IF;
    RETURN NEW;
END
$fn$
"""

# The function installed by revision 0005, byte for byte (same indentation), restored by downgrade.
FN_GUARD_OLD = """
        CREATE OR REPLACE FUNCTION policy_version_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF OLD.lifecycle_status IN ('ACTIVE', 'DEACTIVATED', 'DISCARDED') AND (
                NEW.policy_id IS DISTINCT FROM OLD.policy_id
                OR NEW.version_no IS DISTINCT FROM OLD.version_no
                OR NEW.source_type IS DISTINCT FROM OLD.source_type
                OR NEW.source_markdown IS DISTINCT FROM OLD.source_markdown
                OR NEW.source_hash IS DISTINCT FROM OLD.source_hash
                OR NEW.source_meta IS DISTINCT FROM OLD.source_meta
            ) THEN
                RAISE EXCEPTION USING MESSAGE = 'Sumber versi yang sudah ACTIVE, DEACTIVATED, atau DISCARDED tidak boleh diubah';
            END IF;
            IF NEW.lifecycle_status IS DISTINCT FROM OLD.lifecycle_status THEN
                IF NOT EXISTS (
                    SELECT 1 FROM policy_version_status_transitions t
                    WHERE t.from_status = OLD.lifecycle_status AND t.to_status = NEW.lifecycle_status
                ) AND NOT (OLD.lifecycle_status = 'DRAFT' AND NEW.lifecycle_status = 'ACTIVE' AND NEW.source_type IS NULL) THEN
                    RAISE EXCEPTION USING MESSAGE =
                        'Transisi status versi tidak diizinkan: ' || OLD.lifecycle_status || ' ke ' || NEW.lifecycle_status;
                END IF;
                IF OLD.lifecycle_status = 'IN_REVIEW' AND NEW.lifecycle_status = 'ACTIVE' THEN
                    IF NEW.current_compile_run_id IS NULL THEN
                        RAISE EXCEPTION USING MESSAGE = 'Versi tanpa hasil kompilasi tidak bisa diaktifkan';
                    END IF;
                    IF EXISTS (
                        SELECT 1 FROM policy_version_flags f JOIN ref_flag_type t ON t.code = f.flag_type
                        WHERE f.policy_version_id = NEW.id AND f.cleared_at IS NULL AND t.blocks_activation
                    ) THEN
                        RAISE EXCEPTION USING MESSAGE = 'Versi tidak bisa diaktifkan selama masih ada flag penghalang';
                    END IF;
                END IF;
                IF NEW.lifecycle_status = 'ACTIVE' THEN
                    NEW.effective_from := COALESCE(NEW.effective_from, now());
                END IF;
            END IF;
            RETURN NEW;
        END
        $$
"""


def upgrade():
    # 1. compile_runs: strategy
    op.execute("ALTER TABLE compile_runs ADD COLUMN compiler_strategy text NOT NULL DEFAULT 'LEGACY'")
    op.execute("ALTER TABLE compile_runs ADD CONSTRAINT compile_runs_compiler_strategy_chk "
               "CHECK (compiler_strategy IN ('LEGACY', 'FULL_DOCUMENT_V3'))")

    # 2. policy_rules: verified source links
    op.execute("ALTER TABLE policy_rules ADD COLUMN source_refs jsonb NOT NULL DEFAULT '[]'::jsonb")
    op.execute(FN_SOURCE_REFS_VALID)
    op.execute("ALTER TABLE policy_rules ADD CONSTRAINT policy_rules_source_refs_chk "
               "CHECK (policy_source_refs_valid(source_refs, section_id, line_start, line_end, source_quote))")
    op.execute("ALTER TABLE policy_rules ADD CONSTRAINT policy_rules_id_version_key UNIQUE (id, policy_version_id)")

    # 3. policy_unresolved_items: detail code and candidate pointer
    op.execute("ALTER TABLE policy_unresolved_items ADD COLUMN issue_code text")
    op.execute("ALTER TABLE policy_unresolved_items ADD COLUMN candidate_key text")
    op.execute("ALTER TABLE policy_unresolved_items ADD CONSTRAINT policy_unresolved_items_issue_code_chk "
               "CHECK (issue_code IS NULL OR issue_code IN (" + sql_list(ISSUE_CODES) + "))")
    op.execute("ALTER TABLE policy_unresolved_items ADD CONSTRAINT policy_unresolved_items_candidate_key_chk "
               "CHECK (candidate_key IS NULL OR length(btrim(candidate_key)) BETWEEN 1 AND 100)")
    op.execute("ALTER TABLE policy_unresolved_items ADD CONSTRAINT policy_unresolved_items_id_version_key "
               "UNIQUE (id, policy_version_id)")
    op.execute("CREATE INDEX policy_unresolved_items_open_idx ON policy_unresolved_items (policy_version_id) "
               "WHERE resolved_at IS NULL")

    # 4. append-only helper and the review events table
    op.execute(FN_FORBID_MODIFY)
    op.execute("""
        CREATE TABLE policy_review_events (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            policy_version_id bigint NOT NULL REFERENCES policy_versions (id),
            compile_run_id bigint,
            policy_rule_id bigint,
            unresolved_item_id bigint,
            event_type text NOT NULL,
            actor text NOT NULL,
            before_state jsonb NOT NULL DEFAULT '{}'::jsonb,
            after_state jsonb NOT NULL DEFAULT '{}'::jsonb,
            state_fingerprint text,
            created_at timestamptz NOT NULL DEFAULT now(),
            CONSTRAINT policy_review_events_type_chk CHECK (event_type IN (""" + sql_list(EVENT_TYPES) + """)),
            CONSTRAINT policy_review_events_actor_chk CHECK (length(btrim(actor)) > 0),
            CONSTRAINT policy_review_events_run_fk FOREIGN KEY (compile_run_id, policy_version_id)
                REFERENCES compile_runs (id, policy_version_id),
            CONSTRAINT policy_review_events_rule_fk FOREIGN KEY (policy_rule_id, policy_version_id)
                REFERENCES policy_rules (id, policy_version_id),
            CONSTRAINT policy_review_events_issue_fk FOREIGN KEY (unresolved_item_id, policy_version_id)
                REFERENCES policy_unresolved_items (id, policy_version_id),
            CONSTRAINT policy_review_events_target_chk CHECK (
                (event_type IN ('RULE_APPROVED', 'RULE_EDITED', 'RULE_REJECTED', 'RULE_ADDED')
                    AND policy_rule_id IS NOT NULL)
                OR (event_type = 'ISSUE_RESOLVED' AND unresolved_item_id IS NOT NULL)
                OR (event_type IN ('DOCUMENT_REVIEW_ATTESTED', 'ATTESTATION_REVOKED')
                    AND policy_rule_id IS NULL AND unresolved_item_id IS NULL)),
            CONSTRAINT policy_review_events_attest_chk CHECK (
                event_type <> 'DOCUMENT_REVIEW_ATTESTED'
                OR (compile_run_id IS NOT NULL AND state_fingerprint IS NOT NULL)),
            CONSTRAINT policy_review_events_fingerprint_chk CHECK (
                state_fingerprint IS NULL OR state_fingerprint ~ '^[0-9a-f]{64}$')
        )
    """)
    op.execute("CREATE INDEX policy_review_events_version_idx ON policy_review_events "
               "(policy_version_id, created_at, id)")
    op.execute("CREATE INDEX policy_review_events_rule_idx ON policy_review_events (policy_rule_id, created_at) "
               "WHERE policy_rule_id IS NOT NULL")
    op.execute("CREATE INDEX policy_review_events_issue_idx ON policy_review_events (unresolved_item_id) "
               "WHERE unresolved_item_id IS NOT NULL")
    op.execute("CREATE INDEX policy_review_events_attest_idx ON policy_review_events (policy_version_id, id) "
               "WHERE event_type IN ('DOCUMENT_REVIEW_ATTESTED', 'ATTESTATION_REVOKED')")

    # 5. readiness functions (order matters: fingerprint and blockers before the triggers that call them)
    op.execute(FN_FINGERPRINT)
    op.execute(FN_BLOCKERS)
    op.execute(FN_READINESS)
    op.execute(FN_ATTEST_CHECK)
    op.execute("CREATE TRIGGER policy_review_events_attest BEFORE INSERT ON policy_review_events "
               "FOR EACH ROW EXECUTE FUNCTION policy_review_events_attest_check()")

    # 6. append-only enforcement
    for table in ("policy_review_events", "policy_version_status_history"):
        op.execute("CREATE TRIGGER " + table + "_append_only BEFORE UPDATE OR DELETE ON " + table +
                   " FOR EACH ROW EXECUTE FUNCTION audit_forbid_modify()")
        op.execute("CREATE TRIGGER " + table + "_no_truncate BEFORE TRUNCATE ON " + table +
                   " FOR EACH STATEMENT EXECUTE FUNCTION audit_forbid_modify()")

    # 7. source snapshot: hash must match content for new or changed sources; lock after DRAFT
    op.execute(FN_SOURCE_HASH_CHECK)
    op.execute("CREATE TRIGGER policy_versions_source_hash BEFORE INSERT OR UPDATE OF source_markdown, source_hash "
               "ON policy_versions FOR EACH ROW EXECUTE FUNCTION policy_version_source_hash_check()")
    op.execute(FN_GUARD_NEW)

    # 8. documentation inside the database
    op.execute("COMMENT ON TABLE policy_review_events IS "
               "'Append-only riwayat keputusan admin atas rule dan issue, serta attestation peninjauan dokumen utuh'")
    op.execute("COMMENT ON COLUMN policy_rules.source_refs IS "
               "'Daftar sumber terverifikasi (PRIMARY, SUPPORT, CONTEXT). PRIMARY harus sama dengan kolom primary lama'")
    op.execute("COMMENT ON COLUMN compile_runs.compiler_strategy IS "
               "'LEGACY untuk run V1 dan V2, FULL_DOCUMENT_V3 untuk scan dokumen utuh'")
    op.execute("COMMENT ON COLUMN policy_unresolved_items.candidate_key IS "
               "'Kunci kandidat mentah di compile_runs.extract_output yang menjadi sebab issue'")
    op.execute("COMMENT ON FUNCTION policy_activation_blockers(bigint) IS "
               "'Daftar blocker aktivasi yang dihitung dari data nyata (bukan dari cache flag)'")
    op.execute("COMMENT ON FUNCTION policy_state_fingerprint(bigint) IS "
               "'SHA-256 keadaan yang ditinjau: sumber, run, semua rule, dan semua issue. Dasar attestation'")


def downgrade():
    bind = op.get_bind()
    refuse = []
    if bind.exec_driver_sql("SELECT count(*) FROM policy_review_events").scalar():
        refuse.append("policy_review_events berisi baris")
    if bind.exec_driver_sql("SELECT count(*) FROM compile_runs WHERE compiler_strategy <> 'LEGACY'").scalar():
        refuse.append("ada compile run FULL_DOCUMENT_V3")
    if bind.exec_driver_sql("SELECT count(*) FROM policy_rules WHERE jsonb_array_length(source_refs) > 0").scalar():
        refuse.append("ada policy_rules.source_refs yang terisi")
    if bind.exec_driver_sql("SELECT count(*) FROM policy_unresolved_items "
                            "WHERE issue_code IS NOT NULL OR candidate_key IS NOT NULL").scalar():
        refuse.append("ada policy_unresolved_items.issue_code atau candidate_key yang terisi")
    if refuse:
        raise RuntimeError("Downgrade 0006 ditolak karena akan menghilangkan data V3: " + "; ".join(refuse) +
                           ". Backup dan ekspor dulu, lalu putuskan secara eksplisit.")

    for table in ("policy_review_events", "policy_version_status_history"):
        op.execute("DROP TRIGGER IF EXISTS " + table + "_no_truncate ON " + table)
        op.execute("DROP TRIGGER IF EXISTS " + table + "_append_only ON " + table)
    op.execute("DROP TRIGGER IF EXISTS policy_versions_source_hash ON policy_versions")
    op.execute(FN_GUARD_OLD)
    op.execute("DROP TRIGGER IF EXISTS policy_review_events_attest ON policy_review_events")
    op.execute("DROP TABLE policy_review_events")
    op.execute("DROP FUNCTION policy_review_events_attest_check()")
    op.execute("DROP FUNCTION policy_activation_readiness(bigint)")
    op.execute("DROP FUNCTION policy_activation_blockers(bigint)")
    op.execute("DROP FUNCTION policy_state_fingerprint(bigint)")
    op.execute("DROP FUNCTION policy_version_source_hash_check()")
    op.execute("DROP FUNCTION audit_forbid_modify()")

    op.execute("DROP INDEX IF EXISTS policy_unresolved_items_open_idx")
    op.execute("ALTER TABLE policy_unresolved_items DROP CONSTRAINT policy_unresolved_items_id_version_key")
    op.execute("ALTER TABLE policy_unresolved_items DROP CONSTRAINT policy_unresolved_items_candidate_key_chk")
    op.execute("ALTER TABLE policy_unresolved_items DROP CONSTRAINT policy_unresolved_items_issue_code_chk")
    op.execute("ALTER TABLE policy_unresolved_items DROP COLUMN candidate_key")
    op.execute("ALTER TABLE policy_unresolved_items DROP COLUMN issue_code")

    op.execute("ALTER TABLE policy_rules DROP CONSTRAINT policy_rules_id_version_key")
    op.execute("ALTER TABLE policy_rules DROP CONSTRAINT policy_rules_source_refs_chk")
    op.execute("DROP FUNCTION policy_source_refs_valid(jsonb, text, integer, integer, text)")
    op.execute("ALTER TABLE policy_rules DROP COLUMN source_refs")

    op.execute("ALTER TABLE compile_runs DROP CONSTRAINT compile_runs_compiler_strategy_chk")
    op.execute("ALTER TABLE compile_runs DROP COLUMN compiler_strategy")

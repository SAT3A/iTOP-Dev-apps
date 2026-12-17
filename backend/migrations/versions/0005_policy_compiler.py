"""Policy compiler schema: reference tables, lifecycle guard, sections, compile runs, rules and review trail.

Decided 2026-12-16: every status, flag and type is a stand-alone reference table; the lifecycle of a policy
version is enforced by the database (transition table + triggers), not only by the API.

Notes for reviewers
- Lifecycle codes are UPPERCASE and equal the enums in backend/policy/contract.py. A test compares them.
- policy_versions.published_at / retired_at keep their names for now (the pilot code still uses them) and act as
  activated_at / deactivated_at. Renaming them is a separate, later step.
- Legacy exemption: a version whose source_type IS NULL (pilot import from a file) may still go DRAFT -> ACTIVE
  directly. Versions pulled from Outline must pass COMPILING -> IN_REVIEW first.
- The actor of a change is read from the session settings audit.actor / audit.reason when the application sets
  them (SET LOCAL audit.actor = 'name'). Real identity (auth) is still open.
- This file avoids percent signs and colon-name patterns, because Alembic passes it through SQLAlchemy text().
"""

from alembic import op


revision = "0005_policy_compiler"
down_revision = "0004_policy_source"
branch_labels = None
depends_on = None


# (code, label, description); list order = sort_order
REFERENCE_VALUES = {
    "ref_policy_version_status": [
        ("DRAFT", "Draft", "Markdown sudah ditarik dari Outline dan menunggu kompilasi"),
        ("COMPILING", "Compiling", "Sedang diubah menjadi JSON terstruktur"),
        ("IN_REVIEW", "In review", "Rule sedang diedit dan direview admin"),
        ("ACTIVE", "Active", "Dipakai untuk audit sejak effective_from"),
        ("DEACTIVATED", "Deactivated", "Pernah aktif dan tidak dipakai lagi. Final"),
        ("DISCARDED", "Discarded", "Dibuang sebelum pernah aktif. Final"),
    ],
    "ref_compile_run_status": [
        ("QUEUED", "Queued", "Menunggu giliran"),
        ("RUNNING", "Running", "Sedang berjalan"),
        ("SUCCEEDED", "Succeeded", "Selesai dan lolos validasi"),
        ("FAILED", "Failed", "Gagal, alasan dicatat"),
        ("CANCELLED", "Cancelled", "Dibatalkan admin"),
    ],
    "ref_compile_stage": [
        ("SPLIT", "Split", "Kode memecah dokumen menjadi section"),
        ("MAP", "Map", "LLM membaca dokumen utuh dan membuat peta dokumen"),
        ("EXTRACT", "Extract", "LLM mengusulkan rule per section"),
        ("VALIDATE", "Validate", "Python memeriksa schema, kutipan, dan coverage"),
        ("OMISSION_CHECK", "Omission check", "LLM kedua mencari requirement yang terlewat"),
    ],
    "ref_rule_review_status": [
        ("PROPOSED", "Proposed", "Usulan LLM, belum disentuh admin"),
        ("APPROVED", "Approved", "Diterima admin apa adanya"),
        ("EDITED", "Edited", "Diterima admin setelah diubah"),
        ("REJECTED", "Rejected", "Ditolak admin dan tidak dipakai"),
    ],
    "ref_flag_type": [
        ("UNRESOLVED_ITEMS", "Unresolved items", "Ada ambiguitas, konflik, atau aset yang belum diputuskan"),
        ("COVERAGE_INCOMPLETE", "Coverage incomplete", "Ada teks yang belum ditunjuk rule atau dinyatakan bukan requirement"),
        ("NEEDS_VALIDATOR", "Needs validator", "Ada rule yang butuh validator Python yang belum ada"),
        ("RULES_PENDING_REVIEW", "Rules pending review", "Masih ada rule berstatus PROPOSED"),
        ("SEVERITY_MISSING", "Severity missing", "Ada rule tanpa severity atau mandatory final"),
        ("SOURCE_CHANGED", "Source changed", "Dokumen di Outline berubah sejak ditarik. Hanya informasi"),
    ],
    "ref_evaluation_type": [
        ("DETERMINISTIC", "Deterministic", "Dinilai Python dengan validator"),
        ("SEMANTIC", "Semantic", "Dinilai LLM"),
        ("HYBRID", "Hybrid", "Python lebih dulu, LLM untuk sisanya"),
    ],
    "ref_obligation": [
        ("MUST", "Must", "Wajib"),
        ("MUST_NOT", "Must not", "Dilarang"),
        ("SHOULD", "Should", "Sebaiknya"),
        ("MAY", "May", "Boleh, opsional"),
    ],
    "ref_severity": [
        ("LOW", "Low", "Dampak pelanggaran rendah"),
        ("MEDIUM", "Medium", "Dampak pelanggaran sedang"),
        ("HIGH", "High", "Dampak pelanggaran tinggi"),
        ("CRITICAL", "Critical", "Dampak pelanggaran kritis"),
    ],
    "ref_rule_subject": [
        ("TICKET_STATE", "Ticket state", "Ticket secara keseluruhan saat diaudit"),
        ("JOURNAL_ENTRY", "Journal entry", "Setiap entri update pada ticket"),
        ("STATUS_TRANSITION", "Status transition", "Kondisi yang harus terpenuhi saat status berpindah"),
    ],
    "ref_condition_kind": [
        ("FIELD", "Field", "Syarat berlaku yang bisa dicek pada field ticket"),
        ("SEMANTIC", "Semantic", "Syarat berlaku berupa situasi yang dinilai saat audit"),
    ],
    "ref_example_label": [
        ("GOOD", "Good", "Contoh yang benar menurut policy"),
        ("BAD", "Bad", "Contoh yang salah menurut policy"),
    ],
    "ref_section_disposition": [
        ("HAS_RULES", "Has rules", "Section menghasilkan rule"),
        ("NOT_REQUIREMENT", "Not requirement", "Section tidak memuat requirement"),
    ],
    "ref_not_requirement_reason": [
        ("INTRODUCTION", "Introduction", "Pengantar atau tujuan"),
        ("EXAMPLE", "Example", "Contoh"),
        ("DEFINITION", "Definition", "Definisi"),
        ("NOT_AUDITABLE", "Not auditable", "Requirement sah tetapi tidak bisa diaudit dari ticket"),
        ("DUPLICATE", "Duplicate", "Mengulang rule lain"),
        ("OTHER", "Other", "Lainnya"),
    ],
    "ref_section_class": [
        ("REQUIREMENT", "Requirement", "Memuat requirement"),
        ("MIXED", "Mixed", "Requirement bercampur dengan bagian lain"),
        ("TEMPLATE", "Template", "Template"),
        ("EXAMPLE", "Example", "Contoh"),
        ("DEFINITION", "Definition", "Definisi"),
        ("INTRODUCTION", "Introduction", "Pengantar"),
        ("NOT_AUDITABLE", "Not auditable", "Tidak bisa diaudit dari ticket"),
        ("OTHER", "Other", "Lainnya"),
    ],
    "ref_unresolved_kind": [
        ("AMBIGUITY", "Ambiguity", "Teks policy ambigu"),
        ("CONFLICT", "Conflict", "Konflik di dalam atau antar policy"),
        ("UNREADABLE_ASSET", "Unreadable asset", "Gambar atau lampiran tidak terbaca"),
        ("UNRESOLVED_REFERENCE", "Unresolved reference", "Rujukan tidak ditemukan"),
    ],
    "ref_deactivation_reason": [
        ("SUPERSEDED", "Superseded", "Digantikan versi yang lebih baru"),
        ("MANUAL", "Manual", "Dimatikan admin"),
    ],
    "ref_source_type": [
        ("OUTLINE", "Outline", "Markdown ditarik dari Outline"),
    ],
}

BLOCKS_ACTIVATION = {
    "UNRESOLVED_ITEMS": True, "COVERAGE_INCOMPLETE": True, "NEEDS_VALIDATOR": True,
    "RULES_PENDING_REVIEW": True, "SEVERITY_MISSING": True, "SOURCE_CHANGED": False,
}

TRANSITIONS = [
    ("DRAFT", "COMPILING"), ("DRAFT", "DISCARDED"),
    ("COMPILING", "IN_REVIEW"), ("COMPILING", "DRAFT"),
    ("IN_REVIEW", "DRAFT"), ("IN_REVIEW", "ACTIVE"), ("IN_REVIEW", "DISCARDED"),
    ("ACTIVE", "DEACTIVATED"),
]

REFERENCE_TABLES = list(REFERENCE_VALUES)
LOCKED_STATUSES = "('ACTIVE', 'DEACTIVATED', 'DISCARDED')"


def literal(value):
    return "'" + value.replace("'", "''") + "'"


def upgrade():
    # ------------------------------------------------------------ reference tables
    for table, values in REFERENCE_VALUES.items():
        extra = ", blocks_activation boolean NOT NULL" if table == "ref_flag_type" else ""
        op.execute(f"""
            CREATE TABLE {table} (
                code text PRIMARY KEY,
                label text NOT NULL,
                description text NOT NULL DEFAULT '',
                sort_order integer NOT NULL,
                is_active boolean NOT NULL DEFAULT true{extra}
            )
        """)
        for order, (code, label, description) in enumerate(values, start=1):
            columns, extra_value = "code, label, description, sort_order", ""
            if table == "ref_flag_type":
                columns += ", blocks_activation"
                extra_value = ", " + ("true" if BLOCKS_ACTIVATION[code] else "false")
            op.execute(
                f"INSERT INTO {table} ({columns}) VALUES "
                f"({literal(code)}, {literal(label)}, {literal(description)}, {order}{extra_value})"
            )

    op.execute("""
        CREATE FUNCTION ref_forbid_delete() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION USING MESSAGE = 'Kode referensi tidak boleh dihapus. Nonaktifkan dengan is_active = false.';
        END
        $$
    """)
    for table in REFERENCE_TABLES:
        op.execute(f"CREATE TRIGGER {table}_no_delete BEFORE DELETE ON {table} "
                   "FOR EACH ROW EXECUTE FUNCTION ref_forbid_delete()")

    op.execute("""
        CREATE TABLE policy_version_status_transitions (
            from_status text NOT NULL REFERENCES ref_policy_version_status (code),
            to_status text NOT NULL REFERENCES ref_policy_version_status (code),
            PRIMARY KEY (from_status, to_status),
            CHECK (from_status <> to_status)
        )
    """)
    for source, target in TRANSITIONS:
        op.execute("INSERT INTO policy_version_status_transitions (from_status, to_status) "
                   f"VALUES ({literal(source)}, {literal(target)})")

    # ------------------------------------------------ convert policy_versions (from 0004)
    op.execute("""
        DO $$
        DECLARE c record;
        BEGIN
            FOR c IN
                SELECT conname FROM pg_constraint
                WHERE conrelid = to_regclass('policy_versions') AND contype = 'c'
                  AND (position('lifecycle_status' in pg_get_constraintdef(oid)) > 0
                       OR position('outline' in pg_get_constraintdef(oid)) > 0)
            LOOP
                EXECUTE 'ALTER TABLE policy_versions DROP CONSTRAINT ' || quote_ident(c.conname);
            END LOOP;
        END
        $$
    """)
    op.execute("ALTER TABLE policy_versions ALTER COLUMN lifecycle_status DROP DEFAULT")
    op.execute("""
        UPDATE policy_versions SET
            lifecycle_status = CASE lifecycle_status
                WHEN 'archived' THEN 'DEACTIVATED' ELSE upper(lifecycle_status) END,
            source_type = upper(source_type)
    """)
    op.execute("ALTER TABLE policy_versions ALTER COLUMN lifecycle_status SET DEFAULT 'DRAFT'")
    op.execute("""
        ALTER TABLE policy_versions
            ADD COLUMN effective_from timestamptz,
            ADD COLUMN deactivation_reason text REFERENCES ref_deactivation_reason (code),
            ADD CONSTRAINT policy_versions_lifecycle_fk
                FOREIGN KEY (lifecycle_status) REFERENCES ref_policy_version_status (code),
            ADD CONSTRAINT policy_versions_source_type_fk
                FOREIGN KEY (source_type) REFERENCES ref_source_type (code)
    """)
    op.execute("""
        UPDATE policy_versions SET effective_from = published_at
        WHERE lifecycle_status IN ('ACTIVE', 'DEACTIVATED') AND published_at IS NOT NULL
    """)
    op.execute("UPDATE policy_versions SET deactivation_reason = 'SUPERSEDED' WHERE lifecycle_status = 'DEACTIVATED'")
    op.execute("""
        ALTER TABLE policy_versions ADD CONSTRAINT policy_versions_deactivation_chk
            CHECK ((lifecycle_status = 'DEACTIVATED') = (deactivation_reason IS NOT NULL))
    """)
    op.execute("""
        CREATE UNIQUE INDEX policy_versions_one_active_status
        ON policy_versions (policy_id) WHERE lifecycle_status = 'ACTIVE'
    """)

    # ----------------------------------------------------------------- new tables
    op.execute("""
        CREATE TABLE policy_version_status_history (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            policy_version_id bigint NOT NULL REFERENCES policy_versions (id),
            from_status text REFERENCES ref_policy_version_status (code),
            to_status text NOT NULL REFERENCES ref_policy_version_status (code),
            changed_by text,
            reason text,
            changed_at timestamptz NOT NULL DEFAULT now()
        )
    """)
    op.execute("CREATE INDEX policy_version_status_history_version_idx ON policy_version_status_history (policy_version_id)")
    op.execute("""
        INSERT INTO policy_version_status_history (policy_version_id, from_status, to_status, changed_by, reason)
        SELECT id, NULL, lifecycle_status, 'migration', 'Dibuat oleh migrasi 0005 dari status yang sudah ada'
        FROM policy_versions
    """)

    op.execute("""
        CREATE TABLE policy_version_flags (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            policy_version_id bigint NOT NULL REFERENCES policy_versions (id),
            flag_type text NOT NULL REFERENCES ref_flag_type (code),
            raised_at timestamptz NOT NULL DEFAULT now(),
            cleared_at timestamptz,
            detail jsonb NOT NULL DEFAULT '{}',
            CHECK (cleared_at IS NULL OR cleared_at >= raised_at)
        )
    """)
    op.execute("""
        CREATE UNIQUE INDEX policy_version_flags_one_open
        ON policy_version_flags (policy_version_id, flag_type) WHERE cleared_at IS NULL
    """)

    op.execute("""
        CREATE TABLE policy_sections (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            policy_version_id bigint NOT NULL REFERENCES policy_versions (id),
            section_id text NOT NULL,
            position integer NOT NULL CHECK (position >= 0),
            level smallint CHECK (level BETWEEN 1 AND 6),
            heading text,
            anchor text,
            start_line integer NOT NULL CHECK (start_line >= 1),
            end_line integer NOT NULL,
            content_hash text NOT NULL,
            text text NOT NULL,
            UNIQUE (policy_version_id, section_id),
            UNIQUE (policy_version_id, position),
            CHECK (end_line >= start_line)
        )
    """)

    op.execute("""
        CREATE TABLE compile_runs (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            policy_version_id bigint NOT NULL REFERENCES policy_versions (id),
            status text NOT NULL DEFAULT 'QUEUED' REFERENCES ref_compile_run_status (code),
            stage text REFERENCES ref_compile_stage (code),
            requested_by text,
            extractor text NOT NULL,
            model_id text,
            prompt_version text,
            schema_version text NOT NULL,
            input_hash text NOT NULL,
            document_map jsonb,
            extract_output jsonb,
            omission_report jsonb,
            validation_report jsonb,
            error_summary text,
            attempt integer NOT NULL DEFAULT 1 CHECK (attempt >= 1),
            created_at timestamptz NOT NULL DEFAULT now(),
            started_at timestamptz,
            heartbeat_at timestamptz,
            finished_at timestamptz,
            UNIQUE (id, policy_version_id),
            CHECK (status <> 'FAILED' OR error_summary IS NOT NULL),
            CHECK ((finished_at IS NOT NULL) = (status IN ('SUCCEEDED', 'FAILED', 'CANCELLED')))
        )
    """)
    op.execute("""
        CREATE UNIQUE INDEX compile_runs_one_open
        ON compile_runs (policy_version_id) WHERE status IN ('QUEUED', 'RUNNING')
    """)
    op.execute("""
        ALTER TABLE policy_versions ADD COLUMN current_compile_run_id bigint,
            ADD CONSTRAINT policy_versions_current_run_fk FOREIGN KEY (current_compile_run_id, id)
                REFERENCES compile_runs (id, policy_version_id)
    """)

    op.execute("""
        CREATE TABLE policy_rules (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            policy_version_id bigint NOT NULL,
            compile_run_id bigint,
            rule_id text NOT NULL CHECK (rule_id ~ '^[A-Z][A-Z0-9]*-[0-9]{3,}$'),
            local_key text NOT NULL,
            section_id text NOT NULL,
            line_start integer NOT NULL CHECK (line_start >= 1),
            line_end integer NOT NULL,
            source_quote text NOT NULL,
            quote_hash text NOT NULL,
            requirement text NOT NULL,
            obligation text NOT NULL REFERENCES ref_obligation (code),
            subject text NOT NULL REFERENCES ref_rule_subject (code),
            evaluation_type text NOT NULL REFERENCES ref_evaluation_type (code),
            validator_name text,
            validator_params jsonb NOT NULL DEFAULT '{}',
            needs_validator boolean NOT NULL DEFAULT false,
            applicability jsonb NOT NULL DEFAULT '{}',
            evidence_sources jsonb NOT NULL,
            criteria jsonb NOT NULL,
            depends_on jsonb NOT NULL DEFAULT '[]',
            ambiguities jsonb NOT NULL DEFAULT '[]',
            llm_proposal jsonb,
            created_by_admin boolean NOT NULL DEFAULT false,
            review_status text NOT NULL DEFAULT 'PROPOSED' REFERENCES ref_rule_review_status (code),
            severity text REFERENCES ref_severity (code),
            mandatory boolean,
            weight integer NOT NULL DEFAULT 1 CHECK (weight >= 1),
            reviewed_by text,
            reviewed_at timestamptz,
            created_at timestamptz NOT NULL DEFAULT now(),
            UNIQUE (policy_version_id, rule_id),
            UNIQUE (policy_version_id, compile_run_id, local_key),
            FOREIGN KEY (policy_version_id, section_id) REFERENCES policy_sections (policy_version_id, section_id),
            FOREIGN KEY (compile_run_id, policy_version_id) REFERENCES compile_runs (id, policy_version_id),
            CHECK (line_end >= line_start),
            CHECK (created_by_admin OR (llm_proposal IS NOT NULL AND compile_run_id IS NOT NULL)),
            CHECK ((evaluation_type = 'SEMANTIC' AND validator_name IS NULL AND NOT needs_validator)
                   OR (evaluation_type <> 'SEMANTIC' AND ((validator_name IS NOT NULL) <> needs_validator))),
            CHECK (review_status = 'PROPOSED' OR (reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL)),
            CHECK (review_status <> 'PROPOSED' OR (reviewed_by IS NULL AND reviewed_at IS NULL))
        )
    """)
    op.execute("CREATE INDEX policy_rules_version_idx ON policy_rules (policy_version_id, review_status)")
    op.execute("CREATE INDEX policy_rules_quote_hash_idx ON policy_rules (quote_hash)")

    op.execute("""
        CREATE TABLE policy_rule_additional_sources (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            policy_rule_id bigint NOT NULL REFERENCES policy_rules (id),
            section_id text NOT NULL,
            quote text NOT NULL,
            line_start integer NOT NULL CHECK (line_start >= 1),
            line_end integer NOT NULL,
            CHECK (line_end >= line_start)
        )
    """)
    op.execute("""
        CREATE TABLE policy_rule_examples (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            policy_rule_id bigint NOT NULL REFERENCES policy_rules (id),
            label text NOT NULL REFERENCES ref_example_label (code),
            text text NOT NULL,
            quote text NOT NULL
        )
    """)
    op.execute("""
        CREATE TABLE policy_not_requirements (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            policy_version_id bigint NOT NULL,
            compile_run_id bigint NOT NULL,
            section_id text NOT NULL,
            reason text NOT NULL REFERENCES ref_not_requirement_reason (code),
            quote text NOT NULL,
            line_start integer NOT NULL CHECK (line_start >= 1),
            line_end integer NOT NULL,
            duplicate_of_rule_id bigint REFERENCES policy_rules (id),
            review_status text NOT NULL DEFAULT 'PROPOSED' REFERENCES ref_rule_review_status (code),
            reviewed_by text,
            reviewed_at timestamptz,
            FOREIGN KEY (policy_version_id, section_id) REFERENCES policy_sections (policy_version_id, section_id),
            FOREIGN KEY (compile_run_id, policy_version_id) REFERENCES compile_runs (id, policy_version_id),
            CHECK (line_end >= line_start),
            CHECK ((reason = 'DUPLICATE') = (duplicate_of_rule_id IS NOT NULL)),
            CHECK (review_status = 'PROPOSED' OR (reviewed_by IS NOT NULL AND reviewed_at IS NOT NULL))
        )
    """)
    op.execute("""
        CREATE TABLE policy_unresolved_items (
            id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
            policy_version_id bigint NOT NULL,
            compile_run_id bigint,
            origin text NOT NULL CHECK (origin IN ('MAP', 'EXTRACT', 'VALIDATE', 'OMISSION_CHECK', 'MANUAL')),
            kind text NOT NULL REFERENCES ref_unresolved_kind (code),
            description text NOT NULL,
            section_id text,
            quote text,
            resolved_at timestamptz,
            resolved_by text,
            resolution_note text,
            created_at timestamptz NOT NULL DEFAULT now(),
            FOREIGN KEY (policy_version_id, section_id) REFERENCES policy_sections (policy_version_id, section_id),
            FOREIGN KEY (compile_run_id, policy_version_id) REFERENCES compile_runs (id, policy_version_id),
            CHECK ((resolved_at IS NULL) = (resolved_by IS NULL))
        )
    """)

    # ------------------------------------------------------------ guards and history
    op.execute(f"""
        CREATE FUNCTION policy_version_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF OLD.lifecycle_status IN {LOCKED_STATUSES} AND (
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
    """)
    op.execute("CREATE TRIGGER policy_versions_guard BEFORE UPDATE ON policy_versions "
               "FOR EACH ROW EXECUTE FUNCTION policy_version_guard()")

    op.execute("""
        CREATE FUNCTION policy_version_history() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF TG_OP = 'INSERT' THEN
                INSERT INTO policy_version_status_history (policy_version_id, from_status, to_status, changed_by, reason)
                VALUES (NEW.id, NULL, NEW.lifecycle_status, NULLIF(current_setting('audit.actor', true), ''),
                        NULLIF(current_setting('audit.reason', true), ''));
            ELSIF NEW.lifecycle_status IS DISTINCT FROM OLD.lifecycle_status THEN
                INSERT INTO policy_version_status_history (policy_version_id, from_status, to_status, changed_by, reason)
                VALUES (NEW.id, OLD.lifecycle_status, NEW.lifecycle_status, NULLIF(current_setting('audit.actor', true), ''),
                        NULLIF(current_setting('audit.reason', true), ''));
            END IF;
            RETURN NULL;
        END
        $$
    """)
    op.execute("CREATE TRIGGER policy_versions_history AFTER INSERT OR UPDATE ON policy_versions "
               "FOR EACH ROW EXECUTE FUNCTION policy_version_history()")

    op.execute("""
        CREATE FUNCTION policy_child_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            version_id bigint;
            version_status text;
        BEGIN
            IF TG_OP = 'DELETE' THEN version_id := OLD.policy_version_id; ELSE version_id := NEW.policy_version_id; END IF;
            SELECT lifecycle_status INTO version_status FROM policy_versions WHERE id = version_id;
            IF version_status IS NOT NULL AND version_status NOT IN ('COMPILING', 'IN_REVIEW') THEN
                RAISE EXCEPTION USING MESSAGE = 'Rule dan section hanya bisa diubah saat versi COMPILING atau IN_REVIEW';
            END IF;
            IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
            RETURN NEW;
        END
        $$
    """)
    for table in ("policy_sections", "policy_rules", "policy_not_requirements", "policy_unresolved_items"):
        op.execute(f"CREATE TRIGGER {table}_guard BEFORE INSERT OR UPDATE OR DELETE ON {table} "
                   "FOR EACH ROW EXECUTE FUNCTION policy_child_guard()")

    op.execute("""
        CREATE FUNCTION policy_rule_child_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE
            rule_pk bigint;
            version_status text;
        BEGIN
            IF TG_OP = 'DELETE' THEN rule_pk := OLD.policy_rule_id; ELSE rule_pk := NEW.policy_rule_id; END IF;
            SELECT v.lifecycle_status INTO version_status
            FROM policy_rules r JOIN policy_versions v ON v.id = r.policy_version_id WHERE r.id = rule_pk;
            IF version_status IS NOT NULL AND version_status NOT IN ('COMPILING', 'IN_REVIEW') THEN
                RAISE EXCEPTION USING MESSAGE = 'Rule hanya bisa diubah saat versi COMPILING atau IN_REVIEW';
            END IF;
            IF TG_OP = 'DELETE' THEN RETURN OLD; END IF;
            RETURN NEW;
        END
        $$
    """)
    for table in ("policy_rule_additional_sources", "policy_rule_examples"):
        op.execute(f"CREATE TRIGGER {table}_guard BEFORE INSERT OR UPDATE OR DELETE ON {table} "
                   "FOR EACH ROW EXECUTE FUNCTION policy_rule_child_guard()")

    op.execute("""
        CREATE FUNCTION policy_rules_protect() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            IF NEW.rule_id IS DISTINCT FROM OLD.rule_id
               OR NEW.policy_version_id IS DISTINCT FROM OLD.policy_version_id
               OR NEW.compile_run_id IS DISTINCT FROM OLD.compile_run_id
               OR NEW.local_key IS DISTINCT FROM OLD.local_key
               OR NEW.llm_proposal IS DISTINCT FROM OLD.llm_proposal THEN
                RAISE EXCEPTION USING MESSAGE = 'rule_id, versi, compile run, local_key, dan usulan LLM tidak boleh diubah';
            END IF;
            RETURN NEW;
        END
        $$
    """)
    op.execute("CREATE TRIGGER policy_rules_protect BEFORE UPDATE ON policy_rules "
               "FOR EACH ROW EXECUTE FUNCTION policy_rules_protect()")


def downgrade():
    for table in ("policy_rules",):
        op.execute(f"DROP TRIGGER policy_rules_protect ON {table}")
    for table in ("policy_rule_additional_sources", "policy_rule_examples"):
        op.execute(f"DROP TRIGGER {table}_guard ON {table}")
    for table in ("policy_sections", "policy_rules", "policy_not_requirements", "policy_unresolved_items"):
        op.execute(f"DROP TRIGGER {table}_guard ON {table}")
    op.execute("DROP TRIGGER policy_versions_history ON policy_versions")
    op.execute("DROP TRIGGER policy_versions_guard ON policy_versions")
    for function in ("policy_rules_protect", "policy_rule_child_guard", "policy_child_guard",
                     "policy_version_history", "policy_version_guard"):
        op.execute(f"DROP FUNCTION {function}()")

    op.execute("ALTER TABLE policy_versions DROP CONSTRAINT policy_versions_current_run_fk")
    op.execute("ALTER TABLE policy_versions DROP COLUMN current_compile_run_id")
    for table in ("policy_unresolved_items", "policy_not_requirements", "policy_rule_examples",
                  "policy_rule_additional_sources", "policy_rules", "compile_runs", "policy_sections",
                  "policy_version_flags", "policy_version_status_history"):
        op.execute(f"DROP TABLE {table}")

    op.execute("DROP INDEX policy_versions_one_active_status")
    op.execute("ALTER TABLE policy_versions DROP CONSTRAINT policy_versions_deactivation_chk")
    op.execute("ALTER TABLE policy_versions DROP CONSTRAINT policy_versions_source_type_fk")
    op.execute("ALTER TABLE policy_versions DROP CONSTRAINT policy_versions_lifecycle_fk")
    op.execute("ALTER TABLE policy_versions DROP COLUMN deactivation_reason")
    op.execute("ALTER TABLE policy_versions DROP COLUMN effective_from")
    op.execute("ALTER TABLE policy_versions ALTER COLUMN lifecycle_status DROP DEFAULT")
    op.execute("""
        UPDATE policy_versions SET
            lifecycle_status = CASE lifecycle_status
                WHEN 'DEACTIVATED' THEN 'archived' WHEN 'DISCARDED' THEN 'archived' ELSE lower(lifecycle_status) END,
            source_type = lower(source_type)
    """)
    op.execute("ALTER TABLE policy_versions ALTER COLUMN lifecycle_status SET DEFAULT 'draft'")
    op.execute("""
        ALTER TABLE policy_versions
            ADD CONSTRAINT policy_versions_lifecycle_status_check
                CHECK (lifecycle_status IN ('draft', 'compiling', 'in_review', 'active', 'archived')),
            ADD CONSTRAINT policy_versions_source_type_check CHECK (source_type IN ('outline'))
    """)

    op.execute("DROP TABLE policy_version_status_transitions")
    for table in reversed(REFERENCE_TABLES):
        op.execute(f"DROP TABLE {table}")
    op.execute("DROP FUNCTION ref_forbid_delete()")

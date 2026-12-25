"""Retire the policy compiler and audit data from existing ticket databases.

Fresh installs start with 0007 and never create these objects. Restore the
pre-upgrade backup to recover the old application and its data together.
"""

from alembic import op

revision = "0010_tickets_only"
down_revision = "0009_retire_legacy_mcp"


def upgrade():
    op.execute("SET LOCAL lock_timeout = '5s'")
    op.execute("""
        DO $$ BEGIN
            IF NOT pg_try_advisory_xact_lock(473812, 1)
               OR NOT pg_try_advisory_xact_lock(473812, 4) THEN
                RAISE EXCEPTION 'Stop active jobs before upgrading';
            END IF;
        END $$;
    """)
    # RESTRICT keeps dependencies outside this explicit list from being removed.
    op.execute("""
        DROP TABLE IF EXISTS
            public.audit_results, public.audit_rules, public.audit_run_policy_versions,
            public.audit_runs, public.compile_runs, public.policies,
            public.policy_not_requirements, public.policy_review_events,
            public.policy_rule_additional_sources, public.policy_rule_examples,
            public.policy_rules, public.policy_sections, public.policy_status_sections,
            public.policy_unresolved_items, public.policy_version_flags,
            public.policy_version_status_history, public.policy_version_status_transitions,
            public.policy_versions, public.ref_compile_run_status, public.ref_compile_stage,
            public.ref_condition_kind, public.ref_deactivation_reason, public.ref_evaluation_type,
            public.ref_example_label, public.ref_flag_type, public.ref_not_requirement_reason,
            public.ref_obligation, public.ref_policy_version_status, public.ref_rule_review_status,
            public.ref_rule_subject, public.ref_section_class, public.ref_section_disposition,
            public.ref_severity, public.ref_source_type, public.ref_unresolved_kind
        RESTRICT;
    """)
    op.execute("""
        DROP FUNCTION IF EXISTS
            public.audit_forbid_modify(), public.policy_activation_blockers(bigint),
            public.policy_activation_readiness(bigint), public.policy_child_guard(),
            public.policy_review_events_attest_check(), public.policy_rule_child_guard(),
            public.policy_rules_protect(), public.policy_source_refs_valid(jsonb,text,integer,integer,text),
            public.policy_state_fingerprint(bigint), public.policy_version_guard(),
            public.policy_version_history(), public.policy_version_source_hash_check(),
            public.ref_forbid_delete()
        RESTRICT;
    """)


def downgrade():
    raise RuntimeError("Restore the pre-upgrade backup to recover removed tables and data.")

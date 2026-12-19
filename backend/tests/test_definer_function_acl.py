"""Who may execute the SECURITY DEFINER functions of the `public` schema (issues #719, #972 and #1362, revisions 0211, 0237 and 0244).

A definer function runs with its owner's rights and, in this schema, with row security off. A role that may execute a
definer *trigger* function can attach it to a temporary table of its own (the runtime role has the TEMP privilege) and
feed it rows that name another organization's ids: the function looks the rows up across organizations and its pass or
refusal is a yes or no for every guess. A trigger fires without the table's owner or the caller holding EXECUTE, and a
trigger function cannot be called directly ("trigger functions can only be called as triggers"), so the only thing the
privilege buys for such a function is that probe. Hence, without exception:

* no definer function in `public` is executable by PUBLIC (the default of `CREATE FUNCTION`, which a revision has to
  revoke explicitly; `CREATE OR REPLACE` keeps the ACL, a `DROP` and `CREATE` resets it);
* no definer *trigger* function in `public` is executable by a runtime role (`app_rw`, `app_worker` which inherits it,
  `app_review`).

Every other definer function can be called by a role that may execute it with any organization's ids, so isolation
rests on the function checking its own arguments. `DEFINER_ALLOW_LIST` names each definer function a runtime role may
execute, the role that holds EXECUTE by name, the callers (files under `backend/app/`, separated by a space, or the
row-level security policy whose expression runs it with the caller's rights) and how it binds the caller's organization. A runtime role executes
exactly the functions on the list: a revision that grants a new one adds its line here, with its caller and binding,
and a function no runtime path calls any more is revoked (0237 revoked thirteen) instead of staying listed. A definer
function that only other definer functions call needs no runtime grant: the inner call runs with the owner's rights.
"""
import ast
import functools
import importlib
import re
import uuid
from pathlib import Path

import pytest
from sqlalchemy import text
from sqlalchemy.exc import DBAPIError

from tests.test_financial_scope_boundary import scope_seed as scope_seed, worker_tenant as worker_tenant
from tests.test_invoice_source_custody import store as store, fixture
from tests.test_m6_zahlungen import m6_seed as m6_seed  # noqa: F401  (organization A's rows the probes name)
from tests.test_scoped_account_statements import client
from tests.test_visual_extract_artifacts import basis

RUNTIME_ROLES = ("app_rw", "app_worker", "app_review")
REVISION = "migrations.versions.0211_definer_trigger_functions_closed"
ALLOW_LIST_REVISION = "migrations.versions.0237_definer_function_allow_list"
APP = Path(__file__).resolve().parents[1] / "app"

# How a listed function binds the caller's organization (session settings `app.current_org_id`, `app.current_user_id`):
BINDINGS = {
    # compares the organization it works on with app.current_org_id (itself, or through scope_actor_role, lock_intake or
    # an access helper that does) before it reads or writes a row, and looks row ids up only inside that organization;
    "org",
    # a worker or import job function: the claimed row's lease or fence token and the current organization;
    "token",
    # runs before a session exists (sign-in lookup, session check, signup, invitation, password reset, first setup):
    # refused while an organization is set, or answers only for a secret token or the exact credentials;
    "pre-auth",
    # answers across organizations by design (sign-in addresses are unique across organizations, #134), but only the
    # current administrator of the organization it is called for, in an `app_rw` session; anyone else gets SQLSTATE
    # 42501 and one constant message whatever the arguments. The body is checked against ADMINISTRATOR_GUARD below.
    "administrator",
}
# What the body of an `administrator` function contains: the session role, the organization the session is set to, the
# administrator role of that organization and the refusal.
ADMINISTRATOR_GUARD = ("session_user<>'app_rw'", "current_setting('app.current_org_id'", "scope_actor_role(org)",
                       "'OWNER_ADMIN'", "ERRCODE='42501'")

# signature: (the runtime roles that hold EXECUTE by name, the caller, the binding). app_worker inherits app_rw.
DEFINER_ALLOW_LIST = {
    "accept_access_disposition(uuid,uuid,uuid,text,text,text,boolean,boolean,jsonb)": ("app_rw", "services/access_coverage_service.py", "org"),
    "accept_access_grants(uuid,uuid,uuid,text,jsonb)": ("app_rw", "services/access_coverage_service.py", "org"),
    "accept_user_invitation(text,text)": ("app_rw", "api/user_invitations.py", "pre-auth"),
    "access_coverage_audit_access(uuid,uuid)": ("app_rw", "policy audit_event.source_audit_read", "org"),
    "access_coverage_headers(uuid,timestamp with time zone,uuid,integer)": ("app_rw", "services/access_coverage_service.py", "org"),
    "access_coverage_page(uuid,uuid,text,uuid,integer)": ("app_rw", "services/access_coverage_service.py", "org"),
    "access_disposition_page(uuid,uuid,text,uuid,integer)": ("app_rw", "services/access_coverage_service.py", "org"),
    "access_disposition_status(uuid,uuid,jsonb)": ("app_rw", "services/access_coverage_service.py", "org"),
    "access_grant_proposal_for_snapshot(uuid,uuid)": ("app_rw", "services/access_coverage_service.py", "org"),
    "access_preparation_inventory(uuid)": ("app_rw", "api/access_preparation.py", "org"),
    "activate_context_mapping(uuid,uuid,uuid,uuid,text,text,integer,date,date,text,boolean)": ("app_rw", "api/context_mappings.py", "org"),
    "admit_intake_upload(uuid,uuid,jsonb)": ("app_review", "services/intake_service.py", "org"),
    "admit_invoice_upload(uuid,uuid,jsonb)": ("app_review", "services/invoice_document_service.py", "org"),
    "adopt_allocation(uuid,uuid,uuid,uuid,uuid,text,text,boolean,boolean,uuid)": ("app_rw", "services/allocation_adoption_service.py", "org"),
    "adopt_visual_allocation(uuid,uuid,uuid,uuid,uuid,text,uuid,text,text,boolean,boolean,uuid,uuid)": ("app_rw", "services/allocation_adoption_service.py", "org"),
    "allocation_adoption_preview(uuid,uuid)": ("app_rw", "services/allocation_adoption_service.py", "org"),
    "allocation_adoption_result(uuid,uuid)": ("app_rw", "services/allocation_adoption_service.py", "org"),
    "allocation_correction_detail(uuid,uuid)": ("app_rw", "services/allocation_adoption_service.py", "org"),
    "allocation_correction_for_set(uuid,uuid)": ("app_rw", "services/allocation_adoption_service.py", "org"),
    "allocation_correction_preview(uuid,uuid,uuid)": ("app_rw", "services/allocation_adoption_service.py", "org"),
    "allocation_proposal_access(uuid,uuid)": ("app_rw", "policy allocation_proposal.allocation_read", "org"),
    "allocation_replacement_candidates(uuid,uuid,uuid,integer)": ("app_rw", "api/allocation_adoptions.py", "org"),
    "allocation_replacement_preview(uuid,uuid,uuid)": ("app_rw", "api/allocation_adoptions.py", "org"),
    "allocation_set_access(uuid,uuid)": ("app_rw", "policy allocation_set.allocation_set_read", "org"),
    "allocation_treatment_snapshot(uuid,uuid)": ("app_rw", "services/allocation_treatment_service.py", "org"),
    "app_auth_lookup_versioned(text)": ("app_rw", "core/auth_db.py", "pre-auth"),
    "app_validate_session_versioned(uuid,uuid,integer)": ("app_rw app_review", "core/auth_db.py", "pre-auth"),
    "append_exception_event(uuid,uuid,uuid,uuid,text,text,timestamp with time zone)": ("app_rw", "services/exception_service.py", "org"),
    "apply_declaration_issue_revalidation(uuid,uuid,integer,jsonb)": ("app_review", "repositories/declaration_review_repo.py", "org"),
    "apply_declaration_review(uuid,uuid,integer,uuid[],text,jsonb,text,boolean)": ("app_review", "repositories/declaration_review_repo.py", "org"),
    "apply_intake_logical_delivery(uuid,uuid,uuid)": ("app_worker", "workers/outbox.py", "org"),
    "apply_person_privacy(uuid,uuid,text)": ("app_rw", "services/dsgvo_service.py", "org"),
    "assignment_candidate_source(uuid,uuid,uuid,uuid)": ("app_rw", "services/context_candidate_service.py", "org"),
    "assignment_proposal_access(uuid,uuid,uuid)": ("app_rw", "policy assignment_proposal.assignment_proposal_read", "org"),
    "attest_allocation_integrity(uuid,uuid,uuid,text,integer,text,text,bigint)": ("app_review", "services/allocation_adoption_service.py", "org"),
    "attest_financial_computation(uuid,text,uuid,text,jsonb,integer,text)": ("app_review", "services/financial_computation_service.py", "org"),
    "attest_runtime_budget(uuid,integer,xid8,jsonb)": ("app_review", "core/runtime_budget.py", "org"),
    "attest_visual_disclosure(uuid,uuid,uuid,text,integer,text,text,bigint)": ("app_review", "services/allocation_adoption_service.py", "org"),
    "attest_visual_extract(uuid,uuid,text,integer,text,jsonb)": ("app_review", "services/visual_extract_service.py", "org"),
    "bank_cost_open_amount(uuid,uuid)": ("app_rw", "repositories/cost_entry_repo.py", "org"),
    "begin_financial_computation(uuid,text,uuid,text)": ("app_rw", "services/financial_computation_service.py", "org"),
    "cancel_declaration_work(uuid,uuid)": ("app_rw", "services/declaration_import_service.py", "org"),
    "cancel_unauthorized_declaration(uuid,uuid,uuid,bigint,uuid)": ("app_rw", "repositories/declaration_import_repo.py", "org"),
    "cancel_unauthorized_invoice_attempt(uuid,uuid,uuid)": ("app_rw", "services/invoice_processing_service.py", "org"),
    "cancel_unauthorized_knowledge(uuid,uuid)": ("app_rw", "services/property_knowledge_service.py", "org"),
    "capture_access_coverage(uuid,uuid,uuid,jsonb)": ("app_rw", "services/access_coverage_service.py", "org"),
    "change_scoped_effect_control(uuid,uuid,text,uuid,text)": ("app_rw", "services/scope_control_service.py", "org"),
    "claim_declaration_work(uuid,text,integer)": ("app_worker", "repositories/declaration_import_repo.py", "org"),
    "claim_intake_extraction(uuid)": ("app_worker", "workers/intake_extraction.py", "org"),
    "claim_intake_inspection(uuid)": ("app_worker", "workers/workflow.py", "org"),
    "claim_outbox_delivery(uuid)": ("app_worker", "workers/outbox.py", "org"),
    "cleanup_password_reset_requests()": ("app_rw", "api/password_reset.py", "pre-auth"),
    "cleanup_signup_requests()": ("app_rw app_worker", "api/signup.py", "pre-auth"),
    "complete_correction_followup(uuid,uuid,uuid,text,text,boolean,boolean)": ("app_rw", "api/allocation_adoptions.py", "org"),
    "complete_intake_extraction(uuid,uuid,uuid,jsonb)": ("app_worker", "workers/intake_extraction.py", "org"),
    "complete_intake_inspection(uuid,uuid,uuid,jsonb)": ("app_worker", "workers/workflow.py", "org"),
    "complete_visual_extract(uuid,uuid,uuid,uuid,text,uuid)": ("app_rw", "services/visual_extract_service.py", "org"),
    "context_comparison_access(uuid,uuid,uuid,uuid)": ("app_rw", "policy context_decision.context_decision_read", "org"),
    "context_comparison_snapshot(uuid,uuid)": ("app_rw", "services/context_decision_service.py", "org"),
    "context_mapping_candidates(uuid,uuid,uuid,uuid)": ("app_rw", "services/context_candidate_service.py", "org"),
    "context_mapping_options(uuid,uuid,text,text)": ("app_rw", "api/context_mappings.py", "org"),
    "context_mapping_status(uuid,uuid)": ("app_rw", "api/context_mappings.py", "org"),
    "correct_allocation(uuid,uuid,uuid,uuid,uuid,text,text,boolean,boolean,boolean,uuid)": ("app_rw", "services/allocation_adoption_service.py", "org"),
    "correct_visual_allocation(uuid,uuid,uuid,text,uuid,uuid,text,text,boolean,boolean,boolean,uuid,uuid)": ("app_rw", "services/allocation_adoption_service.py", "org"),
    "correction_followup_status(uuid,uuid)": ("app_rw", "api/allocation_adoptions.py", "org"),
    "create_allocation_proposal(uuid,uuid,uuid,uuid,uuid,jsonb,text,boolean)": ("app_rw", "services/document_allocation_service.py", "org"),
    "create_allocation_treatment(uuid,uuid,uuid,uuid,uuid,text,jsonb,text,boolean)": ("app_rw", "services/allocation_treatment_service.py", "org"),
    "create_assignment_proposal(uuid,uuid,uuid,uuid,uuid,uuid,uuid,text)": ("app_rw", "services/assignment_service.py", "org"),
    "create_context_decision(uuid,uuid,uuid,uuid,uuid,uuid,text,uuid,text,integer,text,text,boolean)": ("app_rw", "services/context_decision_service.py", "org"),
    "create_duplicate_comparison(uuid,uuid,uuid,uuid,uuid,text,text,boolean)": ("app_rw", "services/duplicate_comparison_service.py", "org"),
    "create_exception_completion(uuid,uuid,uuid,uuid,text,text,boolean)": ("app_rw", "services/exception_service.py", "org"),
    "create_intake_batch(uuid,uuid,uuid,jsonb)": ("app_rw", "services/intake_service.py", "org"),
    "create_invoice_review(uuid,uuid,uuid,uuid,uuid,jsonb,text,boolean)": ("app_rw", "services/invoice_review_service.py", "org"),
    "create_logical_document(uuid,uuid,uuid,integer,integer,text)": ("app_rw", "api/logical_documents.py", "org"),
    "declaration_queue_actor(uuid,uuid,uuid)": ("app_rw", "repositories/declaration_import_repo.py", "org"),
    "declaration_review_request(uuid,uuid,text,uuid,text,jsonb)": ("app_review", "repositories/declaration_review_repo.py", "org"),
    "declaration_worker_effect_access(uuid,uuid,text[])": ("app_rw", "workers/declaration_import.py", "org"),
    "dunning_contact_access(uuid,uuid,uuid,text)": ("app_rw", "services/dunning_service.py", "org"),
    "dunning_history_complete(uuid,uuid,uuid)": ("app_rw", "services/dunning_scope_service.py", "org"),
    "dunning_notice_contact_access(uuid,uuid,uuid,uuid,text,jsonb,jsonb,text)": ("app_rw", "services/dunning_scope_service.py", "org"),
    "dunning_notice_owner_ids(uuid,uuid,text,jsonb,jsonb)": ("app_rw", "services/dunning_service.py", "org"),
    "dunning_quarantine_page(uuid,uuid,integer)": ("app_rw", "services/dunning_quarantine_service.py", "org"),
    "dunning_scope_access(uuid,uuid,text,uuid,uuid)": ("app_rw", "services/dunning_scope_service.py", "org"),
    "dunning_scope_access(uuid,uuid,text,uuid,uuid,uuid)": ("app_rw", "policy dunning_notice.dunning_bound_read", "org"),
    "dunning_source_access(uuid,uuid,text)": ("app_rw", "services/dunning_scope_service.py", "org"),
    "dunning_unit_history_complete(uuid,uuid,uuid[])": ("app_rw", "services/dunning_scope_service.py", "org"),
    "duplicate_candidates(uuid,uuid,uuid,integer)": ("app_rw", "services/duplicate_comparison_service.py", "org"),
    "duplicate_comparison_access(uuid,uuid)": ("app_rw", "policy duplicate_comparison.duplicate_read", "org"),
    "exception_case_access(uuid,uuid)": ("app_rw", "policy exception_case.exception_read", "org"),
    "exception_case_work_access(uuid,uuid)": ("app_rw", "services/exception_service.py", "org"),
    "exception_completion_preview(uuid,uuid)": ("app_rw", "services/exception_service.py", "org"),
    "exception_completion_state(uuid,uuid)": ("app_rw", "services/exception_service.py", "org"),
    "financial_parent_source_access(uuid,text,uuid,uuid)": ("app_rw", "policy settlement_line.financial_source_disclosure", "org"),
    "financial_property_exists(uuid,uuid)": ("app_rw", "repositories/property_repo.py", "org"),
    "financial_scope_access(uuid,text,uuid,text)": ("app_rw", "api/cost_entries.py", "org"),
    "has_person_data_capability(uuid,uuid,text)": ("app_rw", "policy person_data_domain.person_data_read", "org"),
    "has_property_data_capability(uuid,uuid,text)": ("app_rw", "services/property_source_admission_review_service.py", "org"),
    "has_scope_capability(uuid,uuid,text)": ("app_rw", "api/accounting_scopes.py", "org"),
    "hold_intake_extraction(uuid,uuid,uuid)": ("app_worker", "workers/intake_extraction.py", "token"),
    "import_restores_receipt(text,uuid,uuid,uuid)": ("app_rw", "policy property_creation_receipt.property_creation_insert", "org"),
    "import_restores_scope_binding(uuid,uuid,uuid)": ("app_rw", "policy accounting_scope_binding.scope_insert", "org"),
    "intake_batch_headers(uuid,timestamp with time zone,uuid,integer)": ("app_rw", "services/intake_service.py", "org"),
    "intake_batch_progress(uuid,integer)": ("app_rw", "repositories/intake_batch_repo.py", "org"),
    "intake_batch_status(uuid,uuid,integer,integer)": ("app_rw", "services/intake_service.py", "org"),
    "intake_export_original(uuid,uuid)": ("app_rw", "api/intake_batches.py", "org"),
    "intake_extraction_context(uuid,uuid,uuid)": ("app_worker", "declarations/intake_pipeline.py", "token"),
    "intake_extraction_status(uuid,uuid)": ("app_rw", "api/logical_documents.py", "org"),
    "intake_model_usage(uuid,uuid)": ("app_rw", "api/logical_documents.py", "org"),
    "intake_original_access(uuid,uuid,boolean)": ("app_rw", "policy intake_original.intake_original_read", "org"),
    "intake_original_export_access(uuid,uuid)": ("app_rw", "api/source_partitions.py", "org"),
    "intake_upload_target(uuid,uuid,text)": ("app_rw", "services/intake_service.py", "org"),
    "intake_worker_context(uuid,uuid,uuid)": ("app_worker", "workers/workflow.py", "token"),
    "invoice_attempt_authorized(uuid,uuid)": ("app_rw", "services/invoice_processing_service.py", "org"),
    "invoice_queue_count(uuid)": ("app_rw", "repositories/invoice_processing_repo.py", "org"),
    "invoice_queue_metadata(uuid,uuid)": ("app_worker", "repositories/invoice_processing_repo.py", "org"),
    "invoice_source_access(uuid,uuid,text)": ("app_rw", "services/invoice_document_service.py", "org"),
    "invoice_source_row_access(invoice_document,text)": ("app_rw", "policy invoice_document.classified_financial_read", "org"),
    "issue_password_reset(text)": ("app_rw", "api/password_reset.py", "pre-auth"),
    "knowledge_query_actor(uuid,uuid)": ("app_rw", "services/property_knowledge_service.py", "org"),
    "knowledge_query_source_access(uuid,uuid)": ("app_rw", "services/property_knowledge_service.py", "org"),
    "lease_end_credit_inputs(uuid,uuid,date,bigint,text[])": ("app_rw", "repositories/lease_agreement_repo.py", "org"),
    "lease_frozen_advance_credits(uuid,uuid[],character varying,date,date)": ("app_rw", "repositories/settlement_repo.py", "org"),
    "lease_item_demand_count(uuid,uuid,jsonb)": ("app_rw", "repositories/dunning_notice_repo.py", "org"),
    "lease_payments_outside_scope(uuid,uuid,uuid[])": ("app_rw", "repositories/payment_repo.py", "org"),
    "legacy_payment_proof(uuid,uuid,uuid)": ("app_rw", "services/scope_payment_reconciliation_service.py", "org"),
    "letter_recipients_access(uuid,uuid,date)": ("app_rw", "services/letter_service.py", "org"),
    "letter_request_access(uuid,uuid)": ("app_rw", "services/lease_document_service.py", "org"),
    "lock_declaration_lease_metadata(uuid,uuid,uuid,bigint,uuid,text[])": ("app_rw", "repositories/declaration_import_repo.py", "token"),
    "lock_declaration_review_graph(uuid,uuid)": ("app_review", "repositories/declaration_review_repo.py", "org"),
    "mandate_quarantine_page(uuid,uuid,integer)": ("app_rw", "services/mandate_quarantine_service.py", "org"),
    "mandate_source_access(uuid,uuid,text)": ("app_rw", "services/mandate_document_service.py", "org"),
    "mandate_source_audit_access(uuid,uuid)": ("app_rw", "policy audit_event.scoped_mandate_audit_read", "org"),
    "master_delete_reference_kind(uuid,text,uuid)": ("app_rw", "services/master_delete_service.py", "org"),
    "next_declaration_queue_metadata(uuid,timestamp with time zone)": ("app_rw", "workers/declaration_import.py", "org"),
    "organization_ai_monthly_usage(uuid,text[])": ("app_rw", "repositories/organization_ai_settings_repo.py", "org"),
    "organization_confirm_deletion(uuid,text)": ("app_rw", "services/organization_deletion_service.py", "org"),
    "organization_document_reference_count(uuid,text)": ("app_rw", "repositories/mandate_document_repo.py", "org"),
    "organization_import_admission(uuid,jsonb)": ("app_rw", "services/organization_import_service.py", "org"),  # the collisions it reports are global: a primary key is unique across organizations
    "organization_quota_usage(uuid)": ("app_rw", "services/quota_service.py", "org"),
    "organization_request_deletion(uuid)": ("app_rw", "services/organization_deletion_service.py", "org"),
    "payment_computation_context_valid(uuid,uuid,uuid)": ("app_rw", "repositories/payment_repo.py", "org"),
    "person_data_setup_target_exists(uuid,uuid)": ("app_rw", "services/person_data_domain_service.py", "org"),
    "person_retention_view(uuid,uuid,text)": ("app_rw", "repositories/dsgvo_repo.py", "org"),
    "person_source_access(uuid,uuid,text)": ("app_rw", "api/persons.py", "org"),
    "person_source_row_access(uuid,uuid,uuid,text)": ("app_rw", "policy person.contact_source_read", "org"),
    "prepare_allocation_adoption(uuid,uuid,uuid,uuid,uuid,text,text,boolean,boolean)": ("app_rw", "services/allocation_adoption_service.py", "org"),
    "prepare_allocation_correction(uuid,uuid,uuid,uuid,uuid,text,text,boolean,boolean,boolean)": ("app_rw", "services/allocation_adoption_service.py", "org"),
    "prepare_allocation_replacement(uuid,uuid,uuid,uuid,uuid,text,text,boolean,boolean,boolean)": ("app_rw", "services/allocation_adoption_service.py", "org"),
    "prepare_financial_computation(uuid,text,uuid,text)": ("app_rw", "services/financial_computation_service.py", "org"),
    "prepare_visual_allocation(uuid,uuid,uuid,uuid,uuid,text,uuid,text,text,boolean,boolean)": ("app_rw", "services/allocation_adoption_service.py", "org"),
    "prepare_visual_allocation_correction(uuid,uuid,uuid,text,uuid,uuid,text,text,boolean,boolean,boolean)": ("app_rw", "services/allocation_adoption_service.py", "org"),
    "prepare_visual_disclosure(uuid,uuid,uuid,uuid,uuid,text,uuid,text,boolean)": ("app_rw", "services/visual_disclosure_service.py", "org"),
    "prepare_visual_extract(uuid,uuid,uuid,uuid,text)": ("app_rw", "services/visual_extract_service.py", "org"),
    "privacy_financial_context_complete(uuid,uuid,text)": ("app_rw", "repositories/dsgvo_repo.py", "org"),
    "profile_reference_access(uuid,text,uuid)": ("app_rw", "services/cost_entry_service.py", "org"),
    "profile_source_access(uuid,text,uuid,text)": ("app_rw", "api/cost_entries.py", "org"),
    "property_audit_control_access(uuid,text,uuid)": ("app_rw", "policy audit_event.source_audit_read", "org"),
    "property_data_setup_target_exists(uuid,uuid)": ("app_rw", "services/property_data_domain_service.py", "org"),
    "property_derived_row_access(uuid,text,jsonb,text)": ("app_rw app_review", "policy declaration_import_document.derived_source_read", "org"),
    "property_financial_disclosure_access(uuid,uuid,text)": ("app_rw", "api/reports.py", "org"),
    "property_financial_source_access(uuid,uuid)": ("app_rw", "services/financial_scope_service.py", "org"),
    "property_has_classified_finance(uuid,uuid)": ("app_rw", "services/financial_scope_service.py", "org"),
    "property_history_row_access(uuid,text,jsonb,text)": ("app_rw", "api/payments.py", "org"),
    "property_import_row_access(uuid,jsonb,text,boolean)": ("app_rw app_review", "services/declaration_import_service.py", "org"),
    "property_import_runtime_access(uuid,uuid,text)": ("app_rw app_review", "repositories/declaration_evaluation_repo.py", "org"),
    "property_master_access(uuid,uuid,text)": ("app_rw", "repositories/meter_repo.py", "org"),
    "property_meeting_access(uuid,text,uuid,text)": ("app_rw", "services/meeting_service.py", "org"),
    "property_meeting_property_access(uuid,uuid,text)": ("app_rw", "services/meeting_service.py", "org"),
    "property_meeting_row_access(uuid,text,jsonb,text)": ("app_rw", "services/organization_export_service.py", "org"),
    "property_original_row_access(uuid,uuid,uuid,uuid,text)": ("app_rw", "policy property_document.original_source_read", "org"),
    "property_source_access(uuid,text,uuid,text)": ("app_rw", "services/declaration_approval_service.py", "org"),
    "property_source_admission_candidates(uuid,uuid,integer,text)": ("app_rw", "services/property_source_admission_review_service.py", "org"),
    "property_source_admission_metadata(uuid,uuid)": ("app_rw", "services/property_source_admission_review_service.py", "org"),
    "property_source_classification_candidates(uuid,uuid,integer,text)": ("app_rw", "services/property_source_classification_service.py", "org"),
    "property_source_classification_context(uuid,uuid,boolean)": ("app_rw", "services/property_source_classification_service.py", "org"),
    "property_source_export_access(uuid,uuid,text)": ("app_rw", "services/property_document_service.py", "org"),
    "property_source_permitted(uuid,text,uuid,text)": ("app_rw", "api/bank_accounts.py", "org"),
    "property_source_review_access(uuid,uuid)": ("app_rw", "services/property_source_admission_review_service.py", "org"),
    "property_source_review_context(uuid,uuid,boolean)": ("app_rw", "services/property_source_admission_review_service.py", "org"),
    "property_source_review_original(uuid,uuid,text)": ("app_rw", "services/property_source_admission_review_service.py", "org"),
    "property_source_review_pending(uuid,uuid)": ("app_rw", "services/property_source_admission_review_service.py", "org"),
    "property_source_security_mode(uuid)": ("app_rw", "repositories/property_knowledge_query_repo.py", "org"),
    "propose_access_grants(uuid,uuid,uuid,text,jsonb,jsonb)": ("app_rw", "services/access_coverage_service.py", "org"),
    "provision_organization(text,text)": ("app_rw", "api/signup.py", "pre-auth"),
    "publish_visual_disclosure(uuid,uuid,uuid,uuid,uuid,text,uuid,text,boolean,uuid)": ("app_rw", "services/visual_disclosure_service.py", "org"),
    "receive_intake_original(uuid,uuid,text,jsonb)": ("app_rw", "services/intake_service.py", "org"),
    "reconcile_legacy_payments(uuid,uuid,uuid,jsonb,text)": ("app_rw", "services/scope_payment_reconciliation_service.py", "org"),
    "record_declaration_queue_request(uuid,uuid,uuid,text)": ("app_rw", "services/declaration_import_service.py", "org"),
    "record_financial_computation(uuid,uuid)": ("app_rw", "services/financial_computation_service.py", "org"),
    "record_invoice_extraction_revision(uuid,uuid,uuid,jsonb)": ("app_worker", "services/invoice_processing_service.py", "token"),
    "renew_declaration_work(uuid,uuid,uuid,bigint,uuid,integer)": ("app_worker", "repositories/declaration_import_repo.py", "token"),
    "renew_intake_extraction(uuid,uuid,uuid,integer)": ("app_worker", "declarations/intake_pipeline.py", "token"),
    "replace_allocation_source(uuid,uuid,uuid,uuid,uuid,text,text,boolean,boolean,boolean,uuid)": ("app_rw", "services/allocation_adoption_service.py", "org"),
    "replay_source_security_transition(uuid,uuid,jsonb)": ("app_rw", "services/access_coverage_service.py", "org"),
    "report_scope_source_access(uuid,uuid,text,uuid,uuid,uuid)": ("app_rw", "services/dunning_scope_service.py", "org"),
    "report_sources_before_special_levy(uuid,uuid,text)": ("app_rw", "policy dunning_scope_context.dunning_context_source_read", "org"),
    "request_signup_assented(text,text,text,text,text,text)": ("app_rw", "api/signup.py", "pre-auth"),
    "resend_signup(text)": ("app_rw", "api/signup.py", "pre-auth"),
    "reserve_history_access(uuid,uuid,date)": ("app_rw", "repositories/reserve_ledger_repo.py", "org"),
    "reserve_knowledge_query(uuid,uuid,text,text,numeric)": ("app_rw", "repositories/property_knowledge_query_repo.py", "org"),
    "reserve_knowledge_query_compat(uuid,uuid,text,text,numeric,timestamp with time zone,numeric,timestamp with time zone)": ("app_rw", "repositories/property_knowledge_query_repo.py", "org"),
    "reset_password_with_token(text,text)": ("app_rw", "api/password_reset.py", "pre-auth"),
    "reset_second_factor(uuid,uuid)": ("app_rw", "api/users.py", "org"),
    "retry_intake_extraction(uuid,uuid,uuid,uuid,text)": ("app_rw", "api/logical_documents.py", "org"),
    "retry_intake_inspection(uuid,uuid,uuid,uuid,text)": ("app_rw", "api/intake_batches.py", "org"),
    "review_access_coverage(uuid,uuid,uuid,text,jsonb)": ("app_rw", "services/access_coverage_service.py", "org"),
    "review_dunning_quarantine(uuid,uuid,uuid,text,text)": ("app_rw", "services/dunning_quarantine_service.py", "org"),
    "review_mandate_quarantine(uuid,uuid,uuid,text,text)": ("app_rw", "services/mandate_quarantine_service.py", "org"),
    "review_runtime_budget(uuid,uuid,uuid,text,text)": ("app_rw", "services/access_coverage_service.py", "org"),
    "review_source_partition(uuid,uuid,uuid,uuid,uuid[],text,boolean)": ("app_rw", "api/source_partitions.py", "org"),
    "revoke_context_mapping(uuid,uuid,uuid,uuid,text)": ("app_rw", "api/context_mappings.py", "org"),
    "runtime_budget_status(uuid)": ("app_rw", "services/access_coverage_service.py", "org"),
    "scope_actor_role(uuid)": ("app_rw app_review", "api/fristen.py", "org"),
    "scope_financial_inputs_classified(uuid,uuid)": ("app_rw", "services/financial_scope_service.py", "org"),
    "setup_first_organization(text,text,text,text,text)": ("app_rw", "api/setup.py", "pre-auth"),
    "signin_address_taken(uuid,text)": ("app_rw", "api/user_invitations.py services/organization_import_service.py", "administrator"),
    "signup_confirmation(text)": ("app_rw", "api/signup.py", "pre-auth"),
    "source_partition_access(uuid,uuid,boolean)": ("app_rw", "services/allocation_treatment_service.py", "org"),
    "source_partition_status(uuid,uuid,uuid)": ("app_rw", "api/source_partitions.py", "org"),
    "source_security_status(uuid)": ("app_rw", "services/access_coverage_service.py", "org"),
    "special_levy_list_scopes(uuid,uuid)": ("app_rw", "services/special_levy_service.py", "org"),
    "special_levy_sources(uuid,uuid,uuid,uuid,text)": ("app_rw", "services/organization_export_service.py", "org"),
    "special_levy_unit_allocations(uuid,uuid)": ("app_rw", "services/special_levy_service.py", "org"),
    "tenant_draft_delete_reason(uuid,uuid)": ("app_rw", "repositories/settlement_repo.py", "org"),
    "transition_declaration_work(uuid,uuid,uuid,bigint,uuid,text[],text,jsonb)": ("app_worker", "repositories/declaration_import_repo.py", "token"),
    "transition_source_security(uuid,uuid,jsonb)": ("app_rw", "services/access_coverage_service.py", "org"),
    "unit_in_financial_context(uuid,uuid)": ("app_rw", "repositories/settlement_repo.py", "org"),
    "verify_financial_computation_basis(uuid,text,uuid,text,jsonb)": ("app_rw", "services/financial_computation_service.py", "org"),
    "visual_allocation_correction_preview(uuid,uuid,uuid)": ("app_rw", "services/allocation_adoption_service.py", "org"),
    "visual_allocation_preview(uuid,uuid,uuid)": ("app_rw", "services/allocation_adoption_service.py", "org"),
    "visual_disclosure_content(uuid,uuid)": ("app_rw", "services/visual_disclosure_service.py", "org"),
    "visual_disclosure_detail(uuid,uuid)": ("app_rw", "services/visual_disclosure_service.py", "org"),
    "visual_disclosure_list(uuid,uuid,uuid,timestamp with time zone,uuid,integer)": ("app_rw", "services/visual_disclosure_service.py", "org"),
    "visual_disclosure_outgoing(uuid,timestamp with time zone,uuid,integer)": ("app_rw", "services/visual_disclosure_service.py", "org"),
    "visual_disclosure_target(uuid,uuid,uuid)": ("app_rw", "services/visual_disclosure_service.py", "org"),
    "visual_extract_content(uuid,uuid)": ("app_rw", "services/visual_extract_service.py", "org"),
    "visual_extract_history(uuid,uuid,timestamp with time zone,uuid,integer)": ("app_rw", "services/visual_extract_service.py", "org"),
    "weg_draft_delete_reason(uuid,uuid)": ("app_rw", "repositories/settlement_repo.py", "org"),
    "withdraw_visual_disclosure(uuid,uuid,uuid,uuid,text,boolean)": ("app_rw", "services/visual_disclosure_service.py", "org"),
}

_EXECUTABLE_DEFINER_FUNCTIONS = text("""
    SELECT p.oid::regprocedure::text FROM pg_proc p
    WHERE p.pronamespace = 'public'::regnamespace AND p.prosecdef
      AND (:triggers_only IS FALSE OR p.prorettype IN ('trigger'::regtype, 'event_trigger'::regtype))
      AND has_function_privilege(:role, p.oid, 'EXECUTE')
    ORDER BY 1""")

# Who may execute a function, whichever way its ACL is stored: REVOKE then GRANT stores an explicit ACL equal to the
# owner's default instead of NULL, so the grantees (not proacl::text) are what a downgrade has to restore.
_EXECUTORS = """
    SELECT array_agg(CASE WHEN a.grantee = 0 THEN 'PUBLIC' ELSE a.grantee::regrole::text END)
    FROM pg_proc p CROSS JOIN LATERAL aclexplode(COALESCE(p.proacl, acldefault('f', p.proowner))) a
    WHERE p.oid = '{signature}'::regprocedure AND a.privilege_type = 'EXECUTE'"""


@pytest.mark.asyncio
async def test_no_definer_function_is_executable_by_public(migrator_session):
    rows = await migrator_session.execute(_EXECUTABLE_DEFINER_FUNCTIONS, {"role": "public", "triggers_only": False})
    assert rows.scalars().all() == []


@pytest.mark.asyncio
@pytest.mark.parametrize("role", RUNTIME_ROLES)
async def test_no_definer_trigger_function_is_executable_by_a_runtime_role(migrator_session, role):
    rows = await migrator_session.execute(_EXECUTABLE_DEFINER_FUNCTIONS, {"role": role, "triggers_only": True})
    assert rows.scalars().all() == []


# ---------------------------------------------------------------------------
# The probe: as the runtime role under organization B, attach the function to a temporary table and name organization
# A's rows. Before 0211 the answer is "accepted" for a row that exists in A and a refusal for a guess; after it the
# trigger cannot be created at all, for the real row and the guess alike (SQLSTATE 42501, insufficient privilege).
# ---------------------------------------------------------------------------
async def _sqlstate(session, statements):
    """"accepted" when every statement runs, else the SQLSTATE of the first refusal; the work is rolled back."""
    try:
        async with session.begin_nested() as work:
            try:
                for statement, params in statements:
                    await session.execute(text(statement), params)
            finally:
                await work.rollback()
        return "accepted"
    except Exception as exc:  # noqa: BLE001 - the state code is the answer
        return getattr(getattr(exc, "orig", None), "sqlstate", repr(exc))


async def _become_runtime_role_of(session, organization_id, user_id):
    await session.execute(text("SELECT set_config('app.current_org_id', :o, true)"), {"o": str(organization_id)})
    await session.execute(text("SELECT set_config('app.current_user_id', :u, true)"), {"u": str(user_id)})
    await session.execute(text("SET LOCAL ROLE app_rw"))


def _probe_reserve_ledger(m6_seed, run, user):
    def attempt(run_id):
        return [
            ("CREATE TEMP TABLE acl_probe (LIKE public.reserve_ledger_entry INCLUDING DEFAULTS) ON COMMIT DROP", {}),
            ("CREATE TRIGGER probe BEFORE INSERT ON acl_probe FOR EACH ROW "
             "EXECUTE FUNCTION public.guard_reserve_ledger()", {}),
            # An opening balance for organization A's draft period: accepted only if (A, run) is such a period.
            ("INSERT INTO acl_probe (organization_id, property_id, settlement_run_id, entry_date, component, amount, "
             "reason, created_by) VALUES (:org, :property, :run, '2025-06-01', 'OPENING', 100, 'probe', :user)",
             {"org": str(m6_seed["org_a_id"]), "property": str(m6_seed["prop_a"]), "run": str(run_id),
              "user": str(user)}),
        ]
    return attempt(run), attempt(uuid.uuid4())


def _probe_reserve_payment_evidence(m6_seed, transaction):
    def attempt(transaction_id):
        return [
            ("CREATE TEMP TABLE acl_probe (LIKE public.payment INCLUDING DEFAULTS) ON COMMIT DROP", {}),
            # A draft payout bound to a bank movement: its release passes only if (A, movement) is a new movement.
            ("INSERT INTO acl_probe (id, organization_id, bank_account_id, property_id, direction, amount, value_date, "
             "payment_type, status, bank_transaction_id) VALUES (:id, :org, :account, :property, 'OUT', 10, "
             "'2025-06-01', 'RUECKLAGENENTNAHME', 'draft', :transaction)",
             {"id": str(uuid.uuid4()), "org": str(m6_seed["org_a_id"]), "account": str(m6_seed["acct_a"]),
              "property": str(m6_seed["prop_a"]), "transaction": str(transaction_id)}),
            ("CREATE TRIGGER probe BEFORE UPDATE ON acl_probe FOR EACH ROW "
             "EXECUTE FUNCTION public.guard_reserve_payment_evidence()", {}),
            ("UPDATE acl_probe SET cancelled_at = now()", {}),
        ]
    return attempt(transaction), attempt(uuid.uuid4())


def _probe_sepa_identity(m6_seed, tenant):
    def attempt(tenant_id):
        return [
            ("CREATE TEMP TABLE acl_probe (LIKE public.sepa_mandate INCLUDING DEFAULTS) ON COMMIT DROP", {}),
            ("CREATE TRIGGER probe BEFORE INSERT ON acl_probe FOR EACH ROW "
             "EXECUTE FUNCTION public.sepa_identity_guard()", {}),
            # A mandate of one of organization A's tenants on its property's account: accepted only if it exists.
            ("INSERT INTO acl_probe (organization_id, bank_account_id, tenant_profile_id, creditor_id, reference, "
             "signed_on, sequence_type, debtor_country, source_fingerprint, original_reference) VALUES "
             "(:org, :account, :tenant, 'DE00ZZZ00000000000', 'probe', '2025-06-01', 'RCUR', 'DE', 'probe', 'probe')",
             {"org": str(m6_seed["org_a_id"]), "account": str(m6_seed["acct_a"]), "tenant": str(tenant_id)}),
        ]
    return attempt(tenant), attempt(uuid.uuid4())


@pytest.mark.asyncio
@pytest.mark.parametrize("function", ["guard_reserve_ledger", "guard_reserve_payment_evidence", "sepa_identity_guard"])
async def test_the_runtime_role_cannot_use_a_definer_trigger_function_to_probe_another_organization(
    migrator_session, m6_seed, function,
):
    """As organization B, attaching the function to a temp table must not tell what organization A's rows are."""
    session = migrator_session
    savepoint = await session.begin_nested()
    try:
        # Organization A's rows, written by the owner and read by the function in this transaction.
        run, transaction = uuid.uuid4(), uuid.uuid4()
        await session.execute(text(
            "INSERT INTO settlement_run (id, organization_id, property_id, run_type, period_start, period_end, status, "
            "engine_version, advance_payments_source) VALUES (:id, :org, :property, 'VERMOEGENSBERICHT', "
            "'2025-01-01', '2025-12-31', 'draft', 'test', 'MANUAL')"),
            {"id": str(run), "org": str(m6_seed["org_a_id"]), "property": str(m6_seed["prop_a"])})
        await session.execute(text(
            "INSERT INTO bank_transaction (id, organization_id, bank_account_id, booking_date, value_date, amount, "
            "import_hash, status) VALUES (:id, :org, :account, '2025-06-01', '2025-06-01', 1, :hash, 'NEU')"),
            {"id": str(transaction), "org": str(m6_seed["org_a_id"]), "account": str(m6_seed["acct_a"]),
             "hash": uuid.uuid4().hex})
        user = m6_seed["user_b_admin_id"]
        real, guess = {
            "guard_reserve_ledger": lambda: _probe_reserve_ledger(m6_seed, run, user),
            "guard_reserve_payment_evidence": lambda: _probe_reserve_payment_evidence(m6_seed, transaction),
            "sepa_identity_guard": lambda: _probe_sepa_identity(m6_seed, m6_seed["tenant"]),
        }[function]()
        await _become_runtime_role_of(session, m6_seed["org_b_id"], user)
        # Insufficient privilege (42501) for the real row and for a guess alike: no pass-or-refuse oracle.
        assert [await _sqlstate(session, real), await _sqlstate(session, guess)] == ["42501", "42501"]
    finally:
        await savepoint.rollback()


@pytest.mark.asyncio
@pytest.mark.parametrize("function", ["guard_reserve_ledger", "guard_reserve_payment_evidence", "sepa_identity_guard"])
async def test_revision_0211_revokes_execute_and_its_downgrade_restores_the_previous_acl(migrator_session, function):
    migration = importlib.import_module(REVISION)
    session = migrator_session
    signature = f"public.{function}()"
    executors = text(_EXECUTORS.format(signature=signature))
    savepoint = await session.begin_nested()
    try:
        assert sorted((await session.execute(executors)).scalar_one()) == ["app_migrator"]
        await session.run_sync(lambda sync: _run(migration.downgrade, sync))
        previous = sorted((await session.execute(executors)).scalar_one())
        # 0149 left the default ACL (EXECUTE for PUBLIC); 0133 granted the SEPA guard to the runtime role by name.
        assert previous == (["app_migrator", "app_rw"] if function == "sepa_identity_guard" else ["PUBLIC", "app_migrator"])
        await session.run_sync(lambda sync: _run(migration.upgrade, sync))
        assert sorted((await session.execute(executors)).scalar_one()) == ["app_migrator"]
    finally:
        await savepoint.rollback()


def _run(step, sync_session):
    """Run a revision's upgrade() or downgrade() on the session's connection."""
    from alembic.migration import MigrationContext
    from alembic.operations import Operations

    with Operations.context(MigrationContext.configure(sync_session.connection())):
        step()


@pytest.mark.asyncio
async def test_the_triggers_still_fire_for_the_runtime_role_without_execute(migrator_session, m6_seed):
    """A trigger fires without the caller's EXECUTE right: the guards keep refusing as `app_rw`."""
    session = migrator_session
    savepoint = await session.begin_nested()
    try:
        user = m6_seed["user_a_admin_id"]
        await _become_runtime_role_of(session, m6_seed["org_a_id"], user)
        assert not (await session.execute(text(
            "SELECT bool_or(has_function_privilege('app_rw', p.oid, 'EXECUTE')) FROM pg_proc p "
            "WHERE p.proname IN ('guard_reserve_ledger', 'guard_reserve_payment_evidence', 'sepa_identity_guard')"
        ))).scalar_one()
        # A reserve entry for a period that does not exist is refused by guard_reserve_ledger on the real table.
        refused = await _sqlstate(session, [(
            "INSERT INTO reserve_ledger_entry (organization_id, property_id, settlement_run_id, entry_date, component, "
            "amount, reason, created_by) VALUES (:org, :property, :run, '2025-06-01', 'OPENING', 100, 'probe', :user)",
            {"org": str(m6_seed["org_a_id"]), "property": str(m6_seed["prop_a"]), "run": str(uuid.uuid4()),
             "user": str(user)})])
        assert refused == "23514"
    finally:
        await savepoint.rollback()


# ---------------------------------------------------------------------------
# The allow-list (issue #972): a runtime role executes exactly the listed definer functions, and each line names a
# caller that exists and a known binding.
# ---------------------------------------------------------------------------
def _allowed(role):
    holders = {"app_rw", "app_worker"} if role == "app_worker" else {role}
    return sorted(signature for signature, (roles, _, _) in DEFINER_ALLOW_LIST.items() if holders & set(roles.split()))


@pytest.mark.asyncio
@pytest.mark.parametrize("role", RUNTIME_ROLES)
async def test_a_runtime_role_executes_exactly_the_definer_functions_of_the_allow_list(migrator_session, role):
    executable = (await migrator_session.execute(
        _EXECUTABLE_DEFINER_FUNCTIONS, {"role": role, "triggers_only": False})).scalars().all()
    allowed = _allowed(role)
    assert {"executable without an allow-list line": sorted(set(executable) - set(allowed)),
            "listed but not executable": sorted(set(allowed) - set(executable))} == {
        "executable without an allow-list line": [], "listed but not executable": []}


# What the callers of the allow-list are checked against, overloads told apart. A policy: the exact functions the
# catalog records for its expression, and what the invoker functions among them call (they run with the caller's
# rights and need its EXECUTE; a definer function's own calls run with its owner's rights). A file: a call in the
# file's code, never a comment or a docstring, whose argument count the overload accepts.
_FUNCTIONS = text("""
    SELECT p.proname, p.oid::regprocedure::text, p.pronargs - p.pronargdefaults, p.pronargs, p.prosecdef, p.prosrc
    FROM pg_proc p WHERE p.pronamespace = 'public'::regnamespace""")
_POLICY_CALLS = text("""
    SELECT c.relname || '.' || pol.polname, d.refobjid::regprocedure::text
    FROM pg_depend d JOIN pg_policy pol ON d.classid = 'pg_policy'::regclass AND d.objid = pol.oid
         JOIN pg_class c ON c.oid = pol.polrelid
    WHERE d.refclassid = 'pg_proc'::regclass AND c.relnamespace = 'public'::regnamespace""")


def _argument_count(sql, position):
    """The number of arguments of the call whose `(` ends just before `position`; None when the text ends first or a
    placeholder (NUL) stands for arguments the code builds elsewhere."""
    depth, commas, seen, quote, built = 1, 0, False, None, False
    while position < len(sql):
        character = sql[position]
        if quote:
            if character == quote and sql[position + 1:position + 2] == quote:
                position += 1  # a doubled quote stays inside the literal
            elif character == quote:
                quote = None
        elif character in "'\"":
            quote, seen = character, True
        elif character in "([{":
            depth, seen = depth + 1, True
        elif character in ")]}":
            depth -= 1
            if depth == 0:
                return None if built else commas + 1 if seen else 0
        elif character == "," and depth == 1:
            commas += 1
        elif not character.isspace():
            seen, built = True, built or character == "\0"
        position += 1
    return None


def _text_of(node):
    """The text a string expression spells: literals as they are, a `+` chain and an f-string joined, anything else as
    one NUL character."""
    if isinstance(node, ast.Constant) and isinstance(node.value, str):
        return node.value
    if isinstance(node, ast.JoinedStr):
        return "".join(map(_text_of, node.values))
    if isinstance(node, ast.BinOp) and isinstance(node.op, ast.Add):
        return _text_of(node.left) + _text_of(node.right)
    return "\0"


@functools.lru_cache(maxsize=None)
def _code_of(path):
    """What a Python file calls: its string literals that are not docstrings, its f-strings and `+` chains of strings
    (as `_text_of` spells them), and its `func.name(...)` calls as (name, argument count)."""
    tree = ast.parse(path.read_text(encoding="utf-8"))
    skipped, strings, func_calls = set(), [], []
    for node in ast.walk(tree):
        if isinstance(node, (ast.Module, ast.ClassDef, ast.FunctionDef, ast.AsyncFunctionDef)) and node.body:
            first = node.body[0]
            if isinstance(first, ast.Expr) and isinstance(first.value, ast.Constant):
                skipped.add(id(first.value))
        elif isinstance(node, ast.JoinedStr):
            skipped.update(id(part) for part in node.values)
    for node in ast.walk(tree):
        if id(node) in skipped:
            continue
        if isinstance(node, (ast.Constant, ast.JoinedStr, ast.BinOp)) and "\0" != (spelled := _text_of(node)):
            strings.append(spelled)
        elif (isinstance(node, ast.Call) and isinstance(node.func, ast.Attribute)
              and isinstance(node.func.value, ast.Name) and node.func.value.id == "func"):
            starred = any(isinstance(argument, ast.Starred) for argument in node.args)
            func_calls.append((node.func.attr, None if starred else len(node.args)))
    return tuple(strings), tuple(func_calls)


def _file_calls(path, name):
    """The argument counts (None: not visible in the code) of the calls of `name` in a file: `func.name(...)`, an SQL
    string `name(...)`, a statement that spells the name in a literal and calls it through a placeholder."""
    strings, func_calls = _code_of(path)
    counts = [count for called, count in func_calls if called == name]
    for sql in strings:
        counts += [_argument_count(sql, call.end()) for call in re.finditer(rf"\b{name}\s*\(", sql)]
        if name in strings:
            counts += [_argument_count(sql, call.end()) for call in re.finditer(r"\0\s*\(", sql)]
    return counts


def _reached(counts, overloads):
    """The overloads (signature, fewest, most arguments) that calls with these argument counts resolve to: the one with
    exactly that many parameters, else any whose defaults let the call leave the rest out; a count that is not visible
    (a statement put together from pieces) is attributed only when the name has one overload."""
    reached = set()
    for count in counts:
        if count is None:
            reached.update(signature for signature, _, _ in overloads if len(overloads) == 1)
        else:
            exact = [signature for signature, _, most in overloads if most == count]
            reached.update(exact or [signature for signature, least, most in overloads if least <= count <= most])
    return reached


def _policy_executes(policy, policy_calls, functions):
    """The signatures whose EXECUTE evaluating a policy needs."""
    by_name = {}
    for signature, (name, least, most, _, _) in functions.items():
        by_name.setdefault(name, []).append((signature, least, most))
    names = re.compile(rf"\b({'|'.join(sorted(by_name, key=len, reverse=True))})\s*\(")
    needed, pending = set(), list(policy_calls.get(policy, ()))
    while pending:
        signature = pending.pop()
        if signature in needed:
            continue
        needed.add(signature)
        definer, body = functions[signature][3:]
        if not definer:
            body = re.sub(r"--[^\n]*", "", body)
            for call in names.finditer(body):
                pending += _reached([_argument_count(body, call.end())], by_name[call.group(1)])
    return needed


@pytest.mark.asyncio
async def test_each_allow_list_line_names_its_caller_and_binding(migrator_session):
    functions = {signature: (name, least, most, definer, body) for name, signature, least, most, definer, body in
                 (await migrator_session.execute(_FUNCTIONS)).all()}
    policy_calls = {}
    for policy, signature in (await migrator_session.execute(_POLICY_CALLS)).all():
        policy_calls.setdefault(policy, []).append(signature)
    wrong = []
    for signature, (roles, caller, binding) in DEFINER_ALLOW_LIST.items():
        name = signature.split("(")[0]
        overloads = [(sig, least, most) for sig, (other, least, most, _, _) in functions.items() if other == name]
        if not set(roles.split()) <= set(RUNTIME_ROLES) or binding not in BINDINGS:
            wrong.append((signature, roles, binding))
        elif binding == "administrator" and not all(
                part in (functions[signature][4] if signature in functions else "") for part in ADMINISTRATOR_GUARD):
            wrong.append((signature, "its body does not refuse everyone but the current administrator"))
        elif caller.startswith("policy "):
            if signature not in _policy_executes(caller.removeprefix("policy "), policy_calls, functions):
                wrong.append((signature, caller))
        elif any(not (APP / file).is_file() or signature not in _reached(_file_calls(APP / file, name), overloads)
                 for file in caller.split()):
            wrong.append((signature, caller))
    assert not wrong, "allow-list lines whose caller or binding does not hold:\n" + "\n".join(map(str, wrong))


@pytest.mark.no_db
def test_the_caller_check_tells_overloads_apart_and_ignores_comments_and_docstrings(tmp_path):
    caller = tmp_path / "caller.py"
    caller.write_text(
        '"""A docstring that mentions f(a, b, c)."""\n'
        "# f(a, b, c, d, e, f, g) in a comment\n"
        "ONE = \"SELECT f(:a, CAST(:b AS uuid[]), 'x,y', (SELECT 1))\"\n"
        "TWO = 'SELECT f(' + built + ')'\n"
        "THREE = func.g(1, 2)\n"
        "NAME = 'f'\n"
        "FOUR = f'SELECT {NAME}(:a)'\n")
    assert set(_file_calls(caller, "f")) == {1, 4, None}  # not the docstring's three nor the comment's seven
    assert _file_calls(caller, "g") == [2]
    assert _file_calls(caller, "h") == []
    short, long = ("f(uuid,uuid,text)", 3, 3), ("f(uuid,uuid,text,uuid,uuid,uuid)", 5, 6)
    assert _reached([3], [short, long]) == {short[0]}
    assert _reached([5, 6], [short, long]) == {long[0]}
    assert _reached([4], [short, long]) == set()  # no overload takes four arguments
    assert _reached([None], [short, long]) == set()  # a count that is not visible decides nothing between overloads
    assert _reached([None], [short]) == {short[0]}


def _revoked():
    return importlib.import_module(ALLOW_LIST_REVISION).REVOKED


def _call(signature, real, m6_seed, email):
    """A call of the function with organization A's ids (or with guesses), its arguments cast to their types."""
    name, arguments = re.fullmatch(r"public\.(\w+)\((.*)\)", signature).groups()
    values, ids = [], iter([m6_seed["org_a_id"], m6_seed["prop_a"], m6_seed["acct_a"], m6_seed["user_a_admin_id"]])
    for kind in arguments.split(","):
        if kind == "uuid":
            values.append(str(next(ids)) if real else str(uuid.uuid4()))
        elif kind == "text":
            values.append(email if real else f"{uuid.uuid4().hex}@example.invalid")
        else:
            assert kind == "boolean", signature
            values.append(False)
    placeholders = ",".join(f"CAST(:a{i} AS {kind})" for i, kind in enumerate(arguments.split(",")))
    return [(f"SELECT public.{name}({placeholders})", {f"a{i}": value for i, value in enumerate(values)})]


@pytest.mark.asyncio
@pytest.mark.parametrize("index", range(13))
async def test_the_runtime_role_cannot_call_a_revoked_definer_function_for_another_organization(
    migrator_session, m6_seed, index,
):
    """As organization B, a function 0237 revoked answers 42501 for organization A's real ids and for guesses alike."""
    signature = _revoked()[index]
    session = migrator_session
    savepoint = await session.begin_nested()
    try:
        email = (await session.execute(text('SELECT email FROM "user" WHERE id = :id'),
                                       {"id": str(m6_seed["user_a_admin_id"])})).scalar_one()
        await _become_runtime_role_of(session, m6_seed["org_b_id"], m6_seed["user_b_admin_id"])
        real, guess = _call(signature, True, m6_seed, email), _call(signature, False, m6_seed, email)
        assert [await _sqlstate(session, real), await _sqlstate(session, guess)] == ["42501", "42501"]
    finally:
        await savepoint.rollback()


@pytest.mark.asyncio
async def test_revision_0237_revokes_execute_and_its_downgrade_restores_the_grants(migrator_session):
    migration = importlib.import_module(ALLOW_LIST_REVISION)
    session = migrator_session

    async def executors():
        return {signature: sorted((await session.execute(text(_EXECUTORS.format(signature=signature)))).scalar_one())
                for signature in migration.REVOKED}

    savepoint = await session.begin_nested()
    try:
        assert len(migration.REVOKED) == 13
        assert await executors() == {signature: ["app_migrator"] for signature in migration.REVOKED}
        await session.run_sync(lambda sync: _run(migration.downgrade, sync))
        # Each one had been granted to app_rw by name (0027, 0039, 0041, 0056, 0093, 0127, 0147, 0182, 0230) and to no one else.
        assert await executors() == {signature: ["app_migrator", "app_rw"] for signature in migration.REVOKED}
        await session.run_sync(lambda sync: _run(migration.upgrade, sync))
        assert await executors() == {signature: ["app_migrator"] for signature in migration.REVOKED}
    finally:
        await savepoint.rollback()


@pytest.mark.asyncio
async def test_visual_extract_content_refuses_foreign_and_unknown_artifacts_equally(
    migrator_session, app_rw_session, scope_seed, store, seed_data,
):
    # Confirm the patch is installed before exercising runtime denials.
    definition = await migrator_session.scalar(text(
        "SELECT pg_get_functiondef('public.visual_extract_content(uuid,uuid)'::regprocedure)"
    ))
    lookup = definition.index("SELECT * INTO artifact FROM public.visual_extract_artifact")
    role_check = definition.find("IF session_user <> 'app_rw' THEN")
    organization_check = definition.find("PERFORM public.lock_intake(org);")
    assert 0 <= role_check < organization_check < lookup

    ids = await fixture(migrator_session, scope_seed)
    async with client(ids) as api:
        _, _, first, _, body = await basis(api, ids)
        reply = await api.post('/api/logical-documents/' + first['id'] + '/visual-extracts', json=body,
                               headers={'Idempotency-Key': str(uuid.uuid4())})
        assert reply.status_code == 201, reply.text

    artifact = uuid.UUID(reply.json()['id'])
    unknown = uuid.uuid4()
    session = app_rw_session
    await session.execute(text("SELECT set_config('app.current_org_id', :org, true), "
                               "set_config('app.current_user_id', :actor, true)"),
                          {'org': str(seed_data['org_b_id']), 'actor': str(seed_data['user_b_admin_id'])})
    read_content = text('SELECT public.visual_extract_content(:org,:target)')
    for org, message in ((ids['org'], 'Intake organization required'),
                         (seed_data['org_b_id'], 'Visual extract inaccessible')):
        for target in (artifact, unknown):
            with pytest.raises(DBAPIError) as error:
                async with session.begin_nested():
                    await session.execute(read_content, {'org': org, 'target': target})
            assert (error.value.orig.sqlstate, error.value.orig.__cause__.message) == ('42501', message)


# ---------------------------------------------------------------------------
# The sign-in address lookup (issue #1362). `signup_email_registered(text)` (0144) answers for any address whether it is
# the sign-in address of a user of any organization, with row security off. Revision 0183 granted it to `app_rw` for two
# runtime callers, and `app_worker` inherits the grant: any runtime role could ask it for any address outside the
# invitation form's throttle (#940) and outside an import. A runtime role has no EXECUTE on it any more; the two runtime
# callers ask `signin_address_taken(uuid,text)`, which answers only the current administrator of the organization it is
# called for, and refuses everyone else with the same SQLSTATE for every address.
# ---------------------------------------------------------------------------
ADMINISTRATOR_REQUIRED = "Current administrator required"  # the one message of the function's refusal


async def _answer(session, role, context, statement, params):
    """What `role` gets from one statement with the session settings `context` (organization, user; None: none): the
    value, or the refusal as (SQLSTATE, message); the work is rolled back."""
    try:
        async with session.begin_nested() as work:
            try:
                if context is not None:
                    await session.execute(text("SELECT set_config('app.current_org_id', :o, true), "
                                               "set_config('app.current_user_id', :u, true)"),
                                          {"o": str(context[0]), "u": str(context[1])})
                if role is not None:
                    await session.execute(text(f"SET LOCAL ROLE {role}"))
                return (await session.execute(text(statement), params)).scalar_one()
            finally:
                await work.rollback()
    except Exception as exc:  # noqa: BLE001 - the state code and the message are the answer
        refusal = getattr(exc, "orig", None)
        return getattr(refusal, "sqlstate", repr(exc)), getattr(getattr(refusal, "__cause__", None), "message", None)


async def _addresses(session, seed):
    """Two reserved synthetic addresses (organization A's and B's administrator) and one nobody holds."""
    emails = {user: (await session.execute(text('SELECT email FROM "user" WHERE id = :id'), {"id": str(user)})).scalar_one()
              for user in (seed["user_a_admin_id"], seed["user_b_admin_id"])}
    return emails[seed["user_a_admin_id"]], emails[seed["user_b_admin_id"]], f"{uuid.uuid4().hex}@example.invalid"


@pytest.mark.asyncio
@pytest.mark.parametrize("role", RUNTIME_ROLES)
@pytest.mark.parametrize("session_of", ["administrator of organization B", "no organization"])
async def test_a_runtime_role_cannot_ask_the_registration_lookup_for_any_address(migrator_session, m6_seed, role, session_of):
    """`app_rw`, `app_worker` (which inherits `app_rw`'s grants) and `app_review` get SQLSTATE 42501 for an address of
    organization A, one of the own organization and one nobody holds, and the same message for all three, so that the
    refusal says nothing about any."""
    reserved_a, reserved_b, unregistered = await _addresses(migrator_session, m6_seed)
    context = (m6_seed["org_b_id"], m6_seed["user_b_admin_id"]) if session_of != "no organization" else None
    lookup = "SELECT public.signup_email_registered(:address)"
    answers = [await _answer(migrator_session, role, context, lookup, {"address": address})
               for address in (reserved_a, reserved_b, unregistered)]
    assert answers[0][0] == "42501" and answers == [answers[0]] * 3


@pytest.mark.asyncio
async def test_the_administrators_lookup_answers_only_the_current_administrator_of_the_organization_it_is_called_for(
    migrator_session, app_rw_session, m6_seed,
):
    """Organization B's administrator gets what the invitation form already says (a taken address of any organization is
    taken, a free one is not); every other caller, also a runtime role under the wrong settings, gets 42501 for a reserved
    and a free address alike."""
    reserved_a, reserved_b, unregistered = await _addresses(migrator_session, m6_seed)
    org_a, org_b = str(m6_seed["org_a_id"]), str(m6_seed["org_b_id"])
    admin_b, clerk_a = (org_b, m6_seed["user_b_admin_id"]), (org_a, m6_seed["user_a_clerk_id"])
    lookup = "SELECT public.signin_address_taken(CAST(:org AS uuid), :address)"

    async def ask(session, role, context, org, address):
        return await _answer(session, role, context, lookup, {"org": org, "address": address})

    assert [await ask(app_rw_session, None, admin_b, org_b, address)
            for address in (reserved_a, reserved_b, unregistered)] == [True, True, False]
    refused = {
        "B's administrator, for organization A": (app_rw_session, None, admin_b, org_a),
        "a clerk of A, for organization A": (app_rw_session, None, clerk_a, org_a),
        "no session settings": (app_rw_session, None, None, org_b),
        # A session that is not `app_rw`'s own (here the migrator under SET ROLE) is refused whatever it sets.
        "another session user acting as app_rw": (migrator_session, "app_rw", admin_b, org_b),
        "app_review": (migrator_session, "app_review", admin_b, org_b),
    }
    for caller, (session, role, context, org) in refused.items():
        # `app_review` has no EXECUTE on the function; every other caller reaches its body and gets its one message.
        refusal = ("42501", "permission denied for function signin_address_taken" if role == "app_review"
                   else ADMINISTRATOR_REQUIRED)
        assert [await ask(session, role, context, org, address)
                for address in (reserved_a, unregistered)] == [refusal, refusal], caller


@pytest.mark.asyncio
@pytest.mark.parametrize("login", ["app_worker", "app_review"])
async def test_a_worker_or_review_connection_is_refused_by_the_administrators_lookup_whatever_it_sets(
    migrator_session, m6_seed, login,
):
    """A real `app_worker` connection (its `session_user` is not `app_rw`, though it inherits the grant) and a real
    `app_review` connection (which has no grant) get SQLSTATE 42501 under organization B's administrator for
    organization B, with the same answer for a reserved address of A, one of B and one nobody holds."""
    from sqlalchemy.engine import make_url
    from sqlalchemy.ext.asyncio import AsyncSession, async_sessionmaker, create_async_engine
    from tests.conftest import APP_RW_URL

    password = {"app_worker": "worker_secret", "app_review": "review_secret"}[login]
    reserved_a, reserved_b, unregistered = await _addresses(migrator_session, m6_seed)
    org_b, admin_b = str(m6_seed["org_b_id"]), (m6_seed["org_b_id"], m6_seed["user_b_admin_id"])
    lookup = "SELECT public.signin_address_taken(CAST(:org AS uuid), :address)"
    engine = create_async_engine(make_url(APP_RW_URL).set(username=login, password=password))
    try:
        async with async_sessionmaker(engine, class_=AsyncSession)() as session:
            async with session.begin():
                answers = [await _answer(session, None, admin_b, lookup, {"org": org_b, "address": address})
                           for address in (reserved_a, reserved_b, unregistered)]
    finally:
        await engine.dispose()
    assert answers[0][0] == "42501" and answers == [answers[0]] * 3
    assert answers[0][1] == ("permission denied for function signin_address_taken" if login == "app_review"
                             else ADMINISTRATOR_REQUIRED)

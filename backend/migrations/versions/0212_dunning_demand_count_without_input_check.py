"""The count of earlier demands of a lease does not depend on whether the inputs of its property are classified (issue #755).

``lease_item_demand_count(org, lease, item_vars)`` (0203) is the number of issued, not cancelled notices of the lease, in
every accounting scope, that already demanded the most often demanded of the items. It returned 0 whenever
``payment_computation_context_valid`` (0036) refused the lease, and that function refuses as soon as one bank account,
payment, cost entry, settlement run or plan of the lease's property has no accounting scope. Creating a draft refuses that
state before it counts (``SCOPE_ACCOUNT_UNCLASSIFIED`` and its siblings), but issuing a draft does not, and since the issue
of a draft counts again (#755) the 0 was read as "nobody demanded these items before": a stale draft of a tenant's
accounting scope was issued at level 1 without its fee, and a correct level-2 draft was refused with a wrong sentence.

The count reads issued notices, not money, so it has nothing to do with the classification of the property's inputs. This
revision replaces the function and removes that one condition. What stays: the caller's organization (the argument must
be the organization of the session, otherwise 0), an ``item_vars`` that is a JSON array (otherwise 0), the match of an item
(``DunningNoticeRepository._DEMANDED_ITEM``), each notice counted once, and the number as the only answer, so a notice id,
scope, date or text still cannot be read through it. As the runtime role under organization B the function answers 0 for
organization A's lease ids: the notices it reads are those of the argument organization, which is the session's. What goes
with the condition is the second admission of 0203 (the caller's live ``read`` grant for the selected scope, a lease the
selected scope covers, an unscoped session only for a property without scopes): the two callers that pass a lease and a
scope, creating a draft and issuing one (``DunningService``), enter the scope and refuse a caller without a grant or a
lease outside it before they ask, and they hold the organization's ``financial-inputs`` lock (``lock_inputs``) themselves,
which the context function took and this function no longer takes.

Signature, language, ``VOLATILE``, definer rights, ``search_path`` and ``row_security`` are those of 0203, and so are the
grants: ``CREATE OR REPLACE`` keeps owner and ACL, and the revoke from PUBLIC and the grant to ``app_rw`` are repeated.
No row is read or rewritten by the migration and no data can be lost. ``downgrade()`` replaces the function with the body
of 0203 again: the count of a state with an unclassified input is then 0 once more.

Revision ID: 0212
Revises: 0211
Create Date: 2026-11-29
"""
from typing import Sequence, Union

from alembic import op

revision: str = "0212"
down_revision: Union[str, None] = "0211"
branch_labels: Union[str, Sequence[str], None] = None
depends_on: Union[str, Sequence[str], None] = None


def upgrade() -> None:
    op.execute("""
    CREATE OR REPLACE FUNCTION lease_item_demand_count(org uuid,lease uuid,item_vars jsonb) RETURNS integer
      LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp SET row_security=off AS $$
    DECLARE highest integer;
    BEGIN
      IF org IS DISTINCT FROM NULLIF(current_setting('app.current_org_id',true),'')::uuid
        OR jsonb_typeof(item_vars) IS DISTINCT FROM 'array' THEN
        RETURN 0;
      END IF;
      WITH notices AS MATERIALIZED (
        SELECT n.included_items FROM public.dunning_scope_context c
          JOIN public.dunning_notice n ON n.organization_id=c.organization_id AND n.id=c.dunning_notice_id
          WHERE c.organization_id=org AND c.lease_agreement_id=lease AND n.status='issued' AND n.cancelled_at IS NULL)
      SELECT COALESCE(max(per_item.demanded),0)::integer INTO highest FROM (
        SELECT count(*) FILTER (WHERE jsonb_path_exists(notices.included_items,
            '$[*] ? (@.period_year == $period_year && @.period_month == $period_month && (@.payment_type == $payment_type || (@.payment_type == $joint_advance && @.combined_advance == true)) && ($due_date == null || !exists(@.due_date) || @.due_date == $due_date))'::jsonpath,
            item.vars)) AS demanded
        FROM jsonb_array_elements(item_vars) WITH ORDINALITY AS item(vars,ordinal) CROSS JOIN notices
        GROUP BY item.ordinal) per_item;
      RETURN highest;
    END $$;
    REVOKE ALL ON FUNCTION lease_item_demand_count(uuid,uuid,jsonb) FROM PUBLIC;
    GRANT EXECUTE ON FUNCTION lease_item_demand_count(uuid,uuid,jsonb) TO app_rw;
    """)


def downgrade() -> None:
    op.execute("""
    CREATE OR REPLACE FUNCTION lease_item_demand_count(org uuid,lease uuid,item_vars jsonb) RETURNS integer
      LANGUAGE plpgsql VOLATILE SECURITY DEFINER SET search_path=pg_catalog,pg_temp SET row_security=off AS $$
    DECLARE highest integer;
    BEGIN
      IF org IS DISTINCT FROM NULLIF(current_setting('app.current_org_id',true),'')::uuid
        OR jsonb_typeof(item_vars) IS DISTINCT FROM 'array'
        OR NOT public.payment_computation_context_valid(org,lease,NULL) THEN
        RETURN 0;
      END IF;
      WITH notices AS MATERIALIZED (
        SELECT n.included_items FROM public.dunning_scope_context c
          JOIN public.dunning_notice n ON n.organization_id=c.organization_id AND n.id=c.dunning_notice_id
          WHERE c.organization_id=org AND c.lease_agreement_id=lease AND n.status='issued' AND n.cancelled_at IS NULL)
      SELECT COALESCE(max(per_item.demanded),0)::integer INTO highest FROM (
        SELECT count(*) FILTER (WHERE jsonb_path_exists(notices.included_items,
            '$[*] ? (@.period_year == $period_year && @.period_month == $period_month && (@.payment_type == $payment_type || (@.payment_type == $joint_advance && @.combined_advance == true)) && ($due_date == null || !exists(@.due_date) || @.due_date == $due_date))'::jsonpath,
            item.vars)) AS demanded
        FROM jsonb_array_elements(item_vars) WITH ORDINALITY AS item(vars,ordinal) CROSS JOIN notices
        GROUP BY item.ordinal) per_item;
      RETURN highest;
    END $$;
    REVOKE ALL ON FUNCTION lease_item_demand_count(uuid,uuid,jsonb) FROM PUBLIC;
    GRANT EXECUTE ON FUNCTION lease_item_demand_count(uuid,uuid,jsonb) TO app_rw;
    """)

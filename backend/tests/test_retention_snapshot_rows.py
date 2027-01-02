"""Issue #1451: finalized statements keep the live rows their frozen IDs name."""
from datetime import date, datetime, timezone
from importlib import import_module
import json
from types import SimpleNamespace
import uuid

import pytest
from sqlalchemy import text

from app.api.weg_settlements import _named_payments, _run_out
from app.models.settlement_run import SettlementRun
from app.repositories.settlement_repo import SettlementLineRepository
from app.services.organization_deletion_service import run_deletion
from app.services.settlement_service import SettlementService
from app.services.weg_jahresabrechnung_pdf import render_weg_jahresabrechnung_pdf
from tests.test_organization_deletion import (
    isolate_erasure_decisions as isolate_erasure_decisions, reserve_erasure_db as reserve_erasure_db,
    rent_world as rent_world,
)
from tests.test_organization_export import export_store as export_store
from tests.test_rent_changes import api_client, rent_db as rent_db, rent_world as base_rent_world  # noqa: F401
from tests.test_retention_edges_follow_reader import add_owner, add_receipt, add_statement, new_actor, new_organization, new_property
from tests.test_retention_plan_cost import definition, migrator, plan, renamed
from tests.test_weg_dunning_fee import pdf_text
from tests.test_weg_late_booking_lines import payload_of


def end(year):
    return date(year + 8, 12, 31)


def account(connection, org, prop):
    return connection.scalar(text("""INSERT INTO bank_account(organization_id,property_id,account_type)
        VALUES (:org,:prop,'LAUFEND') RETURNING id"""), {"org": org, "prop": prop})


def weg(connection, org):
    prop = new_property(connection, org, "Snapshot rows")
    owner = add_owner(connection, org, prop, start=date(2018, 1, 1), label="Snapshot owner")
    return {**owner, "bank": account(connection, org, prop)}


def payment(connection, owner, valued, booked, *, outgoing=False, original=None, bank_line=None, run=None):
    day = date.fromisoformat(valued)
    params = {**owner, "id": uuid.uuid4(), "valued": day, "booked": datetime.fromisoformat(booked + "T12:00:00+02:00"),
              "direction": "OUT" if outgoing else "IN", "original": original, "run": run,
              "bank_line": bank_line, "kind": "NACHZAHLUNG" if run else "HAUSGELD_VORSCHUSS",
              "until": end(max(day.year, date.fromisoformat(booked).year) if original else day.year)}
    connection.execute(text("""INSERT INTO payment(id,organization_id,bank_account_id,property_id,unit_id,owner_profile_id,
        direction,amount,value_date,payment_type,settlement_run_id,status,booked_at,created_at,retention_until,reverses_id,bank_transaction_id)
        VALUES (:id,:org,:bank,:property,:unit,:owner,:direction,600,:valued,:kind,:run,'booked',CAST(:booked AS timestamptz),
        CAST(:booked AS timestamptz),:until,:original,:bank_line)"""), params)
    if original:
        connection.execute(text("UPDATE payment SET reversed_by_id=:id WHERE id=:original"), params)
    return params['id']


def movement(owner, movement_id, role, cash, **edges):
    return {"movement_id": str(movement_id), "owner_profile_id": str(owner['owner']), "type": "HAUSGELD_VORSCHUSS",
            "unit_id": str(owner['unit']), "role": role, "cash": cash, "paid": cash, "levy": "0.00", "out": "0.00", **edges}


def statement(connection, owner, year, entries=(), *, content=False):
    payload = payload_of(str(owner['owner']), record=entries)
    payload['period'] = {"start": f"{year}-01-01", "end": f"{year}-12-31"}
    payload['display_names'] = {"schema_version": 1, "values": {}}
    if content:
        payload['result']['units'] = [{"unit_id": str(owner['unit']), "abrechnungsspitze": "100.00"}]
    made = date(year + 1, 3, 15)
    run = add_statement(connection, owner['org'], owner['property'], year, payload=payload)
    stamp = datetime.fromisoformat(made.isoformat() + "T12:00:00+01:00")
    connection.execute(text("""INSERT INTO settlement_line(organization_id,settlement_run_id,line_type,label,amount,
        sort_order,created_at,addressee_owner_profile_id)
        VALUES (:org,:run,'OWNER_COST_TOTAL','Owner costs',7200,2,CAST(:made AS timestamptz),:owner)"""),
        {**owner, "run": run, "made": stamp})
    if content:
        ids = {**owner, "run": run, "meeting": uuid.uuid4(), "resolution": uuid.uuid4(), "made": made, "stamp": stamp}
        connection.execute(text("""INSERT INTO owners_meeting(id,organization_id,property_id,meeting_date,location,meeting_type,status,created_at)
            VALUES (:meeting,:org,:property,:made,'Room','ORDENTLICH','HELD',:stamp)"""), ids)
        connection.execute(text("""INSERT INTO resolution(id,organization_id,meeting_id,wording,votes_yes,votes_no,votes_abstain,result,created_at)
            VALUES (:resolution,:org,:meeting,'Approved',1,0,0,'ANGENOMMEN',:stamp)"""), ids)
        connection.execute(text("SELECT set_config('app.current_org_id',:org,true)"), {"org": str(owner['org'])})
        connection.execute(text("""INSERT INTO settlement_run_resolution(settlement_run_id,organization_id,resolution_id)
            VALUES (:run,:org,:resolution)"""), ids)
        connection.execute(text("""INSERT INTO settlement_run_recipient(settlement_run_id,organization_id,unit_id,owner_profile_id,owner_name,amount)
            VALUES (:run,:org,:unit,:owner,'Snapshot owner',100)"""), ids)
        add_receipt(connection, owner['org'], new_actor(connection, owner['org']), run, owner['property'], stamp)
    return run


def takeback_case(connection, org, *, refund=False, raised=False, content=True):
    owner = weg(connection, org)
    valued, booked = ("2023-09-05", "2024-07-15") if refund else ("2023-11-10", "2024-06-20")
    bank_line = connection.scalar(text("""INSERT INTO bank_transaction(organization_id,bank_account_id,booking_date,value_date,amount,
        import_hash,status) VALUES (:org,:bank,:day,:day,:amount,md5(:hash),'ZUGEORDNET') RETURNING id"""),
        {**owner, "day": date.fromisoformat(valued), "amount": -600 if refund else 600, "hash": str(uuid.uuid4())})
    original = payment(connection, owner, valued, valued, outgoing=refund, bank_line=bank_line)
    earlier = statement(connection, owner, 2023, [movement(owner, original, 'received', '-600.00' if refund else '600.00')], content=content)
    storno = payment(connection, owner, valued, booked, outgoing=not refund, original=original)
    edge = {'charged_by' if refund else 'credited_by': [str(earlier)]}
    reader = statement(connection, owner, 2024, [movement(owner, storno, 'taken_back', '600.00' if refund else '-600.00', **edge)])
    if raised:
        payment(connection, owner, "2026-01-10", "2026-01-10", run=reader)
    return SimpleNamespace(owner=owner, reader=reader, earlier=earlier, original=original, storno=storno, bank_line=bank_line)


def late_case(connection, org, *, refund=False, role='carried', chain=False):
    owner = weg(connection, org)
    entries = []
    earliest = None
    if chain:
        earliest = statement(connection, owner, 2022)
        old = payment(connection, owner, "2022-12-20", "2023-04-05")
        entries.append(movement(owner, old, 'carried', '600.00', closed_by=str(earliest)))
    earlier = statement(connection, owner, 2023, entries)
    late = payment(connection, owner, "2023-12-20", "2024-04-05", outgoing=refund)
    reader = statement(connection, owner, 2024, [movement(owner, late, role, '-600.00' if refund else '600.00', closed_by=str(earlier))])
    return SimpleNamespace(owner=owner, reader=reader, earlier=earlier, late=late, earliest=earliest)


def vacancy_case(connection, org):
    prop = connection.scalar(text("""INSERT INTO property(organization_id,name,management_type)
        VALUES (:org,'Vacancy snapshot','MIET') RETURNING id"""), {"org": org})
    bank = account(connection, org, prop)
    people = []
    for number in ('1', '2'):
        params = {"org": org, "prop": prop, "unit": uuid.uuid4(), "person": uuid.uuid4(), "tenant": uuid.uuid4(),
                  "lease": uuid.uuid4(), "number": number, "until": date(2024, 1, 1) if number == '2' else None}
        connection.execute(text("""INSERT INTO unit(id,organization_id,property_id,number,usage_type,area,heated_area,mea)
            VALUES (:unit,:org,:prop,:number,'WOHNUNG',80,80,100)"""), params)
        connection.execute(text("INSERT INTO person(id,organization_id,first_name,last_name) VALUES (:person,:org,'Tenant',:number)"), params)
        connection.execute(text("INSERT INTO tenant_profile(id,organization_id,person_id) VALUES (:tenant,:org,:person)"), params)
        connection.execute(text("""INSERT INTO lease_agreement(id,organization_id,unit_id,tenant_profile_id,valid_from,valid_to,base_rent,advance_payment)
            VALUES (:lease,:org,:unit,:tenant,'2021-01-01',:until,700,150)"""), params)
        people.append(params)
    tenant, vacant = people
    connection.execute(text("""INSERT INTO payment(organization_id,bank_account_id,property_id,unit_id,tenant_profile_id,lease_agreement_id,
        direction,amount,value_date,payment_type,period_year,period_month,status,created_at)
        VALUES (:org,:bank,:prop,:unit,:tenant,:lease,'IN',700,'2023-12-03','KALTMIETE',2023,12,'booked','2023-12-03T12:00:00+01:00')"""),
        {**vacant, "bank": bank})
    cost = connection.scalar(text("""INSERT INTO cost_entry(organization_id,property_id,cost_category_id,cost_category_plan_version,
        invoice_date,service_period_from,service_period_to,gross_amount,tenant_apportionable,status,source,created_at)
        VALUES (:org,:prop,(SELECT id FROM cost_category WHERE plan_version=1 ORDER BY code LIMIT 1),1,
            '2024-02-15','2024-01-01','2024-12-31',1200,'UMLAGEFAEHIG','confirmed','MANUAL','2024-02-15T12:00:00+01:00') RETURNING id"""), tenant)
    addressee = {"lease_agreement_id": str(tenant['lease']), "tenant_profile_id": str(tenant['tenant']),
                 "unit_id": str(tenant['unit'])}
    payload = {"addressee": addressee,
               "inputs": {"lease_periods": [addressee], "units": [{"id": str(vacant['unit']), "number": "2"}],
                         "cost_positions": [{"cost_entry_id": str(cost), "category_code": "Water"}]},
               "vacancy_attribution": [{"unit_id": str(vacant['unit']), "cost_entry_id": str(cost),
                                        "days": 366, "person_days": 366, "amount": "600.00"}]}
    reader = connection.scalar(text("""INSERT INTO settlement_run(organization_id,property_id,lease_agreement_id,tenant_profile_id,unit_id,run_type,
        period_start,period_end,advance_payments_source,status,engine_version,snapshot_payload,finalized_at,created_at)
        VALUES (:org,:prop,:lease,:tenant,:unit,'BK_MIETER','2024-01-01','2024-12-31','MANUAL','finalized','m3.1.0',
        CAST(:payload AS jsonb),'2025-03-15T12:00:00+01:00','2025-03-15T12:00:00+01:00') RETURNING id"""),
        {**tenant, "payload": json.dumps(payload)})
    connection.execute(text("""INSERT INTO settlement_line(organization_id,settlement_run_id,line_type,label,amount,sort_order,created_at)
        VALUES (:org,:run,'BALANCE','Nachzahlung',100,1,'2025-03-15T12:00:00+01:00')"""), {"org": org, "run": reader})
    return SimpleNamespace(reader=reader, cost=cost, unit=vacant['unit'])


def ends(connection, org):
    return {(entity, identity['id']): until for entity, identity, until, _ in plan(connection, org) if 'id' in identity}


def assert_ends(rows, entity, ids, expected):
    assert {str(identity): rows.get((entity, str(identity))) for identity in ids} == {str(identity): expected for identity in ids}


@pytest.mark.parametrize('raised', [False, True])
def test_takeback_keeps_storno_original_bank_line_crediting_statement_and_its_content(raised):
    with migrator() as connection:
        org = new_organization(connection)
        case = takeback_case(connection, org, raised=raised)
        expected = end(2026 if raised else 2025)
        planned = plan(connection, org)
        rows = {(entity, identity['id']): until for entity, identity, until, _ in planned if 'id' in identity}
        assert_ends(rows, 'settlement_run', [case.reader], expected)
        assert_ends(rows, 'payment', [case.original, case.storno], expected)
        assert_ends(rows, 'bank_transaction', [case.bank_line], expected)
        assert_ends(rows, 'settlement_run', [case.earlier], expected)
        for table in ('settlement_line', 'settlement_run_resolution', 'settlement_run_recipient', 'financial_computation_receipt'):
            identities = connection.execute(text(f'SELECT to_jsonb(t) FROM {table} t WHERE settlement_run_id=:run'),
                                            {'run': case.earlier}).scalars().all()
            actual = [until for entity, identity, until, _ in planned if entity == table
                      and any(all(row[k] == v for k, v in identity.items()) for row in identities)]
            assert actual == [expected] * len(identities) and actual, table


def test_a_refund_storno_keeps_the_payments_but_does_not_read_the_charging_statement():
    with migrator() as connection:
        org = new_organization(connection)
        case = takeback_case(connection, org, refund=True)
        rows = ends(connection, org)
        assert_ends(rows, 'payment', [case.original, case.storno], end(2025))
        assert_ends(rows, 'settlement_run', [case.earlier], end(2024))


@pytest.mark.parametrize('refund,role,chain', [(False, 'carried', False), (True, 'carried', False), (True, 'kept', False), (False, 'carried', True)])
def test_late_payment_and_closed_year_follow_the_reader_through_the_chain(refund, role, chain):
    with migrator() as connection:
        org = new_organization(connection)
        case = late_case(connection, org, refund=refund, role=role, chain=chain)
        rows = ends(connection, org)
        assert_ends(rows, 'payment', [case.late], end(2025))
        assert_ends(rows, 'settlement_run', [case.reader, case.earlier], end(2025))
        if chain:
            assert_ends(rows, 'settlement_run', [case.earliest], end(2025))
            assert set(until for (entity, _), until in rows.items() if entity == 'payment') == {end(2025)}


def test_tenant_statement_keeps_the_vacancy_cost_and_the_other_unit():
    with migrator() as connection:
        org = new_organization(connection)
        case = vacancy_case(connection, org)
        rows = ends(connection, org)
        assert_ends(rows, 'settlement_run', [case.reader], end(2025))
        assert_ends(rows, 'cost_entry', [case.cost], end(2025))
        assert_ends(rows, 'unit', [case.unit], end(2025))


def test_draft_zero_cash_legacy_and_malformed_entries_do_not_raise_unread_rows():
    with migrator() as connection:
        org, foreign = new_organization(connection), new_organization(connection)
        owner, other = weg(connection, org), weg(connection, foreign)
        earlier = statement(connection, owner, 2023)
        foreign_run = statement(connection, other, 2023)
        foreign_payment = payment(connection, other, "2023-12-20", "2024-04-05")
        before = ends(connection, foreign)
        payments = [payment(connection, owner, "2023-12-20", "2024-04-05") for _ in range(6)]
        entries = [
            movement(owner, payments[0], 'carried', '0.00', closed_by=str(earlier)),
            movement(owner, payments[1], 'carried', '600.00'),  # before m4.19
            movement(owner, payments[2], 'netted', '600.00', closed_by=str(earlier)),
            movement(owner, payments[4], 'taken_back', '-600.00'),
            movement(owner, payments[5], 'taken_back', '0.00', charged_by=[str(earlier)]),
            movement(owner, 'invalid UUID', 'carried', '600.00', closed_by='not a UUID'),
            movement(owner, foreign_payment, 'carried', '600.00', closed_by=str(foreign_run)),
        ]
        statement(connection, owner, 2024, entries)
        payload = payload_of(str(owner['owner']), record=[movement(owner, payments[3], 'carried', '600.00', closed_by=str(earlier))])
        connection.execute(text("""INSERT INTO settlement_run(organization_id,property_id,run_type,period_start,period_end,status,
            engine_version,advance_payments_source,snapshot_payload)
            VALUES (:org,:property,'WEG_JAHRESABRECHNUNG','2025-01-01','2025-12-31','draft','m4.19.0','MANUAL',CAST(:payload AS jsonb))"""),
            {**owner, "payload": json.dumps(payload)})
        rows = ends(connection, org)
        assert_ends(rows, 'payment', payments, end(2023))
        assert_ends(rows, 'settlement_run', [earlier], end(2024))
        assert not ({('payment', str(foreign_payment)), ('settlement_run', str(foreign_run))} & rows.keys())
        assert ends(connection, foreign) == before


def test_snapshot_edges_raise_record_ends_without_spreading_person_deadlines():
    with migrator() as connection:
        org = new_organization(connection)
        takeback_case(connection, org, raised=True)
        late_case(connection, org, chain=True)
        vacancy_case(connection, org)
        migration = import_module("migrations.versions.0248_retention_snapshot_rows")
        parent = 'pg_temp.organization_retention_plan_0247'
        previous = import_module("migrations.versions.0251_settlement_line_unit").patched(
            definition(connection), reverse=True)
        previous = import_module("migrations.versions.0250_retention_cost_links_follow_their_invoice").patched(previous, reverse=True)
        connection.execute(text(renamed(migration.patched(previous, reverse=True), parent)))

        def facts(function):
            plan(connection, org, function)
            return {(entity, json.dumps(identity, sort_keys=True)): (until, person_until)
                    for entity, identity, until, person_until in connection.execute(text(
                        "SELECT entity,identity,retention_until,person_until FROM pg_temp.organization_retention_work"))}

        before, after = facts(parent), facts("public.organization_retention_plan")
        assert before.keys() <= after.keys()
        assert {key: after[key][1] for key in before} == {key: value[1] for key, value in before.items()}
        assert all(after[key][1] is None for key in after.keys() - before.keys())
        assert all(after[key][0] >= value[0] for key, value in before.items())
        assert any(after[key][0] > value[0] for key, value in before.items())


async def erase(db, world, year):
    # The organization is then inaccessible over HTTP. The operator reads the
    # kept rows using the same detail projection and PDF renderer as the routes.
    await db.commit()
    async with api_client(world) as api:
        preview = await api.post('/api/organizations/deletion')
        assert preview.status_code == 200, preview.text
        confirmed = await api.post('/api/organizations/deletion/confirm', json={'organization_name': 'T23 synthetic'})
        assert confirmed.status_code == 200, confirmed.text
    async with db.begin():
        assert await run_deletion(db, world['org'], now=datetime(year, 6, 1, tzinfo=timezone.utc))
    db.expire_all()


async def recorded_ends(db, org):
    retention = await db.scalar(text("SELECT retention FROM organization_deletion WHERE organization_id=:org"), {"org": org})
    return {(entity, item['id']): date.fromisoformat(item['until'])
            for entity, items in retention['retained'].items() for item in items if item['id'] is not None}


async def weg_detail_and_pdf(db, org, run_id):
    run = await db.get(SettlementRun, run_id)
    assert run is not None
    lines = list(await SettlementLineRepository(db, org).list_for_run(run_id))
    taken, late, refunds = await _named_payments(db, SimpleNamespace(organization_id=org), [run])
    kwargs = {"takebacks": taken.get(run_id), "late_bookings": late.get(run_id), "refund_takebacks": refunds.get(run_id)}
    detail = _run_out(run, lines, **kwargs)
    pdf = pdf_text(render_weg_jahresabrechnung_pdf(run, lines, **kwargs))
    return detail.owner_results[0].model_dump(mode='json', exclude_none=True), ' '.join(pdf.split())


@pytest.mark.parametrize('case_factory,year,line_key,expected,pdf_fragments', [
    (takeback_case, 2033, 'takebacks',
     {"payment_type": "HAUSGELD_VORSCHUSS", "value_date": "2023-11-10", "reversed_on": "2024-06-20",
      "credited": [{"start": "2023-01-01", "end": "2023-12-31"}], "amount": "600.00"},
     ("10.11.2023", "20.06.2024", "01.01.2023 bis 31.12.2023", "600,00 EUR")),
    (late_case, 2032, 'late_bookings',
     {"payment_type": "HAUSGELD_VORSCHUSS", "value_date": "2023-12-20",
      "closed": {"start": "2023-01-01", "end": "2023-12-31"}, "amount": "600.00"},
     ("20.12.2023", "01.01.2023 bis 31.12.2023", "600,00 EUR")),
    (late_case, 2033, 'late_bookings',
     {"payment_type": "HAUSGELD_VORSCHUSS", "value_date": "2023-12-20",
      "closed": {"start": "2023-01-01", "end": "2023-12-31"}, "amount": "600.00"},
     ("20.12.2023", "01.01.2023 bis 31.12.2023", "600,00 EUR")),
])
async def test_real_erasure_keeps_weg_detail_and_pdf_lines(rent_world, reserve_erasure_db, case_factory, year, line_key, expected, pdf_fragments):
    db, world = reserve_erasure_db, rent_world
    # The plan-only fixture's synthetic computation attestation is rolled back
    # before deferred validation. Erasure commits, so use a legacy run without it.
    options = {"content": False} if case_factory is takeback_case else {}
    case = await db.run_sync(lambda connection: case_factory(connection, world['org'], **options))
    detail, pdf = await weg_detail_and_pdf(db, world['org'], case.reader)
    assert detail[line_key] == [expected]
    assert all(fragment in pdf for fragment in pdf_fragments), pdf
    await erase(db, world, year)
    kept_detail, kept_pdf = await weg_detail_and_pdf(db, world['org'], case.reader)
    assert kept_detail[line_key] == [expected]
    assert all(fragment in kept_pdf for fragment in pdf_fragments)
    rows = await recorded_ends(db, world['org'])
    assert_ends(rows, 'settlement_run', [case.reader, case.earlier], end(2025))
    ids = [case.original, case.storno] if case_factory is takeback_case else [case.late]
    assert_ends(rows, 'payment', ids, end(2025))


async def test_real_erasure_keeps_the_tenant_vacancy_share(rent_world, reserve_erasure_db):
    db, world = reserve_erasure_db, rent_world
    case = await db.run_sync(lambda connection: vacancy_case(connection, world['org']))
    expected = [{"unit_number": "2", "cost_label": "Water", "days": 366, "person_days": 366, "amount": "600.00"}]

    async def disclosure():
        run = await db.get(SettlementRun, case.reader)
        assert run is not None
        return await SettlementService(db, world['org'], world['admin']).vacancy_disclosure(run)

    assert await disclosure() == expected
    await erase(db, world, 2033)
    assert await disclosure() == expected
    rows = await recorded_ends(db, world['org'])
    assert_ends(rows, 'cost_entry', [case.cost], end(2025))
    assert_ends(rows, 'unit', [case.unit], end(2025))

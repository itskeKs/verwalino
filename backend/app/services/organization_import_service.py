"""Validate a portable archive before restoring it under administrator RLS."""
from __future__ import annotations

import hashlib
import heapq
import gzip
import json
import logging
import shutil
import tarfile
import uuid
import zlib
from collections import defaultdict
from contextlib import contextmanager
from decimal import Decimal, InvalidOperation
from pathlib import Path, PurePosixPath

from alembic.script import ScriptDirectory
from fastapi import HTTPException
from sqlalchemy import event, text
from sqlalchemy.exc import DBAPIError

from app.core.storage import LocalFsDocumentStore, get_store, make_storage_key, put_document_from_path
from app.core.document_limits import format_upload_limit
from app.core.quotas import get_quota_plan
from app.core.transfer_capacity import format_count, get_transfer_capacity
from app.deployment import TARGET
from app.engine import bank_account_iban
from app.engine.reserve_restore import Movement, excess_contributions, unreachable_funding
from app.repositories.reserve_ledger_repo import ReserveLedgerRepository
from app.services.organization_archive import FORMAT, SECRET_COLUMNS, json_bytes, metadata_size, settlement_block_references
from app.services.organization_export_service import import_store, inventory
from app.services.payment_service import REVERSAL_COPIED_COLUMNS, payment_unit_refusal
from app.services.quota_service import lock_quota, require_counts

# Entities the archive carries but the import never writes; docs/operations/organization-export.md
# says why: both are evidence this installation collected itself.
NOT_RESTORED_ENTITIES = frozenset({'legal_document_assent', 'organization_ai_confirmation'})
# Rows whose insert guard binds an actor column to the signed-in user, although another user made the row. The archived
# actor stays (ADR 0016): the insert of that one row names the row and its actor in a transaction-local setting, which only
# the guard of that table reads, and the setting is reset right after the insert. Table: (setting, actor column, (row
# column, key) naming the row). A creation receipt and a CSV import batch have no `id`: their actor and request key are
# their primary key in the organization, so the request key names the row. A test fails when a setting name appears in any
# other file under `backend/app`.
ARCHIVED_ACTOR_MARKERS = {
    'reserve_ledger_entry': ('app.organization_import_reserve_ledger_entry', 'created_by', ('id', 'entry_id')),
    'payment': ('app.organization_import_reserve_payout', None, ('id', 'payment_id')),
    'dunning_scope_context': ('app.organization_import_dunning_context', 'created_by', ('dunning_notice_id', 'notice_id')),
    'accounting_scope_binding': ('app.organization_import_scope_binding', 'reviewed_by', ('id', 'binding_id')),
    'person_data_domain': ('app.organization_import_person_data_domain', 'created_by', ('id', 'domain_id')),
    'person_data_grant': ('app.organization_import_person_data_grant', 'granted_by', ('id', 'grant_id')),
    'property_creation_receipt': ('app.organization_import_property_creation_receipt', 'actor_user_id', ('request_key', 'request_key')),
    'master_import_batch': ('app.organization_import_master_import_batch', 'actor_user_id', ('request_key', 'request_key')),
}
# A grant is restored as the archive has it (ADR 0016): besides its grantor the setting names its grantee, and every grant
# is named, because a grant by the importing administrator may still be a grant to a placeholder, revoked, or expired.
# Table: the further columns its setting names, by key.
ARCHIVED_ROW_MARKERS = {
    'person_data_grant': {'user_id': 'user_id'},
    'reserve_ledger_entry': {},
    'payment': {'cost_entry_id': 'reserve_cost_entry_id'},
}

# Archive-facing keys for restored entities that do not have an id column.
ARCHIVE_WRITE_KEYS = {
    'accounting_scope_unit': ('scope_id', 'unit_id'),
    'dunning_batch': ('actor_user_id', 'request_id'),
    'dunning_scope_context': ('dunning_notice_id',),
    'dunning_settings': ('organization_id',),
    'master_import_batch': ('actor_user_id', 'request_key'),
    'property_creation_receipt': ('actor_user_id', 'request_key'),
    'settlement_run_recipient': ('settlement_run_id', 'unit_id', 'owner_profile_id'),
    'settlement_run_resolution': ('settlement_run_id',),
    'special_levy_allocation_supersession': ('allocation_id',),
}
WRITE_REFUSAL = 'Ein Datensatz aus dem Archiv konnte nicht geschrieben werden.'
IMPORT_REFUSAL = 'Die Daten können unter den aktuellen Integritäts- und Freigaberegeln nicht importiert werden.'
logger = logging.getLogger(__name__)


def refuse(message, **details):
    raise HTTPException(422, {'message': message, **details})


def archive_uuid(value):
    if not isinstance(value, str):
        return None
    try:
        return uuid.UUID(value)
    except ValueError:
        return None


def archive_write_details(entity, original, archived_rows):
    """Find a single archived row by its UUID key before remapping."""
    if original is None:
        return {}
    columns = ARCHIVE_WRITE_KEYS.get(entity, ('id',))
    parts = tuple(original.get(column) for column in columns)
    key = tuple(archive_uuid(part) for part in parts)
    if any(value is None or part.lower() != str(value) for part, value in zip(parts, key, strict=True)):
        return {}

    # Only the rejected write needs this scan. A receipt's request key suffices if no other row uses it.
    request_key = archive_uuid(original.get('request_key')) if 'request_key' in columns else None
    matching_keys = matching_requests = 0
    for row in archived_rows:
        # Compare UUIDs so alternate spellings accepted by the archive reader still count as aliases.
        candidate = tuple(archive_uuid(row.get(column)) for column in columns)
        matching_keys += candidate == key
        if request_key is not None:
            matching_requests += archive_uuid(row.get('request_key')) == request_key
    if matching_keys != 1:
        return {}
    source_id = original['request_key'] if matching_requests == 1 else ' / '.join(parts)
    return {'entity': entity, 'source_ids': [source_id], 'count': 1}


@contextmanager
def refuse_database_error(message, entity=None, original=None, archived_rows=()):
    try:
        yield
    except DBAPIError as exc:
        # Structured driver codes only. Do not expose SQL, destination keys or database values.
        logger.warning('organization import rejected by database sqlstate=%s', getattr(exc.orig, 'sqlstate', None))
        refuse(message, code='IMPORT_INTEGRITY_REFUSAL', **archive_write_details(entity, original, archived_rows))


def archived_actor_marker(name, row, importer):
    """(setting, JSON) that names the row of `name` about to be inserted and its archived actor; None when the
    importer is that actor, the table has no such guard or an identifier the setting needs is not valid. The row of a
    table in `ARCHIVED_ROW_MARKERS` is always named when its identifiers are present."""
    setting, column, (identity, key) = ARCHIVED_ACTOR_MARKERS.get(name, (None, None, (None, None)))
    if name == 'payment' and row.get('reserve_cost_entry_id') is None:
        return None
    further = ARCHIVED_ROW_MARKERS.get(name, {})
    if setting is None or (row.get(column) in (None, str(importer)) and name not in ARCHIVED_ROW_MARKERS):
        return None
    try:
        named = {key: str(uuid.UUID(row[identity]))}
        if column:
            named[column] = str(uuid.UUID(row[column]))
        named.update({setting_key: str(uuid.UUID(row[source])) for setting_key, source in further.items()})
    except (KeyError, TypeError, ValueError, AttributeError):
        # A null, missing or malformed identifier names no row. The row is inserted like any other row, the database
        # refuses it and the import answers with IMPORT_INTEGRITY_REFUSAL, as it did before every grant was named.
        return None
    return setting, json.dumps(named)


@contextmanager
def extraction_directory(organization_id):
    """A private run directory for one import, `<organization UUID>/<run UUID>/` in `import_store()` on the documents
    volume (#1333). Never `/tmp`: the hosted temporary directory is a tmpfs, so memory, and far smaller than the
    expanded archive; on the documents volume an original moves into the store by rename. The directory goes after
    every outcome (success, refusal, exception, cancellation), with whatever the run left in it; a process killed before
    this cleanup leaves it to the 24-hour sweep (`remove_import_remnants`)."""
    root = import_store()._root
    organization = root / str(uuid.UUID(str(organization_id)))
    organization.mkdir(mode=0o700, parents=True, exist_ok=True)
    root.chmod(0o700)
    organization.chmod(0o700)
    run = organization / str(uuid.uuid4())
    run.mkdir(mode=0o700)
    try:
        yield run
    finally:
        shutil.rmtree(run, ignore_errors=True)
        if run.exists():
            logger.warning('organization import could not remove its extraction directory %s', run.name)
        try:
            organization.rmdir()
        except OSError:
            pass  # Not empty: a remnant of an earlier run, left to the sweep.


@contextmanager
def read_archive(source, organization_id):
    # Bounded synchronous product import; the limits are the table the export measures its archive against. Members
    # are extracted into the organization's run directory on the documents volume, an original never into memory.
    capacity = get_transfer_capacity()
    source.seek(0, 2)
    if source.tell() > capacity.archive_bytes:
        refuse(f'Das Archiv überschreitet die Importgrenze von {format_upload_limit(capacity.archive_bytes)}.')
    source.seek(0)
    gzip_header = source.read(10)
    if len(gzip_header) != 10 or gzip_header[:3] != b'\x1f\x8b\x08' or gzip_header[3] != 0:
        refuse('Der Komprimierungskopf des Produktarchivs ist ungültig.')
    source.seek(0)
    with extraction_directory(organization_id) as directory:
        members, total, metadata = {}, 0, 0
        try:
            # Official v1/v2 exports use plain regular headers. Decode each
            # fixed-size header before reading payloads: tarfile's extended-header
            # decoder can otherwise allocate attacker-declared PAX/GNU sizes.
            with gzip.GzipFile(fileobj=source, mode='rb') as compressed:
                while True:
                    header = compressed.read(512)
                    if len(header) != 512:
                        refuse('Das Exportarchiv ist unvollständig.')
                    if header == bytes(512):
                        if compressed.read(512) != bytes(512):
                            refuse('Das Archivende ist beschädigt.')
                        while tail := compressed.read(64 * 1024):
                            total += len(tail)
                            if total > capacity.expanded_bytes or any(tail):
                                refuse('Das Archiv enthält unzulässige Nachlaufdaten.')
                        break
                    member = tarfile.TarInfo.frombuf(header, encoding='utf-8', errors='strict')
                    path = PurePosixPath(member.name)
                    if (member.type not in (tarfile.REGTYPE, tarfile.AREGTYPE) or member.size < 0
                        or member.name in members or path.is_absolute()
                        or any(p in {'', '.', '..'} for p in member.name.split('/')) or '\\' in member.name):
                        refuse('Das Archiv enthält unzulässige Dateieinträge.')
                    if len(members) >= capacity.members:
                        refuse(f'Das Archiv enthält zu viele Dateien (maximal {format_count(capacity.members)}).')
                    total += member.size + 512
                    document = member.name.startswith('documents/')
                    if document and member.size > capacity.document_bytes:
                        refuse(f'Ein Original überschreitet die Importgrenze von {format_upload_limit(capacity.document_bytes)}.')
                    metadata += 0 if document else member.size
                    if total > capacity.expanded_bytes or metadata > capacity.metadata_bytes:
                        refuse('Das entpackte Archiv überschreitet die Importgrenze.')
                    if member.name == 'manifest.json' and member.size > capacity.row_bytes:
                        refuse('Das Inhaltsverzeichnis überschreitet die Importgrenze.')
                    destination = directory / str(len(members))
                    digest, remaining = hashlib.sha256(), member.size
                    with destination.open('xb') as output:
                        while remaining:
                            chunk = compressed.read(min(64 * 1024, remaining))
                            if not chunk:
                                refuse('Eine Archivdatei ist unvollständig.')
                            remaining -= len(chunk)
                            digest.update(chunk)
                            output.write(chunk)
                    padding = (-member.size) % 512
                    if len(compressed.read(padding)) != padding:
                        refuse('Eine Archivdatei ist unvollständig.')
                    total += padding
                    members[member.name] = (destination, digest.hexdigest())
            manifest = json.loads(members['manifest.json'][0].read_bytes())
            if manifest['format'] != FORMAT or type(manifest['version']) is not int or manifest['version'] not in (1, 2):
                refuse('Dieses Exportformat wird nicht unterstützt.')
            graph = ScriptDirectory(str(Path(__file__).resolve().parents[2] / 'migrations'))
            compatible = {TARGET, *(r.revision for r in graph.iterate_revisions(TARGET, 'base'))}
            if manifest['schema_head'] not in compatible:
                refuse('Der Export stammt aus einem neueren oder unbekannten Datenbankschema.')
            if set(manifest['sha256']) != set(members) - {'manifest.json'}:
                refuse('Das Inhaltsverzeichnis des Archivs ist unvollständig.')
            entity_files = {name for name in members if name.startswith('entities/')}
            if entity_files != {f'entities/{name}.jsonl' for name in manifest['entity_order']}:
                refuse('Die Entitätenliste des Archivs ist unvollständig oder ungültig.')
            for name, digest in manifest['sha256'].items():
                if digest != members[name][1]:
                    refuse('Die Prüfsumme einer Archivdatei stimmt nicht.')
            entities, row_count, decoded_bytes = {}, 0, 0
            for name in manifest['entity_order']:
                if name in entities:
                    refuse('Das Archiv enthält doppelte Entitäten.')
                rows = []
                with members[f'entities/{name}.jsonl'][0].open('rb') as lines:
                    while line := lines.readline(capacity.row_bytes + 1):
                        if len(line) > capacity.row_bytes:
                            refuse(f'Eine Datenzeile überschreitet die Importgrenze von {format_upload_limit(capacity.row_bytes)}.')
                        row_count += 1
                        if row_count > capacity.rows:
                            refuse(f'Das Archiv enthält zu viele Datensätze (maximal {format_count(capacity.rows)}).')
                        row = json.loads(line, parse_float=Decimal)
                        decoded_bytes += metadata_size(row)
                        if decoded_bytes > capacity.decoded_metadata_bytes:
                            refuse('Die eingelesenen Metadaten überschreiten die Arbeitsspeichergrenze.')
                        if not isinstance(row, dict):
                            refuse('Eine Archivzeile enthält keinen Datensatz.')
                        rows.append(row)
                if len(rows) != manifest['row_counts'][name]:
                    refuse('Die Datensatzzahl im Archiv stimmt nicht.')
                entities[name] = rows
            if len(entities.get('organization', [])) != 1:
                refuse('Das Archiv muss genau eine Organisation enthalten.')
            yield manifest, entities, members
        except (KeyError, ValueError, TypeError, tarfile.TarError, EOFError, UnicodeError, RecursionError, InvalidOperation, gzip.BadGzipFile, zlib.error) as exc:
            refuse('Das Exportarchiv ist beschädigt oder unvollständig.')


async def foreign_keys(db):
    return (await db.execute(text('''SELECT child.relname,parent.relname,
        array_agg(ca.attname ORDER BY key.position),array_agg(pa.attname ORDER BY key.position)
      FROM pg_constraint fk JOIN pg_class child ON child.oid=fk.conrelid
      JOIN pg_class parent ON parent.oid=fk.confrelid JOIN pg_namespace ns ON ns.oid=child.relnamespace
      CROSS JOIN LATERAL unnest(fk.conkey,fk.confkey) WITH ORDINALITY key(cnum,pnum,position)
      JOIN pg_attribute ca ON ca.attrelid=child.oid AND ca.attnum=key.cnum
      JOIN pg_attribute pa ON pa.attrelid=parent.oid AND pa.attnum=key.pnum
      WHERE fk.contype='f' AND ns.nspname='public'
      GROUP BY fk.oid,child.relname,parent.relname'''))).all()


def backfill_legacy_register_dates(entities, schema_head, source_org):
    """Adapt pre-0167 register rows without rewriting any archived evidence."""
    entries = [row for row in entities.get('resolution_register_entry', []) if 'resolution_date' not in row]
    if not entries:
        return
    graph = ScriptDirectory(str(Path(__file__).resolve().parents[2] / 'migrations'))
    if schema_head not in {r.revision for r in graph.iterate_revisions('0166', 'base')}:
        return  # Current archives must supply the frozen snapshot themselves.
    sources = {name: {row['id']: row for row in entities.get(name, [])}
               for name in ('resolution', 'owners_meeting', 'property')}
    for entry in entries:
        resolution = sources['resolution'].get(entry.get('resolution_id'), {})
        meeting = sources['owners_meeting'].get(resolution.get('meeting_id'), {})
        prop = sources['property'].get(meeting.get('property_id'), {})
        if (any(row.get('organization_id') != source_org for row in (entry, resolution, meeting, prop))
                or meeting.get('property_id') != entry.get('property_id') or not meeting.get('meeting_date')):
            refuse('Das Versammlungsdatum des Beschluss-Sammlungseintrags ist nicht eindeutig zuordenbar.',
                   entity='resolution_register_entry', source_ids=[entry['id']], count=1)
        entry['resolution_date'] = meeting['meeting_date']


def drop_retired_user_design(entities, schema_head):
    """Ignore `user.design_theme`, which releases up to v0.6.0 archive and revision 0253 dropped."""
    rows = [row for row in entities.get('user', []) if 'design_theme' in row]
    if not rows:
        return
    graph = ScriptDirectory(str(Path(__file__).resolve().parents[2] / 'migrations'))
    if schema_head not in {r.revision for r in graph.iterate_revisions('0252', 'base')}:
        return  # A newer archive cannot carry it; the column check refuses it.
    for row in rows:
        del row['design_theme']


def payment_reversal_pairs(rows):
    """Archived Storno links as {Storno id: original id}; anything but whole pairs is refused.

    A pair points both ways (`reverses_id` and `reversed_by_id`), so neither row can be
    inserted first with both pointers set. The original is inserted unlinked and linked
    once its Storno exists. A pair is two booked rows that name each other, the Storno
    reversed by nobody and the original reversing nobody, with opposite directions and
    the same value in every column `reverse_payment` copies (REVERSAL_COPIED_COLUMNS).
    The one exception is the mandate: the database derives it from the account's scope
    when a payment is inserted, so a Storno booked after the account was classified may
    carry a mandate that an older original lacks. The application books nothing else,
    so an archive that says otherwise is forged or damaged and must not plant a reversal.
    """
    by_id = {row['id']: row for row in rows}

    def pair(storno, original):
        return (storno.get('status') == original.get('status') == 'booked'
                and storno.get('reverses_id') == original['id'] and storno.get('reversed_by_id') is None
                and original.get('reverses_id') is None and original.get('reversed_by_id') == storno['id']
                and {storno.get('direction'), original.get('direction')} == {'IN', 'OUT'}
                and original.get('management_mandate_id') in (None, storno.get('management_mandate_id'))
                and all(storno.get(column) == original.get(column)
                        for column in REVERSAL_COPIED_COLUMNS if column != 'management_mandate_id'))

    pairs, broken = {}, set()
    for row in rows:
        original_id, storno_id = row.get('reverses_id'), row.get('reversed_by_id')
        if original_id is not None:
            original = by_id.get(original_id)
            if original is not None and pair(row, original):
                pairs[row['id']] = original_id
            else:
                broken.add(row['id'])
        if storno_id is not None:
            storno = by_id.get(storno_id)
            if storno is None or not pair(storno, row):
                broken.add(row['id'])
    if broken:
        refuse('Die Stornoverknüpfung von Zahlungen im Archiv ist unvollständig oder nicht eindeutig.',
               code='IMPORT_PAYMENT_REVERSAL_CHAIN', entity='payment', source_ids=sorted(broken), count=len(broken))
    return pairs


async def check_reserve_history(repo, id_map, payouts, entities):
    def reject(entity, failed, sentence):
        if failed:
            ids = sorted(source for source, target in id_map[entity].items() if uuid.UUID(target) in failed)
            refuse(f'{sentence} Der Import wurde nicht ausgeführt; es wurde nichts geändert.',
                   code='IMPORT_RESERVE_LEDGER_STATE', entity=entity, source_ids=ids, count=len(ids))

    ledger = 'reserve_ledger_entry'
    entries, payments = await repo.restored_history()
    if (len(entries) != len(id_map.get(ledger, {}))
            or any(uuid.UUID(id_map['payment'][key]) not in payments for key in payouts)
            or any(row.payment_id is not None and row.payment_id not in payments
                   or row.reverses_entry_id is not None and row.reverses_entry_id not in entries for row in entries.values())):
        refuse('Das Archiv enthält zyklische oder nicht auflösbare Abhängigkeiten.')
    reject(ledger, {row.id for row in entries.values() if row.unlisted},
           'Das Archiv enthält zu einer finalisierten Abrechnung eine Rücklagenbewegung, die diese Abrechnung nicht ausweist.')
    reject('settlement_run', await repo.statements_missing_entries(entries, payments),
           'Eine finalisierte Abrechnung im Archiv weist eine Rücklagenbewegung aus, die im Archiv fehlt oder abweicht.')
    reject(ledger, {row.id for row in entries.values() if row.not_first},
           'Das Archiv enthält einen Anfangsbestand der Rücklage, der nicht im ersten Zeitraum steht.')

    counters = defaultdict(list)
    for row in entries.values():
        if row.reverses_entry_id is not None:
            counters[row.reverses_entry_id].append(row.amount)
    net = {row.id: row.amount + sum(counters.get(row.id, ())) for row in entries.values() if row.reverses_entry_id is None}
    invalid = set()
    for key, amounts in counters.items():
        original = entries[key]
        if key not in net:
            refuse('Das Archiv enthält zyklische oder nicht auflösbare Abhängigkeiten.')
        if original.component == 'CONTRIBUTION':
            if not 0 <= net[key] <= original.amount or any(abs(amount) > original.amount for amount in amounts):
                invalid.add(key)
        elif net[key] != 0:
            invalid.add(key)
    reject(ledger, invalid,
           'Im Archiv passt die Rücknahme einer Rücklagenkorrektur nicht zu ihrem ursprünglichen Betrag.')

    units = defaultdict(list)
    for key in net:
        row = entries[key]
        if row.unit_id is not None:
            units[(row.property_id, row.period_start, row.period_end, row.unit_id)].append(key)
    if units:
        # Unit and owner IDs break cent ties in the original plan. Allocate in the
        # archive's identity space and check the resulting room on the restored units.
        original_units = {new: old for old, new in id_map.get('unit', {}).items() if old != new}
        changed_owners = any(old != new for old, new in id_map.get('owner_profile', {}).items())
        plans = {}
        if original_units or changed_owners:
            plans = {id_map['economic_plan'][row['id']]: row['snapshot_payload']
                     for row in entities.get('economic_plan', []) if row.get('snapshot_payload')}
        limits, pools = await repo.restored_contribution_limits(original_units, plans)
        amounts = {unit: sum(net[key] for key in keys) for unit, keys in units.items()}
        invalid = set()
        for unit, keys in units.items():
            if unit not in limits:
                refuse('Das Archiv enthält zyklische oder nicht auflösbare Abhängigkeiten.')
            if amounts[unit] > limits[unit]:
                invalid.update(keys)
            else:
                invalid.update(key for key in keys if entries[key].amount > limits[unit])
        if not invalid:
            for unit in excess_contributions(amounts, pools):
                invalid.update(units[unit])
        reject(ledger, invalid,
               'Im Archiv übersteigt eine Zuführungskorrektur den Rücklagenanteil des gebuchten Hausgelds ihrer Einheit.')

    movements = [Movement(row.cost_entry_id, row.amount if row.component == 'WITHDRAWAL' else -row.amount,
                          bool(net[row.id]), not row.drafted)
                 for row in entries.values() if row.id in net and row.component in ('WITHDRAWAL', 'ADJUSTMENT')]
    # A FUNDING row supplies evidence for the payout. Count that cash exactly once.
    links = {row.payment_id: row for row in entries.values() if row.component == 'FUNDING'}
    for key, payment in payments.items():
        link = links.get(key)
        cost = payment.reserve_cost_entry_id or (link.cost_entry_id if link else None)
        if cost is not None and payment.status == 'booked' and payment.reverses_id is None:
            movements.append(Movement(cost, payment.amount, payment.reversed_by_id is None,
                                      payment.reserve_cost_entry_id is not None or not link.drafted))
    if movements:
        costs = await repo.restored_costs()
        try:
            over, under = unreachable_funding(
                {key: item.gross_amount if item.status == 'confirmed' else Decimal(0) for key, item in costs.items()},
                {key: item.superseded_by_id for key, item in costs.items()}, movements)
        except (KeyError, ValueError):
            refuse('Das Archiv enthält zyklische oder nicht auflösbare Abhängigkeiten.')
        reject('cost_entry', over,
               'Im Archiv sind einem Kostenbeleg mehr Rücklagenentnahmen zugeordnet, als sein Betrag zulässt.')
        reject('cost_entry', under,
               'Im Archiv übersteigen die Korrekturen eines Kostenbelegs seine Rücklagenentnahmen.')


def refuse_payment_units(entities):
    """Refuse an archive in which a payment names a unit that does not fit it, before any row is inserted (#1154).

    The rule is the one `PaymentService.require_payment_unit` applies when a payment is created, edited, assigned and
    booked (`payment_unit_refusal`); the facts come from the archive: the property of each archived unit and the archived
    uncorrected ownership rows, so a seller's ended row still counts and a corrected row never does. It applies to every
    payment row that names a unit, a Storno and a draft included, and a payment without a unit is never checked. The
    composite key has already ensured that the unit exists in the archive and belongs to the payment's property.
    The refusal lists the source ids of the rows that share the first reason (code order) and writes nothing.
    """
    property_of = {row.get('id'): row.get('property_id') for row in entities.get('unit', [])}
    held = {(row.get('owner_profile_id'), row.get('unit_id')) for row in entities.get('ownership_history', [])
            if row.get('corrected_at') is None}
    refused = {}
    for row in entities.get('payment', []):
        unit = row.get('unit_id')
        if unit is None:
            continue
        refusal = payment_unit_refusal(
            payment_type=row.get('payment_type'), owner_profile_id=row.get('owner_profile_id'),
            payment_property_id=row.get('property_id'), unit_property_id=property_of.get(unit),
            payer_held=(row.get('owner_profile_id'), unit) in held)
        if refusal is not None:
            refused.setdefault(refusal, []).append(row['id'])
    if not refused:
        return
    refusal = min(refused, key=lambda found: found.code)
    ids = sorted(refused[refusal])
    subject = ('Eine Zahlung im Archiv nennt eine Einheit, die nicht zu ihr passt.' if len(ids) == 1 else
               f'{len(ids)} Zahlungen im Archiv nennen eine Einheit, die nicht zu ihnen passt.')
    refuse(f'{subject} {refusal.message} Der Import wurde nicht ausgeführt; es wurde nichts geändert.',
           code='IMPORT_PAYMENT_UNIT_REFUSED', entity='payment', source_ids=ids, count=len(ids))


def refuse_laufend_accounts_without_iban(entities):
    """Refuse an archive in which a Laufendes Konto has no IBAN, before any row is inserted (#980).

    The rule is the one `POST /api/bank-accounts` applies when an account is created (`bank_account_iban.iban_refusal`);
    the facts come from the archive: the type and the IBAN of each `bank_account` row. An archive written by this
    application carries such a row for an account saved before that rule (#618) or one whose IBAN was emptied later by
    an update. Another type without an IBAN is
    never refused, and no row is changed to make an archive pass. The sentence names the first account by label
    (alphabetical order) and counts the others; the refused rows are in `source_ids`. A label is cut to the 255
    characters of its column, so a damaged archive cannot make the answer long.
    """
    refused, refusal = {}, None
    for row in entities.get('bank_account', []):
        found = bank_account_iban.iban_refusal(row.get('account_type'), row.get('iban'))
        if found is not None:
            refused[row['id']], refusal = str(row.get('label') or '')[:255], found
    if refusal is None:
        return
    ids = sorted(refused)
    label = min(refused.values())
    named = f'„{label}“' if label.strip() else 'ohne Bezeichnung'
    if len(ids) == 1:
        subject = f'Das laufende Konto {named} im Archiv hat keine IBAN.'
    else:
        subject = f'Das laufende Konto {named} und {len(ids) - 1} weitere laufende Konten im Archiv haben keine IBAN.'
    refuse(f'{subject} {refusal.message} Der Import wurde nicht ausgeführt; es wurde nichts geändert.',
           code='IMPORT_BANK_ACCOUNT_IBAN_REQUIRED', entity='bank_account', source_ids=ids, count=len(ids))


def notices_without_context(entities):
    """Archived IDs of the dunning notices that belong to a scope but have no `dunning_scope_context` row.

    A scoped notice and its context are one fact; without the row the database reads the notice as an unscoped legacy
    one. Its native check (`dunning_legacy_subject_clear`, 0039) sees only the bindings already inserted, and the import
    inserts a notice before the bindings of its property, so a notice that lost its context would be restored and then be
    unreadable (a bound property) or read as unscoped (a property of a special levy). A notice belongs to a scope when a
    property its tenant or owner concerns is classified, as `property_has_classified_finance` (0034, 0127) says: named by
    an accounting scope binding or a special levy. The tenant concerns the properties of its leases, payments and
    settlement runs, the owner those of its ownership entries, payments, plan lines and levy shares. A notice of a unit
    concerns the property of its unit (#1127). A consistent export carries every context, because the export leaves out a
    notice that is not readable.
    """
    contexts = {row.get('dunning_notice_id') for row in entities.get('dunning_scope_context', [])}
    notices = [row for row in entities.get('dunning_notice', []) if row.get('id') not in contexts]
    classified = {row.get('property_id') for name in ('accounting_scope_binding', 'special_levy')
                  for row in entities.get(name, [])} - {None}
    if not notices or not classified:
        return []
    property_of = {name: {row.get('id'): row.get('property_id') for row in entities.get(name, [])}
                   for name in ('unit', 'economic_plan', 'special_levy')}
    tenants, owners = {}, {}

    def concerns(profiles, profile, property_id):
        if profile is not None and property_id is not None:
            profiles.setdefault(profile, set()).add(property_id)

    for row in entities.get('lease_agreement', []):
        concerns(tenants, row.get('tenant_profile_id'), property_of['unit'].get(row.get('unit_id')))
    for row in entities.get('settlement_run', []):
        concerns(tenants, row.get('tenant_profile_id'), row.get('property_id'))
    for row in entities.get('ownership_history', []):
        concerns(owners, row.get('owner_profile_id'), property_of['unit'].get(row.get('unit_id')))
    for row in entities.get('economic_plan_line', []):
        concerns(owners, row.get('owner_profile_id'), property_of['economic_plan'].get(row.get('economic_plan_id')))
    for row in entities.get('special_levy_allocation', []):
        concerns(owners, row.get('owner_profile_id'), property_of['special_levy'].get(row.get('special_levy_id')))
    for row in entities.get('payment', []):
        concerns(tenants, row.get('tenant_profile_id'), row.get('property_id'))
        concerns(owners, row.get('owner_profile_id'), row.get('property_id'))
    return sorted(row['id'] for row in notices if classified & (
        tenants.get(row.get('tenant_profile_id'), set()) | owners.get(row.get('owner_profile_id'), set())
        | {property_of['unit'].get(row.get('unit_id'))} - {None}))


def refuse_held_addresses(archived_users, accounts, importer):
    """Refuse an archive whose user list names the sign-in address of an account of the destination that is not the
    importing administrator's own (issue #819).

    The importer maps an archived user to the account that holds the same normalized address. For any account but the
    importing administrator's that meant setting it inactive with the unusable password `!` before the first row was
    inserted: a living colleague was locked out without a word. Nothing is changed instead. `accounts` maps the normalized
    address to the account id for the destination organization only, so an address another organization holds is never
    looked at and the answer cannot tell whether one does. The sentence names the first address (alphabetical order, as the
    archive writes it) and how many more there are; the archived users are in `source_ids`."""
    held, written = [], {}
    for row in archived_users:
        address = row['email'].strip()
        holder = accounts.get(address.lower())
        if holder is not None and holder != str(importer):
            held.append(row['id'])
            written.setdefault(address.lower(), address)
    if not held:
        return
    first, others = sorted(written)[0], len(written) - 1
    if others:
        message = (f'Das Archiv enthält die Anmeldeadresse {written[first]} und {others} weitere, die bereits zu anderen Konten '
                   'dieser Organisation gehören. Der Import würde diese Konten sperren und wurde nicht ausgeführt; es wurde nichts geändert.')
    else:
        message = (f'Das Archiv enthält die Anmeldeadresse {written[first]}, die bereits zu einem anderen Konto dieser '
                   'Organisation gehört. Der Import würde dieses Konto sperren und wurde nicht ausgeführt; es wurde nichts geändert.')
    refuse(message, code='IMPORT_USER_ADDRESS_HELD', entity='user', source_ids=sorted(held), count=len(held))


def remap(value, identities):
    """Resolve UUID references, including typed UUIDs embedded in JSON snapshots."""
    if isinstance(value, dict):
        return {identities.get(k, k): (v if k == 'source_ids' else remap(v, identities)) for k, v in value.items()}
    if isinstance(value, list):
        return [remap(v, identities) for v in value]
    return identities.get(value, value) if isinstance(value, str) else value


def remap_row(name, row, identities):
    """`remap` for one archived row: a reference follows its record, a literal that merely spells an identifier does not.

    The `key` of each row of a CSV import batch is the clerk's own CSV text, evidence of what was imported (#1366); only
    the `id` beside it names a record. A key that happens to spell an identifier the import renews, the id of a record or
    a request key, stays as archived, so a restored batch shows exactly what the clerk typed."""
    mapped = remap(row, identities)
    # A reserve reason is literal evidence, including in the frozen statement.
    if name == 'reserve_ledger_entry' and 'reason' in row:
        mapped['reason'] = row['reason']
    if name == 'payment' and row.get('payment_type') == 'RUECKLAGENENTNAHME' and 'note' in row:
        mapped['note'] = row['note']
    if (name == 'audit_event' and row.get('entity_type') == 'settlement_run'
            and row.get('action') in ('reserve.override_added', 'reserve.override_reversed',
                                      'reserve.contribution_reduced', 'reserve.contribution_restored')
            and 'reason' in (row.get('payload_diff') or {})):
        mapped['payload_diff']['reason'] = row['payload_diff']['reason']
    if name == 'settlement_run' and isinstance(row.get('snapshot_payload'), dict):
        ledger = row['snapshot_payload'].get('reserve_ledger')
        if isinstance(ledger, dict) and isinstance(ledger.get('entries'), list):
            restored = mapped['snapshot_payload']['reserve_ledger']['entries']
            for archived, entry in zip(ledger['entries'], restored):
                if isinstance(archived, dict) and 'reason' in archived:
                    entry['reason'] = archived['reason']
    if name == 'master_import_batch':
        for item, archived in zip(mapped['result']['rows'], row['result']['rows']):
            if 'key' in archived:
                item['key'] = archived['key']
    return mapped


async def admission(db, org, identities=None):
    return await db.scalar(text('SELECT organization_import_admission(:org,CAST(:ids AS jsonb))'),
                           {'org': org, 'ids': json.dumps(identities or {})})


def without_generated_columns(row, spec):
    """The database computes generated columns and refuses any statement that names one (sqlstate
    428C9), so the import never writes them, also when the archive carries them (the export does)."""
    generated = set(spec['generated_columns'] or [])
    return {k: v for k, v in row.items() if k not in generated}


def original_records(documents, entities):
    """The archived row each original of the manifest belongs to, by `(entity, id)`: one pass over the rows of the
    entities that have originals, instead of a scan of all rows of its entity for every original (#1333). The first row
    with an id wins, as the scan found it; a pair the archive does not hold is absent."""
    records = {}
    for kind in {kind for kind, _identity in documents}:
        for row in entities.get(kind, []):
            records.setdefault((kind, row.get('id')), row)
    return records


def insertion_order(supplies, dependencies, present=frozenset(), groups=None):
    """The order in which the import inserts its rows, computed from each row's dependencies once (#1333).

    Row `i` supplies the key `supplies[i]` once inserted and waits for the keys `dependencies(i)` returns (called once
    per row). `present` holds the keys supplied before the first row; a key of `groups` stands for its member keys and
    is supplied when the last of them is. A row is inserted in the first pass in which every key it waits for was
    supplied, by an earlier pass or by a row before it in the same pass; within a pass the rows keep their archive
    position. That is the order of the pass loop this replaces, which re-read every waiting row on every pass (rows
    squared for a chain listed child first). Here a pass is a heap of the rows that became insertable: O((rows +
    dependencies) log rows).

    Returns `(order, unresolved)`: the positions in insertion order, and ascending those that never become insertable
    (a cycle, or a key no row supplies).
    """
    groups = groups or {}
    supplied = set(present)
    outstanding, member_of = {}, {}
    for group, members in groups.items():
        missing = set(members) - supplied
        outstanding[group] = len(missing)
        for member in missing:
            member_of.setdefault(member, []).append(group)
        if not missing:
            supplied.add(group)
    waiting, remaining = {}, []
    for position in range(len(supplies)):
        keys = set(dependencies(position)) - supplied
        remaining.append(len(keys))
        for key in keys:
            waiting.setdefault(key, []).append(position)
    this_pass = [position for position, count in enumerate(remaining) if not count]
    next_pass, order = [], []
    while this_pass:
        heapq.heapify(this_pass)
        while this_pass:
            position = heapq.heappop(this_pass)
            order.append(position)
            released = [supplies[position]]
            while released:
                key = released.pop()
                if key in supplied:
                    continue
                supplied.add(key)
                for waiter in waiting.pop(key, ()):
                    remaining[waiter] -= 1
                    if remaining[waiter]:
                        continue
                    if waiter > position:
                        heapq.heappush(this_pass, waiter)
                    else:
                        next_pass.append(waiter)  # The pass already went past it: the next one inserts it.
                for group in member_of.get(key, ()):
                    outstanding[group] -= 1
                    if not outstanding[group]:
                        released.append(group)
        this_pass, next_pass = next_pass, []
    inserted = set(order)
    return order, [position for position in range(len(supplies)) if position not in inserted]


async def import_organization(db, auth, source):
    # ACL exclusive comes first (user relinking), followed by the ordinary quota
    # lock. All emptiness checks, row inserts and audit commit in this transaction.
    state = await admission(db, auth.organization_id)
    if not state['empty']:
        raise HTTPException(409, 'Daten können nur in eine leere Organisation importiert werden.')
    await lock_quota(db, auth.organization_id)
    with read_archive(source, auth.organization_id) as (manifest, entities, members):
        specs = await inventory(db)
        source_org = manifest['organization']['id']
        if entities['organization'][0]['id'] != source_org:
            refuse('Die Organisationskennung im Archiv stimmt nicht.')
        drop_retired_user_design(entities, manifest['schema_head'])
        for name, rows in entities.items():
            if name not in specs or name == 'organization_deletion':
                if rows:
                    refuse('Das Archiv enthält nicht importierbare Systemdaten.', entity=name)
                continue
            columns = set(specs[name]['columns'])
            archive_columns = {'source_id'}
            if name == 'legal_document_assent':
                archive_columns.add('document_label')
            ids = set()
            for row in rows:
                if set(row) - columns - archive_columns or set(row) & SECRET_COLUMNS:
                    refuse('Das Archiv enthält unzulässige Spalten.', entity=name)
                if name not in {'organization', 'cost_category'} and row.get('organization_id') != source_org:
                    refuse('Das Archiv enthält Daten einer anderen Organisation.')
                if 'id' in columns and not isinstance(row.get('id'), str):
                    refuse('Eine Datensatzkennung fehlt oder ist ungültig.', entity=name)
                if row.get('id'):
                    uuid.UUID(row['id'])
                    if not isinstance(row.get('source_id', row['id']), str):
                        refuse('Eine Quellkennung ist ungültig.', entity=name)
                    uuid.UUID(row.get('source_id', row['id']))
                if name == 'audit_event' and row.get('payload_diff') is not None and not isinstance(row['payload_diff'], dict):
                    refuse('Ein Änderungsnachweis ist ungültig.', entity=name)
                if row.get('id'):
                    if row['id'] in ids:
                        refuse('Das Archiv enthält doppelte Datensatzkennungen.', entity=name)
                    ids.add(row['id'])
        backfill_legacy_register_dates(entities, manifest['schema_head'], source_org)
        reversals = payment_reversal_pairs(entities.get('payment', []))
        keys = await foreign_keys(db)
        missing = {}
        categories = (await db.execute(text('SELECT id,code,plan_version FROM cost_category'))).mappings().all()
        catalog = {(r['code'], r['plan_version']): str(r['id']) for r in categories}
        id_map = {'organization': {source_org: str(auth.organization_id)}, 'cost_category': {}}
        for row in entities.get('cost_category', []):
            target = catalog.get((row['code'], row['plan_version']))
            if target is None:
                missing.setdefault('cost_category', set()).add(row['id'])
            else:
                id_map['cost_category'][row['id']] = target
        for child, parent, child_columns, parent_columns in keys:
            if child not in entities:
                continue
            available = {tuple(row.get(c) for c in parent_columns) for row in entities.get(parent, [])}
            if parent == 'cost_category':
                for category in categories:
                    values = dict(category)
                    values['id'] = str(values['id'])
                    available.add(tuple(values.get(c) for c in parent_columns))
                    id_map['cost_category'].setdefault(values['id'], values['id'])
            for row in entities[child]:
                key = tuple(row.get(c) for c in child_columns)
                if all(v is not None for v in key) and key not in available:
                    missing.setdefault(parent, set()).add(str(row.get(child_columns[parent_columns.index('id')])) if 'id' in parent_columns else str(key))
        available_ids = {name: {row.get('id') for row in rows} for name, rows in entities.items()}
        def need(kind, identity):
            if identity is not None and identity not in available_ids.get(kind, set()):
                missing.setdefault(kind, set()).add(identity)
        # Runtime invoice insertion requires a private native upload admission.
        # It cannot be restored from administrator-visible archival evidence.
        for row in entities.get('invoice_document', []):
            need('invoice_upload_admission', row['id'])
        for row in entities.get('audit_event', []):
            need(row['entity_type'], row.get('entity_id'))
            payload = row.get('payload_diff') or {}
            if row['action'] in {'mail_prepared', 'mail_completed'} and payload.get('person_id'):
                need('person', payload['person_id'])
        for row in entities.get('master_import_batch', []):
            for item in row['result']['rows']:
                need(item['kind'], item['id'])
        for row in entities.get('dunning_batch', []):
            for item in row['result']:
                need('dunning_notice', item['notice_id'])
                need('lease_agreement', item['lease_agreement_id'])
        for row in entities.get('settlement_run', []):
            try:
                for kind, identity in settlement_block_references(row):
                    need(kind, identity)
            except ValueError:
                refuse('Ein eingefrorener Abrechnungsblock ist ungültig.', entity='settlement_run', source_ids=[row['id']])
        if missing:
            details = [{'entity': name, 'source_ids': sorted(ids), 'count': len(ids)} for name, ids in sorted(missing.items())]
            logger.warning('organization import missing_dependencies=%s', json.dumps(details))
            refuse('Fehlende Abhängigkeiten: Der Export enthält nicht alle benötigten Datensätze.', missing_dependencies=details)
        refuse_payment_units(entities)
        refuse_laufend_accounts_without_iban(entities)
        if stripped := notices_without_context(entities):
            refuse('Der Kontext einer Mahnung fehlt im Archiv: Sie gehört zu einem Abrechnungskreis, ihr Kontext ist aber nicht enthalten.',
                   code='IMPORT_DUNNING_CONTEXT_MISSING', entity='dunning_notice', source_ids=stripped, count=len(stripped))
        identity_rows = {n: [r['id'] for r in rows if r.get('id')] for n, rows in entities.items() if n not in id_map}
        state = await admission(db, auth.organization_id, identity_rows)
        existing_users = (await db.execute(text('SELECT id,email FROM "user" WHERE organization_id=:org'),
                                          {'org': auth.organization_id})).all()
        users_by_email = {email.strip().lower(): str(identity) for identity, email in existing_users}
        refuse_held_addresses(entities.get('user', []), users_by_email, auth.user_id)
        # Only the importing administrator's own account can match from here on.
        reused_users = set()
        for name, ids in identity_rows.items():
            collisions = set(state['collisions'].get(name, []))
            id_map[name] = {identity: str(uuid.uuid4()) if identity in collisions else identity for identity in ids}
        for row in entities.get('user', []):
            target = users_by_email.get(row['email'].strip().lower())
            if target:
                id_map['user'][row['id']] = target
                reused_users.add(row['id'])
        flat = {}
        for mapping in id_map.values():
            for identity, target in mapping.items():
                if identity in flat and flat[identity] != target:
                    refuse('Das Archiv enthält mehrdeutige Kennungen zwischen Entitäten.')
                flat[identity] = target
        # Request UUIDs have no FK but are identities too; preserve their internal
        # grouping while avoiding a collision on composite request constraints.
        for rows in entities.values():
            for row in rows:
                for column in ('request_key', 'request_id'):
                    if row.get(column) and row[column] not in flat:
                        flat[row[column]] = str(uuid.uuid4())
        await require_counts(db, auth.organization_id, properties=len(entities.get('property', [])), units=len(entities.get('unit', [])))
        pending, inserted = [], set()
        documents = {(d['entity'], d['id']): d['member'] for d in manifest['documents']}
        if len(documents) != len(manifest['documents']):
            refuse('Das Archiv enthält doppelte Originalzuordnungen.')
        storage_map, original_sizes = {}, {}
        records = original_records(documents, entities)
        for (kind, identity), member in documents.items():
            record = records.get((kind, identity))
            if kind == 'audit_event' and record and record.get('action') == 'mail_prepared':
                record = record.get('payload_diff')
            if not record or member not in members:
                refuse('Eine Originalzuordnung ist unvollständig.', entity=kind)
            digest = record.get('content_sha256')
            size = record.get('content_byte_size', record.get('size_bytes', record.get('bytes')))
            if (not digest or record.get('storage_uri') != make_storage_key(source_org, digest)
                or members[member][1] != digest or (size is not None and
                (type(size) is not int or size != members[member][0].stat().st_size))):
                refuse('Größe, Ablage oder Prüfsumme eines Originals stimmt nicht.', entity=kind)
            storage_map[record['storage_uri']] = make_storage_key(str(auth.organization_id), digest)
            original_sizes[record['storage_uri']] = members[member][0].stat().st_size
        for name, rows in entities.items():
            if name in specs and 'storage_uri' in specs[name]['columns']:
                if any((name, row.get('id')) not in documents for row in rows):
                    refuse('Ein Originaldokument fehlt im Archiv.', entity=name)
        for row in entities.get('audit_event', []):
            if row['action'] in {'mail_prepared', 'quota_recount'}:
                payload = row.get('payload_diff') or {}
                uri, size = payload.get('storage_uri'), payload.get('bytes')
                if not isinstance(uri, str) or uri not in original_sizes or type(size) is not int or size != original_sizes[uri]:
                    logger.warning('organization import invalid original ledger entity=audit_event source_id=%s', row['id'])
                    refuse('Ein Speicher- oder Versandnachweis passt zu keinem geprüften Original.',
                           entity='audit_event', source_ids=[row['id']], count=1)

        store = get_store()
        if get_quota_plan().name == 'unlimited' and isinstance(store, LocalFsDocumentStore):
            new_keys = {key for key in storage_map.values() if not store.exists(key)}
            connection = await db.connection()
            # Connection rollback fires before PostgreSQL releases the exclusive
            # import ACL lock. Later Session callbacks would race waiting uploads.
            @event.listens_for(connection.sync_connection, 'rollback', once=True)
            def discard_import_files(_connection):
                for key in new_keys:
                    try:
                        store.discard_uncommitted(key)
                    except OSError:
                        logger.warning('Import rollback file cleanup failed for %s', key, exc_info=True)

        organization = without_generated_columns(
            {k: v for k, v in entities['organization'][0].items() if k not in {'id', 'source_id'}}, specs['organization'])
        columns = ','.join(f'"{c}"' for c in organization)
        projection = ','.join(f'(v)."{c}"' for c in organization)
        # Keep one result key per archive entity, counting only writes of archived rows.
        counts = dict.fromkeys(entities, 0)
        with refuse_database_error('Die Organisationsdaten aus dem Archiv konnten nicht übernommen werden.',
                                   'organization', entities['organization'][0], entities['organization']):
            updated = await db.execute(text(f'UPDATE organization SET ({columns})=(SELECT {projection} '
                'FROM json_populate_record(NULL::public.organization,CAST(:row AS json)) v) WHERE id=:org'),
                {'org': auth.organization_id, 'row': json_bytes(organization).decode()})
        counts['organization'] = updated.rowcount
        if entities.get('dunning_settings'):
            # Saved settings do not make an organization non-empty (0236); the archived dunning policy replaces one an
            # administrator saved before the import, in this transaction. Without an archived policy the saved one stays.
            with refuse_database_error(IMPORT_REFUSAL):
                await db.execute(text('DELETE FROM dunning_settings WHERE organization_id=:org'), {'org': auth.organization_id})
        for name, rows in entities.items():
            if name in {'organization', 'cost_category', 'organization_deletion'}:
                continue
            for row in rows:
                if name in NOT_RESTORED_ENTITIES:
                    # Exported for the customer's own portability, but never
                    # imported: an assent or provider confirmation is evidence
                    # this installation collected, and an archive must not be
                    # able to plant it.
                    # docs/operations/organization-export.md documents this.
                    continue
                if name == 'user' and row['id'] in reused_users:
                    inserted.add((name, row['id']))
                    continue
                if name == 'membership' and row['user_id'] in reused_users:
                    existing = await db.scalar(text('SELECT id FROM membership WHERE organization_id=:org AND user_id=:user'),
                                               {'org': auth.organization_id, 'user': uuid.UUID(flat[row['user_id']])})
                    id_map[name][row['id']] = str(existing)
                    flat[row['id']] = str(existing)
                    inserted.add((name, row['id']))
                    continue
                pending.append((name, row))
        # Replay staged classification through native guards. A one-sided
        # binding was added after an unclassified match, so replay that order.
        # Fully classified matches still require both bindings before insertion.
        bindings = entities.get('accounting_scope_binding', [])
        bank_bindings = {row['bank_account_id']: row['id'] for row in bindings if row.get('bank_account_id')}
        cost_bindings = {row['cost_entry_id']: row['id'] for row in bindings if row.get('cost_entry_id')}
        bank_dependencies = {}
        for row in entities.get('bank_transaction', []):
            if row.get('cost_entry_id') is None:
                continue
            bank_binding = bank_bindings.get(row['bank_account_id'])
            cost_binding = cost_bindings.get(row['cost_entry_id'])
            if bank_binding and cost_binding:
                bank_dependencies['bank_transaction', row['id']] = [
                    ('accounting_scope_binding', bank_binding), ('accounting_scope_binding', cost_binding)]
            elif binding := bank_binding or cost_binding:
                bank_dependencies.setdefault(('accounting_scope_binding', binding), []).append(
                    ('bank_transaction', row['id']))
        # A cancelled reserve draft retains its original scope binding.
        # Insert it before the payment so the native account trigger can reuse it.
        matched_debits = {row['id'] for row in entities.get('bank_transaction', []) if row.get('cost_entry_id')}
        released_drafts = {row['id']: row for row in entities.get('payment', [])
            if row.get('cancelled_at') and row.get('payment_type') == 'RUECKLAGENENTNAHME'
            and row.get('bank_transaction_id') in matched_debits}
        early_payment_bindings = set()
        for row in bindings:
            draft = released_drafts.get(row.get('payment_id'))
            if draft is None or draft.get('bank_account_id') not in bank_bindings:
                continue
            early_payment_bindings.add(row['id'])
            bank_dependencies['accounting_scope_binding', row['id']] = [
                ('accounting_scope_binding', bank_bindings[draft['bank_account_id']])]
            bank_dependencies['payment', draft['id']] = [('accounting_scope_binding', row['id'])]
        # A payment binding names the binding of its bank account and scope by a composite
        # foreign key on (bank_account_id, scope_id), which has no `id` column and so no edge below.
        account_bindings = {(row['bank_account_id'], row['scope_id']): row['id'] for row in bindings if row.get('bank_account_id')}
        for row in bindings:
            if row.get('payment_bank_account_id') and (parent := account_bindings.get((row['payment_bank_account_id'], row['scope_id']))):
                bank_dependencies.setdefault(('accounting_scope_binding', row['id']), []).append(('accounting_scope_binding', parent))
        # `bind_new_payment_to_account` binds a payment inserted while its account has a binding, with the importer as
        # reviewer. The archive already holds the binding it made in the source, or none for a payment booked before the
        # account was classified, so an account's binding waits for every payment on that account. Whichever pass a
        # payment's parents need (its booking user, the original of a Storno, a settlement run), the trigger then finds
        # no account binding and adds none, and a Storno is linked to its original before either of them is bound.
        # A payment that has to follow the account binding keeps that order: a released reserve draft waits for its own
        # binding above, and a payment of a bank movement whose classified match waits for the account binding.
        # The unique index on a binding's bank account (`uq_binding_bank_account`) allows one binding per account, and
        # only that one (`bank_bindings`) waits: one edge per payment. An archive naming one account in several bindings
        # would otherwise build bindings times payments edges before the database refuses its second binding (#1333).
        payments_by_account = {}
        for row in entities.get('payment', []):
            if ('payment', row['id']) not in bank_dependencies:
                payments_by_account.setdefault(row.get('bank_account_id'), []).append(row)
        for account, binding in bank_bindings.items():
            account_binding = ('accounting_scope_binding', binding)
            for payment in payments_by_account.get(account, []):
                if account_binding not in bank_dependencies.get(('bank_transaction', payment.get('bank_transaction_id')), ()):
                    bank_dependencies.setdefault(account_binding, []).append(('payment', payment['id']))
        context_notices = {row['dunning_notice_id'] for row in entities.get('dunning_scope_context', [])}
        # A row without an `id` is known by the row it hangs on: the link of a statement to its resolution, the
        # context of a notice.
        hangs_on = {'dunning_scope_context': 'dunning_notice_id', 'settlement_run_resolution': 'settlement_run_id'}
        registrations = {}
        for row in entities.get('document_ref', []):
            kind = row['source_kind']
            registrations.setdefault(kind, {})[flat[row[kind + '_id']]] = {
                'id': flat[row['id']]}
        with refuse_database_error(IMPORT_REFUSAL):
            await db.execute(text("SELECT set_config('app.organization_import_registrations',:registrations,true)"),
                             {'registrations': json.dumps(registrations)})
        # Each row's dependencies depend on archive data only: computed once, through indexes, and the order follows
        # in time that grows with rows and dependencies, not with their square (#1333). Before, every pass re-read every
        # waiting row and scanned every grant, rule and foreign key for it: rows squared for a chain listed child first.
        edges_by_child = {}
        for child, parent, child_columns, parent_columns in keys:
            if 'id' not in parent_columns or parent in {'organization', 'cost_category'}:
                continue
            column = child_columns[parent_columns.index('id')]
            if child == 'dunning_scope_context' and parent == 'dunning_notice':
                # Reversed edge: see the dependency on the context below.
                continue
            if child == 'payment' and column == 'reversed_by_id':
                # The original and its Storno point at each other; the Storno
                # comes first and links the original below.
                continue
            edges_by_child.setdefault(child, []).append((parent, column))
        # A group stands for all its members: the archived live grants of one scope, all commercial rules. A row waits
        # for the group instead of each member, so these edges grow with the rows, not with rows times members.
        scope_grants = {}
        for grant in entities.get('scope_grant', []):
            scope_grants.setdefault(('scope_grant', 'of scope', grant['scope_id']), []).append(('scope_grant', grant['id']))
        all_rules = ('commercial_preallocation', 'all', None)
        rules = [('commercial_preallocation', rule['id']) for rule in entities.get('commercial_preallocation', [])]
        reserve_sources = ('reserve_ledger_entry', 'sources', None)
        groups = {**scope_grants, all_rules: rules, reserve_sources: [
            (table, row['id']) for table in ('settlement_run', 'accounting_scope_binding', 'payment')
            for row in entities.get(table, [])]}

        def dependencies_of(position):
            name, original = pending[position]
            dependencies = list(bank_dependencies.get((name, original.get('id')), ()))
            if name in {'accounting_scope_binding', 'dunning_scope_context'} and scope_grants:
                # Native binding and dunning-context admission need the archived live grants.
                if (grants := ('scope_grant', 'of scope', original['scope_id'])) in scope_grants:
                    dependencies.append(grants)
            if name == 'dunning_notice' and original['id'] in context_notices:
                # `protect_dunning_context` refuses a context whose notice already exists,
                # so the context goes first and the notice waits for it.
                dependencies.append(('dunning_scope_context', original['id']))
            if name == 'reserve_ledger_entry':
                # Opening-period and Storno-link guards must never meet half a ledger.
                dependencies.append(reserve_sources)
            if name == 'settlement_run' and rules:
                # Snapshot cost references are not foreign keys. Rules
                # must precede finalized runs even after FK retry passes.
                dependencies.append(all_rules)
            if name == 'settlement_run_recipient':
                # A frozen recipient names the resolution link of its statement by (organization_id,
                # settlement_run_id), a key without an `id` and so no edge below; its guard refuses a row
                # whose link does not exist yet (#901).
                dependencies.append(('settlement_run_resolution', original['settlement_run_id']))
            for parent, column in edges_by_child.get(name, ()):
                if name == 'accounting_scope_binding' and parent == 'payment' and original['id'] in early_payment_bindings:
                    # Its payment FKs and semantic validation are deferred.
                    continue
                value = original.get(column)
                if value is not None:
                    dependencies.append((parent, value))
            return dependencies

        supplies = [(name, original.get(hangs_on.get(name, 'id'))) for name, original in pending]
        order, unresolved = insertion_order(supplies, dependencies_of, inserted, groups)
        # The identity map no longer changes: merged once, not copied for every row.
        identities = {**flat, **storage_map}
        stored = {}

        async def store_original(member, content_type):
            # An original moves into the store by path, once; a member the manifest names twice shares its reference.
            if member not in stored:
                path, digest = members[member]
                stored[member] = await put_document_from_path(db, auth.organization_id, path, digest, content_type=content_type)
            return stored[member]

        with refuse_database_error(IMPORT_REFUSAL):
            for position in order:
                name, original = pending[position]
                if name == 'document_ref':
                    kind = original['source_kind']
                    if kind not in {'invoice_document', 'property_document', 'mandate_document', 'intake_original'}:
                        refuse('Unbekannte Originalreferenz.', entity=name)
                    generated = await db.scalar(text(f'SELECT id FROM document_ref WHERE organization_id=:org AND "{kind}_id"=:source'),
                                                {'org': auth.organization_id, 'source': uuid.UUID(flat[original[kind + '_id']])})
                    if generated is None or str(generated) != flat[original['id']]:
                        refuse('Die Originalreferenz konnte nicht wiederhergestellt werden.', entity=name)
                    counts[name] += 1
                    continue
                row = remap_row(name, without_generated_columns({k: v for k, v in original.items() if k != 'source_id'}, specs[name]),
                                identities)
                if row.get('snapshot_payload') is not None and row.get('snapshot_sha256'):
                    from app.engine.canonical import canonical_sha256
                    if canonical_sha256(original['snapshot_payload']) != original['snapshot_sha256']:
                        refuse('Die Prüfsumme eines eingefrorenen Datenstands stimmt nicht.', entity=name)
                    row['snapshot_sha256'] = canonical_sha256(row['snapshot_payload'])
                if name == 'payment' and row.get('reversed_by_id'):
                    row['reversed_by_id'] = None
                if name == 'user':
                    row.update(password_hash='!', is_active=False)
                    if await db.scalar(text('SELECT public.signin_address_taken(:org,:email)'),
                                       {'org': auth.organization_id, 'email': row['email']}):
                        row['email'] = f"{row['id']}-{auth.organization_id}@imported.archive.invalid"
                if name == 'person':
                    row['created_by'] = str(auth.user_id)
                if name == 'task':
                    # The importer performs the insert: `task_insert` binds the creator to the
                    # signed-in user, and `task_parent_guard` takes only an active member as
                    # assignee, which an archived user is not after the import.
                    row['created_by'] = row['assigned_user_id'] = str(auth.user_id)
                member = documents.get((name, original.get('id')))
                if row.get('storage_uri') and row.get('content_sha256'):
                    if member is None or members[member][1] != row['content_sha256']:
                        refuse('Ein Originaldokument fehlt oder seine Prüfsumme stimmt nicht.', entity=name)
                    ref = await store_original(member, row.get('mime_type', 'application/octet-stream'))
                    row['storage_uri'] = ref.uri
                    if 'size_bytes' in specs[name]['columns']:
                        row['size_bytes'] = ref.byte_size
                    if 'storage_backend' in specs[name]['columns']:
                        row['storage_backend'] = ref.backend
                    if 'storage_version' in row:
                        row['storage_version'] = ref.version
                if name == 'audit_event':
                    if row['action'] == 'organization.import.completed':
                        row.setdefault('payload_diff', {})['imported_receipt'] = True
                    if row['action'] == 'mail_prepared':
                        payload = row.get('payload_diff') or {}
                        if payload.get('storage_uri'):
                            if member is None or members[member][1] != payload.get('content_sha256'):
                                refuse('Ein Versandoriginal fehlt oder ist beschädigt.', entity=name)
                            ref = await store_original(member, 'application/pdf')
                            payload['storage_uri'] = ref.uri
                            payload['bytes'] = ref.byte_size
                # PostgreSQL performs exact schema-native type conversion,
                # including numeric and nested JSON values, without float loss.
                columns = ','.join(f'"{c}"' for c in row)
                projection = ','.join(f'(v)."{c}"' for c in row)
                # Levy INSERT RLS requires an explicit financial context,
                # including for historical null-reference headers, and
                # `protect_dunning_context` wants the context's own scope
                # selected. Select only this archived scope; native
                # source/capability guards still decide whether the
                # administrator may restore it.
                scope_column = {'special_levy': 'accounting_scope_id', 'dunning_scope_context': 'scope_id'}.get(name)
                if scope_column:
                    previous_scope = await db.scalar(text("SELECT current_setting('app.current_scope_id',true)"))
                    await db.execute(text("SELECT set_config('app.current_scope_id',:scope,true)"),
                        {'scope': row[scope_column]})
                # A context another user prepared, a binding another user reviewed, a contact data domain or grant
                # another user made, and a creation receipt or CSV import batch of another user's request keep their
                # archived actor (ADR 0016): `protect_dunning_context`, `scope_insert`, `protect_person_data_setup`,
                # `property_creation_insert` and `master_import_insert` accept it only for an inactive placeholder of
                # this organization that the marker names together with this row. A contact data grant also keeps
                # its grantee, its revocation and the time it was made, which the marker of that row opens.
                # Name even the administrator's own reserve entries and every payout with cost evidence.
                # Their guards defer order-dependent checks until the complete history is available.
                marker = archived_actor_marker(name, row, auth.user_id)
                if marker:
                    await db.execute(text('SELECT set_config(:setting,:marker,true)'),
                                     {'setting': marker[0], 'marker': marker[1]})
                with refuse_database_error(WRITE_REFUSAL, name, original, entities[name]):
                    written = await db.execute(text(f'INSERT INTO public."{name}" ({columns}) SELECT {projection} '
                        f'FROM json_populate_record(NULL::public."{name}",CAST(:row AS json)) v'),
                        {'row': json_bytes(row).decode()})
                counts[name] += written.rowcount
                if marker:
                    await db.execute(text("SELECT set_config(:setting,'',true)"), {'setting': marker[0]})
                if scope_column:
                    await db.execute(text("SELECT set_config('app.current_scope_id',:scope,true)"),
                        {'scope': previous_scope or ''})
                if name == 'payment' and original.get('id') in reversals:
                    # The one change the payment immutability trigger allows on a booked row.
                    archived_payment_id = reversals[original['id']]
                    archived_payment = {'id': archived_payment_id}
                    with refuse_database_error('Die Stornoverknüpfung konnte nicht wiederhergestellt werden.',
                                               name, archived_payment, entities[name]):
                        linked = await db.execute(text('UPDATE public.payment SET reversed_by_id=:storno '
                            'WHERE organization_id=:org AND id=:original'),
                            {'storno': uuid.UUID(flat[original['id']]), 'original': uuid.UUID(flat[archived_payment_id]),
                             'org': auth.organization_id})
                    if linked.rowcount != 1:
                        refuse('Die Stornoverknüpfung konnte nicht wiederhergestellt werden.',
                               code='IMPORT_PAYMENT_REVERSAL_CHAIN',
                               **archive_write_details(name, archived_payment, entities[name]))
        if unresolved:
            refuse('Das Archiv enthält zyklische oder nicht auflösbare Abhängigkeiten.')
        payouts = [row['id'] for row in entities.get('payment', []) if row.get('reserve_cost_entry_id')]
        if entities.get('reserve_ledger_entry') or entities.get('settlement_run') or payouts:
            await check_reserve_history(ReserveLedgerRepository(db, auth.organization_id), id_map, payouts, entities)
        source_ids = {name: {id_map[name][r['id']]: r.get('source_id', r['id']) for r in rows if r.get('id')}
                      for name, rows in entities.items() if name in id_map}
        with refuse_database_error('Der Abschluss des Archivimports konnte nicht protokolliert werden.'):
            await db.execute(text('''INSERT INTO audit_event(organization_id,actor_user_id,entity_type,entity_id,action,payload_diff,occurred_at)
              VALUES (:org,:actor,'organization',:org,'organization.import.completed',CAST(:payload AS jsonb),clock_timestamp())'''),
              {'org': auth.organization_id, 'actor': auth.user_id, 'payload': json_bytes({'source_ids': source_ids, 'row_counts': counts}).decode()})
        # Resolve deferred integrity failures while admission still excludes other writers.
        with refuse_database_error('Die abschließende Integritätsprüfung des Archivimports ist fehlgeschlagen.'):
            await db.execute(text('SET CONSTRAINTS ALL IMMEDIATE'))
        return {'row_counts': counts, 'id_map': id_map}

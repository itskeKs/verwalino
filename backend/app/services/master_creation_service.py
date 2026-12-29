"""Canonical master-data creation shared by single-record and CSV APIs."""
from __future__ import annotations
import hashlib
import json
import uuid
import re
from decimal import Decimal
from fastapi import HTTPException
from pydantic import BaseModel, Field, StrictInt, StrictStr, field_validator
from sqlalchemy import text
from sqlalchemy.ext.asyncio import AsyncSession
from app.core.iban import validate_person_iban
from app.core.mea_notation import THOUSANDS_NOTATION
from app.core.unit_numbers import normalize_unit_number
from app.declarations.review_schemas import NewPropertyAudience
from app.services.property_data_domain_service import PropertyDataDomainService
from app.services.property_master_service import require_property_master
from app.services.person_source_access import require_contact_creation
from app.repositories.property_creation_repo import PropertyCreationRepository
from app.repositories.property_repo import PropertyRepository
from app.repositories.unit_repo import UnitRepository
from app.repositories.person_repo import PersonRepository
from app.models.property import Property
from app.models.unit import Unit
from app.models.person import Person
from app.services.quota_service import require_counts
from app.services.sepa_export import validate_bic

from app.engine.fristen import FederalState


ZIP_CODE_PATTERN = re.compile(r"[0-9]{5}")
ZIP_CODE_MESSAGE = "PLZ ungültig: Eine Postleitzahl besteht aus fünf Ziffern, zum Beispiel 10115."


def clean_zip_code(value: str | None) -> str:
    """The postal code of a property as it is stored: trimmed, five digits, or empty when none is known."""
    cleaned = (value or "").strip()
    if cleaned and ZIP_CODE_PATTERN.fullmatch(cleaned) is None:
        raise HTTPException(422, {"code": "property_zip_code_invalid", "field": "zip_code", "message": ZIP_CODE_MESSAGE})
    return cleaned


# A person has no country field, so the property's five digits would refuse foreign addresses.
PERSON_ZIP_PATTERN = re.compile(r"(?=[^0-9]*[0-9])[A-Za-z0-9 -]+")
PERSON_ZIP_MESSAGE = ("PLZ ungültig: Eine Postleitzahl enthält mindestens eine Ziffer und nur Buchstaben, Ziffern, "
                      "Leerzeichen und Bindestriche, zum Beispiel 10115.")
PERSON_BIC_MESSAGE = "BIC ungültig: Eine BIC hat 8 oder 11 Zeichen, zum Beispiel COBADEFFXXX."


def person_refusal(field: str, value: str | None) -> str | None:
    """Why a person's postal code, IBAN or BIC cannot be stored; an empty value is allowed."""
    if not value or not value.strip():
        return None
    if field == "zip_code":
        return None if PERSON_ZIP_PATTERN.fullmatch(value.strip()) else PERSON_ZIP_MESSAGE
    if field == "iban":
        try:
            validate_person_iban(value)
        except ValueError as exc:
            return str(exc)
    if field == "bic":
        try:
            validate_bic(value)
        except ValueError:
            return PERSON_BIC_MESSAGE
    return None


def require_person_values(values: dict[str, str | None]) -> None:
    for field, value in values.items():
        if message := person_refusal(field, value):
            raise HTTPException(422, {"code": f"person_{field}_invalid", "field": field, "message": message})


class PropertyFacts(BaseModel):
    federal_state: FederalState | None = None
    construction_year: StrictInt | None = Field(default=None, ge=1, le=9999)
    total_area: StrictStr | None = None

    @field_validator("total_area")
    @classmethod
    def validate_total_area(cls, value):
        if value is None:
            return None
        if not re.fullmatch(r"[0-9]+(?:\.[0-9]{1,2})?", value):
            raise ValueError("total_area must be a plain nonnegative decimal with at most two fractional digits")
        if Decimal(value) >= Decimal("1000000000000"):
            raise ValueError("total_area exceeds NUMERIC(14,2)")
        return value


class PropertyCreate(PropertyFacts):
    name: str
    street: str = ""
    zip_code: str = ""
    city: str = ""
    management_type: str
    fiscal_year_start_month: int = 1
    mea_denominator: int | None = Field(default=None, ge=1, le=1_000_000_000_000)
    data_audience: NewPropertyAudience | None = None


class UnitCreate(BaseModel):
    property_id: str
    number: str
    location: str = ""
    area: str | None = None
    heated_area: str | None = None
    usage_type: str
    mea: str | None = None
    building_part: str = ""


class PersonCreate(BaseModel):
    first_name: str = ""
    last_name: str
    company_name: str | None = None
    email: str | None = None
    phone: str | None = None
    street: str = ""
    zip_code: str = ""
    city: str = ""
    iban: str | None = None
    bic: str | None = None
    bank_name: str | None = None


async def create_property(db, auth, body: PropertyCreate, idempotency_key=None):
    _validate_management_type(body.management_type)
    zip_code = clean_zip_code(body.zip_code)
    repo = PropertyRepository(db, auth.organization_id)
    mode = await db.scalar(text('SELECT property_source_security_mode(:org)'), {'org':auth.organization_id})
    if mode == 'PAUSED':
        raise HTTPException(404, 'Das Anlegen von Objekten ist derzeit pausiert.')
    if mode != 'PREPARATION' and body.data_audience is None:
        raise HTTPException(422, 'Für neue Objekte muss ausdrücklich eine Datenfreigabe festgelegt werden.')
    if body.data_audience is not None and idempotency_key is None:
        raise HTTPException(422, 'Für diese Anfrage fehlt der Wiederholungsschlüssel. Bitte laden Sie die Seite neu.')
    # Keep existing receipt digests stable when callers omit the new facts.
    payload = body.model_dump(mode='json', exclude={
        field for field in ("construction_year", "total_area", "federal_state") if field not in body.model_fields_set
    })
    if body.data_audience is not None:
        for grant in payload['data_audience']['grants']:
            grant['capabilities'] = sorted(grant['capabilities'])
        payload['data_audience']['grants'].sort(key=lambda grant: grant['user_id'])
    receipts = PropertyCreationRepository(db, auth.organization_id, auth.user_id)
    digest = hashlib.sha256(json.dumps(payload, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
    if idempotency_key is not None:
        receipt = await receipts.get(idempotency_key)
        if receipt and receipt['request_digest'] != digest:
            raise HTTPException(409, 'Dieser Vorgang wurde bereits mit anderen Angaben gesendet. Bitte laden Sie die Seite neu und prüfen Sie den aktuellen Stand.')
        prior = receipt['property_id'] if receipt else None
        if prior:
            await require_property_master(db, auth.organization_id, prior)
            saved = await repo.get_by_id(prior)
            if saved is None:
                raise HTTPException(404, 'Objekt nicht gefunden oder nicht zugänglich.')
            return saved
    await require_counts(db, auth.organization_id, properties=1)
    property_id = uuid.uuid4()
    if body.data_audience is not None:
        await PropertyDataDomainService(db, auth).prepare_new_audience(property_id, body.data_audience)
    prop = Property(
        id=property_id,
        name=body.name,
        street=body.street,
        zip_code=zip_code,
        city=body.city,
        management_type=body.management_type,
        fiscal_year_start_month=body.fiscal_year_start_month,
        federal_state=body.federal_state,
        construction_year=body.construction_year,
        total_area=Decimal(body.total_area) if body.total_area is not None else None,
        mea_denominator=body.mea_denominator,
        mea_scale_status=("CONFIRMED" if body.mea_denominator is not None else "LEGACY_UNCONFIRMED"),
    )
    prop = await repo.create(prop)
    if idempotency_key is not None:
        await receipts.record(idempotency_key, digest, prop.id)
    return prop


def parse_unit_area(value: str, field: str) -> Decimal:
    """Parse an exact unit area within the same bounds as master-data import."""
    normalized = value.strip().replace(",", ".")
    if re.fullmatch(r"[0-9]+(?:\.[0-9]{1,2})?", normalized):
        amount = Decimal(normalized)
        if amount <= Decimal("99999999.99"):
            return amount
    label = "Fläche" if field == "area" else "Beheizte Fläche"
    raise HTTPException(422, detail={
        "code": f"invalid_unit_{field}",
        "message": f"{label}: Bitte eine Zahl wie 75,50 mit höchstens zwei Nachkommastellen eingeben.",
    })


async def create_unit(db, auth, body: UnitCreate):
    property_id = uuid.UUID(body.property_id)
    if await PropertyRepository(db, auth.organization_id).get_by_id(property_id) is None:
        raise HTTPException(404, "Objekt nicht gefunden.")
    await require_property_master(db, auth.organization_id, property_id)
    _validate_usage_type(body.usage_type)
    await require_counts(db, auth.organization_id, units=1)
    repo = UnitRepository(db, auth.organization_id)
    mea = _parse_mea_numerator(body.mea) if body.mea is not None else None
    prop = await lock_unit_property(db, auth.organization_id, property_id)
    if mea is not None:
        _require_confirmed_mea_scale(prop)
        units = await repo.list_by_property_for_update(property_id)
        _validate_mea_total(mea, prop, units)
    await require_available_unit_number(repo, property_id, body.number)
    unit = Unit(
        property_id=property_id,
        number=body.number,
        location=body.location,
        area=parse_unit_area(body.area, "area") if body.area else None,
        heated_area=parse_unit_area(body.heated_area, "heated_area") if body.heated_area else None,
        usage_type=body.usage_type,
        mea=mea,
        building_part=body.building_part,
    )
    unit = await repo.create(unit)
    return unit


async def create_person(db, auth, body: PersonCreate):
    repo = PersonRepository(db, auth.organization_id)
    await require_contact_creation(db, auth.organization_id)
    require_person_values({"zip_code": body.zip_code, "iban": body.iban, "bic": body.bic})
    person = Person(
        first_name=body.first_name,
        last_name=body.last_name,
        company_name=body.company_name,
        email=body.email,
        phone=body.phone,
        street=body.street,
        zip_code=body.zip_code,
        city=body.city,
    )
    if body.iban is not None:
        person.iban = body.iban
    if body.bic is not None:
        person.bic = body.bic
    if body.bank_name is not None:
        person.bank_name = body.bank_name

    person = await repo.create(person)
    return person


def _validate_management_type(mt: str) -> None:
    if mt not in ("MIET", "WEG", "SEV", "MISCH"):
        raise HTTPException(status_code=422, detail="Die Verwaltungsart ist ungültig. Erlaubt sind MIET, WEG, SEV und MISCH.")


def _validate_usage_type(ut: str) -> None:
    if ut not in ("WOHNUNG", "GEWERBE", "STELLPLATZ", "SONSTIGE"):
        raise HTTPException(status_code=422, detail="Die Nutzungsart ist ungültig. Erlaubt sind WOHNUNG, GEWERBE, STELLPLATZ und SONSTIGE.")


def _parse_mea_numerator(value: str) -> Decimal:
    """A unit's MEA is a whole number written in ASCII digits; surrounding spaces are trimmed (#1058).

    `Decimal` would read "1.000", which a German user means as one thousand, as 1, and accepts a sign, an exponent,
    underscores and other digits too. A text that looks like a thousands notation is refused with a sentence that
    names the number without dots; every other text that is not plain digits keeps the code the unit form always had.
    """
    typed = value.strip()
    if THOUSANDS_NOTATION.fullmatch(typed):
        raise HTTPException(status_code=422, detail={
            "code": "unit_mea_thousands_dot",
            "message": f"Der MEA-Anteil „{typed}“ enthält einen Punkt. "
                       f"Schreiben Sie ihn als ganze Zahl ohne Punkt: {typed.replace('.', '')}.",
        })
    if not re.fullmatch(r"[0-9]+", typed):
        raise HTTPException(status_code=422, detail={
            "code": "MEA_MUST_BE_INTEGER",
            "message": "Der MEA-Anteil muss eine ganze Zahl sein, die nur aus Ziffern besteht, zum Beispiel 250.",
        })
    return Decimal(typed)


async def lock_unit_property(
    db: AsyncSession,
    org_id: uuid.UUID,
    property_id: uuid.UUID,
) -> Property:
    # Serialize number and MEA writes before reading the property's other units.
    property_repo = PropertyRepository(db, org_id)
    prop = await property_repo.get_by_id_for_update(property_id)
    if prop is None:
        raise HTTPException(status_code=404, detail="Objekt nicht gefunden.")
    return prop


async def require_available_unit_number(
    repo: UnitRepository, property_id: uuid.UUID, number: str, *, exclude_unit_id: uuid.UUID | None = None,
) -> None:
    """Check a proposed number after locking its authorized property."""
    proposed = normalize_unit_number(number)
    numbers = await repo.list_numbers_by_property(property_id, exclude_unit_id=exclude_unit_id)
    if any(normalize_unit_number(existing) == proposed for existing in numbers):
        raise HTTPException(status_code=409, detail={
            "code": "duplicate_unit_number",
            "message": "Eine Einheit mit dieser Nummer gibt es in diesem Objekt schon.",
        })


def _require_confirmed_mea_scale(prop: Property) -> None:
    if prop.mea_scale_status != "CONFIRMED" or prop.mea_denominator is None:
        raise HTTPException(
            status_code=409,
            detail="Bitte bestätigen Sie die MEA-Skala des Objekts, bevor Sie MEA-Anteile speichern.",
        )


def _validate_mea_total(
    proposed: Decimal,
    prop: Property,
    units: list[Unit] | tuple[Unit, ...],
    *,
    replacing_unit: Unit | None = None,
) -> None:
    denominator = Decimal(prop.mea_denominator)
    if proposed > denominator:
        raise HTTPException(status_code=422, detail={
            "code": "MEA_EXCEEDS_DENOMINATOR",
            "message": "Der MEA-Anteil ist größer als der Nenner der MEA-Skala des Objekts. "
                       "Bitte geben Sie einen kleineren Anteil ein.",
        })
    total = sum((unit.mea or Decimal(0) for unit in units), Decimal(0))
    if replacing_unit is not None and replacing_unit.mea is not None:
        total -= replacing_unit.mea
    if total + proposed > denominator:
        raise HTTPException(status_code=409, detail={
            "code": "MEA_TOTAL_EXCEEDS_DENOMINATOR",
            "message": "Die MEA-Anteile aller Einheiten wären zusammen größer als der Nenner der MEA-Skala. "
                       "Bitte prüfen Sie die Anteile.",
        })

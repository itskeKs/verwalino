"""Administrative preparation; no implicit source or financial entitlement."""
from datetime import datetime, timezone
from fastapi import HTTPException
from sqlalchemy import func, select, text
from app.models.person import Person
from app.models.person_data_domain import PersonDataDomain, PersonDataGrant
from app.schemas.person_data_domain import DomainCreate, DomainOut, DataGrantCreate
from app.services.authorization_service import AuthorizationService

# What a person sees of a domain is the name of its contact, read at the moment of the request with the reader's own right to
# the contact (row-level security of `person`). The stored label carries the contact's id and no name; it stays as it is, in the
# database and in the export. Who may see the domain but not the contact reads this instead:
UNREADABLE_CONTACT = 'Kontakt ohne Leserecht'
CONTACT_LABEL = func.coalesce(
    select(func.coalesce(func.nullif(func.trim(Person.company_name), ''),
                         func.nullif(func.trim(func.concat(Person.first_name, ' ', Person.last_name)), '')))
    .where(Person.organization_id == PersonDataDomain.organization_id, Person.id == PersonDataDomain.person_id)
    .correlate(PersonDataDomain).scalar_subquery(), UNREADABLE_CONTACT)


class PersonDataDomainService(AuthorizationService):
    async def shown(self, rows):
        """The domains as answered: each under the name of its contact."""
        names = dict((await self.session.execute(select(PersonDataDomain.id, CONTACT_LABEL).where(
            PersonDataDomain.organization_id == self.auth.organization_id,
            PersonDataDomain.id.in_([row.id for row in rows])))).all()) if rows else {}
        return [DomainOut.model_validate(row).model_copy(update={'label': names.get(row.id, UNREADABLE_CONTACT)}) for row in rows]

    async def get(self, domain_id):
        row = await self.session.scalar(select(PersonDataDomain).where(
            PersonDataDomain.organization_id == self.auth.organization_id, PersonDataDomain.id == domain_id))
        if row is None:
            raise HTTPException(404,'Datenbereich nicht gefunden oder nicht zugänglich.')
        return row

    async def create(self, command: DomainCreate, key):
        await self._require_administration()
        previous = await self.session.scalar(select(PersonDataDomain).where(
            PersonDataDomain.organization_id == self.auth.organization_id,
            PersonDataDomain.created_by == self.auth.user_id, PersonDataDomain.request_key == key))
        if previous:
            if any(getattr(previous, field) != getattr(command, field) for field in DomainCreate.model_fields):
                raise HTTPException(409,'Dieser Vorgang wurde bereits mit anderen Angaben gesendet. Bitte laden Sie die Seite neu und prüfen Sie den aktuellen Stand.')
            return previous
        if not await self.session.scalar(text('SELECT person_data_setup_target_exists(:org,:person)'),
                {'org':self.auth.organization_id,'person':command.person_id}):
            raise HTTPException(404,'Kontakt nicht gefunden oder nicht zugänglich.')
        if await self.session.scalar(select(PersonDataDomain.id).where(
                PersonDataDomain.organization_id == self.auth.organization_id, PersonDataDomain.person_id == command.person_id)):
            raise HTTPException(409,'Dieser Kontakt hat bereits einen Datenbereich. Die Zuordnung ist dauerhaft.')
        row = PersonDataDomain(organization_id=self.auth.organization_id,created_by=self.auth.user_id,
                                 request_key=key,**command.model_dump())
        self.session.add(row)
        await self.session.flush()
        return row

    async def grant_data(self, domain_id, command: DataGrantCreate, key):
        await self._require_administration()
        await self.get(domain_id)
        previous = await self.session.scalar(select(PersonDataGrant).where(
            PersonDataGrant.organization_id == self.auth.organization_id,
            PersonDataGrant.granted_by == self.auth.user_id, PersonDataGrant.request_key == key))
        if previous:
            if (previous.domain_id != domain_id or previous.user_id != command.user_id
                    or set(previous.capabilities) != command.capabilities or previous.reason_code != command.reason_code
                    or previous.expires_at != command.expires_at):
                raise HTTPException(409,'Dieser Vorgang wurde bereits mit anderen Angaben gesendet. Bitte laden Sie die Seite neu und prüfen Sie den aktuellen Stand.')
            return previous
        if command.expires_at is not None and command.expires_at <= datetime.now(timezone.utc):
            raise HTTPException(422,'Der Ablaufzeitpunkt der Freigabe muss in der Zukunft liegen.')
        if not await self.session.scalar(text('SELECT EXISTS(SELECT 1 FROM membership m JOIN "user" u ON u.organization_id=m.organization_id AND u.id=m.user_id WHERE m.organization_id=:org AND m.user_id=:user AND u.is_active)'),
            {'org':self.auth.organization_id,'user':command.user_id}):
            raise HTTPException(404,'Aktives Teammitglied nicht gefunden.')
        if await self.session.scalar(select(PersonDataGrant.id).where(
                PersonDataGrant.organization_id == self.auth.organization_id, PersonDataGrant.domain_id == domain_id,
                PersonDataGrant.user_id == command.user_id, PersonDataGrant.revoked_at.is_(None))):
            raise HTTPException(409,'Für dieses Teammitglied gibt es bereits eine nicht widerrufene Freigabe. Bitte widerrufen Sie diese, bevor Sie eine neue erteilen.')
        row = PersonDataGrant(organization_id=self.auth.organization_id,domain_id=domain_id,
            granted_by=self.auth.user_id,request_key=key,**command.model_dump(exclude={'capabilities'}),
            capabilities=sorted(command.capabilities))
        self.session.add(row)
        await self.session.flush()
        return row

    async def revoke_data(self, domain_id, grant_id):
        await self._require_administration()
        row = await self.session.scalar(select(PersonDataGrant).where(
            PersonDataGrant.organization_id == self.auth.organization_id, PersonDataGrant.domain_id == domain_id,
            PersonDataGrant.id == grant_id).with_for_update())
        if row is None:
            raise HTTPException(404,'Freigabe nicht gefunden.')
        if row.revoked_at is not None:
            return
        await self.session.execute(text('UPDATE person_data_grant SET revoked_at=clock_timestamp(),revoked_by=:actor WHERE organization_id=:org AND id=:grant'),
            {'actor':self.auth.user_id,'org':self.auth.organization_id,'grant':grant_id})

"""The walk along a receipt's chain of cost corrections ends, also on corrupted data (issue #947).

A new receipt version goes to the last item of the chain of ``superseded_by_id`` pointers that starts at the receipt's cost item
(``InvoiceDocumentService._correction_end``). No database rule forbids a pointer that leads back into the chain, and the walk
holds a row lock for every item it reads: it must refuse such a chain instead of walking it for ever. Nothing here needs the
database; the locking read is replaced by a stub that counts its calls.
"""
import uuid
from types import SimpleNamespace

import pytest
from fastapi import HTTPException

from app.services.invoice_document_service import InvoiceDocumentService

pytestmark = pytest.mark.no_db

# A walk that is still going after this many reads of a chain of three items does not end by itself.
MOST_READS = 20


class Costs:
    """Cost items that point at each other as ``links`` says (index -> index of the item it was replaced by)."""

    def __init__(self, links: dict[int, int | None]):
        self.items = [SimpleNamespace(id=uuid.uuid4(), superseded_by_id=None) for _ in links]
        for index, target in links.items():
            self.items[index].superseded_by_id = None if target is None else self.items[target].id
        self.reads = 0

    async def lock(self, cost_id):
        self.reads += 1
        assert self.reads <= MOST_READS, "the walk along the correction chain does not end"
        return next(item for item in self.items if item.id == cost_id)

    def service(self) -> InvoiceDocumentService:
        service = InvoiceDocumentService(None, uuid.uuid4(), uuid.uuid4())
        service._lock_cost = self.lock
        return service


@pytest.mark.asyncio
@pytest.mark.parametrize("links", [
    pytest.param({0: None}, id="no correction"),
    pytest.param({0: 1, 1: None}, id="one correction"),
    pytest.param({0: 1, 1: 2, 2: None}, id="two corrections"),
])
async def test_the_walk_ends_on_the_last_item_of_a_sound_chain(links):
    costs = Costs(links)
    end = await costs.service()._correction_end(costs.items[0])
    assert end is costs.items[len(links) - 1]
    assert costs.reads == len(links) - 1


@pytest.mark.asyncio
@pytest.mark.parametrize("links", [
    pytest.param({0: 0}, id="an item that points at itself"),
    pytest.param({0: 1, 1: 0}, id="a loop of two items"),
    pytest.param({0: 1, 1: 2, 2: 1}, id="a loop behind a sound start"),
])
async def test_a_chain_that_leads_back_into_itself_is_refused_in_german(links):
    costs = Costs(links)
    with pytest.raises(HTTPException) as refused:
        await costs.service()._correction_end(costs.items[0])
    assert refused.value.status_code == 409
    detail = refused.value.detail
    # A caller classifies by the code; a person reads the German text, which says nothing of ids or tables.
    assert detail["code"] == "cost_correction_chain_broken"
    assert "Korrekturkette" in detail["message"] and "nichts geändert" in detail["message"]
    assert not any(str(item.id) in detail["message"] for item in costs.items)
    assert costs.reads <= len(links)

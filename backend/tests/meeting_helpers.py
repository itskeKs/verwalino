"""Register entries that the API no longer writes, for tests of what older data still does."""
from contextlib import closing

import psycopg2

from tests.conftest import MIGRATOR_SYNC_URL

LEGACY_ENTRY = """INSERT INTO resolution_register_entry (id, organization_id, property_id, sequence_number,
        resolution_date, entry_date, location, wording, resolution_id)
    SELECT gen_random_uuid(), r.organization_id, m.property_id,
           (SELECT COALESCE(max(e.sequence_number), 0) + 1 FROM resolution_register_entry e
             WHERE e.organization_id = r.organization_id AND e.property_id = m.property_id),
           m.meeting_date, current_date, m.location, r.wording, r.id
      FROM resolution r JOIN owners_meeting m ON m.id = r.meeting_id
     WHERE r.id = %s"""


def enter_while_planned(resolution_id):
    """Enter a resolution of a still planned meeting, as the register accepted it before it needed a held one."""
    with closing(psycopg2.connect(MIGRATOR_SYNC_URL)) as connection, connection, connection.cursor() as cursor:
        cursor.execute(LEGACY_ENTRY, (str(resolution_id),))
        assert cursor.rowcount == 1

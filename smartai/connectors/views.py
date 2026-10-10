"""Every view over the shared connection tables, per connection type.

The pipelines' sinks, the API's warehouse and the migration all create them
through :func:`view_statements`, so they never disagree on what exists.
"""

from __future__ import annotations

from smartai.connectors.dhis2.schema import VIEW_NAMES as DHIS2_VIEWS
from smartai.connectors.dhis2.schema import view_statements as dhis2_views
from smartai.connectors.fhir.schema import VIEW_NAMES as FHIR_VIEWS
from smartai.connectors.fhir.schema import view_statements as fhir_views
from smartai.connectors.hl7.schema import VIEW_NAMES as HL7_VIEWS
from smartai.connectors.hl7.schema import view_statements as hl7_views

#: Names no HTTP connection's mapped view may take.
VIEW_NAMES: tuple[str, ...] = (*DHIS2_VIEWS, *FHIR_VIEWS, *HL7_VIEWS)


def view_statements(database: str, data_table: str, metadata_table: str) -> tuple[str, ...]:
    return (
        *dhis2_views(database, data_table, metadata_table),
        *fhir_views(database, data_table, metadata_table),
        *hl7_views(database, data_table, metadata_table),
    )

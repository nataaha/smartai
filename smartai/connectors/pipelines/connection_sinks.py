"""The sinks every connection pipeline (DHIS2, HTTP, FHIR) writes through: the shared
ClickHouse data and metadata tables (see :mod:`smartai.connectors.tables`), and
the Typesense search index."""

from __future__ import annotations

from typing import Callable, Optional, Sequence

from smartai.connectors.pipelines.clickhouse_sink import ClickHouseTableSink
from smartai.connectors.search_index import TypesenseIndexSink
from smartai.connectors.tables import (
    DATA_COLUMNS,
    METADATA_COLUMNS,
    connections_table_ddl,
    data_row,
    data_table_ddl,
    metadata_row,
    metadata_table_ddl,
)
from smartai.connectors.views import view_statements
from smartai.core.settings import Settings


def connections_database(settings: Settings) -> str:
    return settings.connections.database or settings.clickhouse.database


def shared_statements(settings: Settings) -> Callable[[str, str], Sequence[str]]:
    """Everything besides the sink's own table: the other shared tables and the
    views over them. ClickHouse checks a view's tables exist when it is created, so
    whichever sink starts first creates all of them."""
    c = settings.connections

    def statements(database: str, _table: str) -> Sequence[str]:
        return (
            connections_table_ddl(database, c.connections_table),
            data_table_ddl(database, c.data_table),
            metadata_table_ddl(database, c.metadata_table),
            *view_statements(database, c.data_table, c.metadata_table),
        )

    return statements


def data_sink(settings: Settings) -> ClickHouseTableSink:
    return ClickHouseTableSink(
        table=settings.connections.data_table,
        columns=DATA_COLUMNS,
        ddl=data_table_ddl,
        row_builder=data_row,
        extra_statements=shared_statements(settings),
        database=connections_database(settings),
        app_settings=settings,
    )


def metadata_sink(settings: Settings) -> ClickHouseTableSink:
    return ClickHouseTableSink(
        table=settings.connections.metadata_table,
        columns=METADATA_COLUMNS,
        ddl=metadata_table_ddl,
        row_builder=metadata_row,
        extra_statements=shared_statements(settings),
        database=connections_database(settings),
        app_settings=settings,
    )


def index_sink(settings: Settings) -> Optional[TypesenseIndexSink]:
    """`None` when no Typesense (`search:`) is configured."""
    if settings.search is None:
        return None
    return TypesenseIndexSink(settings.search, settings.connections.search_collection)

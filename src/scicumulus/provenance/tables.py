"""The provenance schema: the original catalog in ``public`` and one table per relation.

Table and column names, status values and the ``'T'``/``'F'`` flags are those of the
original (``legacy/database/frigga-chiron.sql``), so queries written for it keep working.
Differences are listed in ``docs/MIGRATION.md`` under "Schema changes".
"""

from __future__ import annotations

from datetime import UTC, datetime
from typing import Any

from sqlalchemy import (
    BigInteger,
    Column,
    DateTime,
    Dialect,
    Double,
    ForeignKey,
    ForeignKeyConstraint,
    Index,
    Integer,
    MetaData,
    PrimaryKeyConstraint,
    String,
    Table,
    Text,
    TypeDecorator,
    UniqueConstraint,
)

from scicumulus.model import FieldType

CATALOG = "public"

NAMING = {
    "ix": "ix_%(table_name)s_%(column_0_N_name)s",
    "uq": "uq_%(table_name)s_%(column_0_N_name)s",
    "fk": "fk_%(table_name)s_%(column_0_N_name)s",
    "pk": "pk_%(table_name)s",
}


class UtcDateTime(TypeDecorator[datetime]):
    """``timestamp with time zone``, stored in UTC and always read back as an aware datetime."""

    impl = DateTime(timezone=True)
    cache_ok = True

    def process_bind_param(self, value: datetime | None, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        if value.tzinfo is None:
            raise ValueError("naive datetime: pass an aware datetime (UTC)")
        return value.astimezone(UTC)

    def process_result_value(self, value: Any, dialect: Dialect) -> datetime | None:
        if value is None:
            return None
        when: datetime = datetime.fromisoformat(value) if isinstance(value, str) else value
        return when.replace(tzinfo=UTC) if when.tzinfo is None else when.astimezone(UTC)


class Flag(TypeDecorator[bool]):
    """The original's ``character(1)`` flags: ``'T'`` or ``'F'``."""

    impl = String(1)
    cache_ok = True

    def process_bind_param(self, value: bool | None, dialect: Dialect) -> str | None:
        return None if value is None else ("T" if value else "F")

    def process_result_value(self, value: str | None, dialect: Dialect) -> bool | None:
        return None if value is None else value.upper() == "T"


def _fk(target: str) -> ForeignKey:
    return ForeignKey(f"{CATALOG}.{target}", onupdate="CASCADE", ondelete="CASCADE")


metadata = MetaData(schema=CATALOG, naming_convention=NAMING)

# -- conceptual workflow (written by setup) ---------------------------------------------------
cworkflow = Table(
    "cworkflow",
    metadata,
    Column("wkfid", Integer, primary_key=True, autoincrement=False),
    Column("tag", Text, nullable=False, unique=True),
    Column("description", Text),
)

cactivity = Table(
    "cactivity",
    metadata,
    Column("actid", Integer, primary_key=True, autoincrement=False),
    Column("wkfid", Integer, _fk("cworkflow.wkfid"), nullable=False, index=True),
    Column("tag", Text, nullable=False),
    Column("atype", Text, nullable=False),
    Column("description", Text),
    Column("activation", Text),
    Column("extractor", Text),
    Column("constrained", String(1)),
    Column("templatedir", Text),
)

crelation = Table(
    "crelation",
    metadata,
    Column("relid", Integer, primary_key=True, autoincrement=False),
    Column("actid", Integer, _fk("cactivity.actid"), nullable=False, index=True),
    Column("rtype", Text),
    Column("rname", Text),
    Column("dependency", Integer, _fk("cactivity.actid")),
)

cfield = Table(
    "cfield",
    metadata,
    Column("fname", Text, nullable=False),
    Column("relid", Integer, _fk("crelation.relid"), nullable=False),
    Column("ftype", Text, nullable=False),
    Column("decimalplaces", Integer),
    Column("fileoperation", Text),
    Column("instrumented", Text),
    PrimaryKeyConstraint("relid", "fname"),
)

coperand = Table(
    "coperand",
    metadata,
    Column("opid", Integer, primary_key=True, autoincrement=False),
    Column("actid", Integer, _fk("cactivity.actid"), nullable=False, index=True),
    Column("oname", Text),
    Column("numericvalue", Double),
    Column("textvalue", Text),
)

# -- executions -------------------------------------------------------------------------------
eworkflow = Table(
    "eworkflow",
    metadata,
    Column("ewkfid", Integer, primary_key=True, autoincrement=False),
    Column("tagexec", Text, nullable=False),
    Column("expdir", Text),
    Column("wfdir", Text),
    Column("tag", Text, _fk("cworkflow.tag"), nullable=False),
    Column("maximumfailures", Integer),
    Column("userinteraction", Flag, server_default="F"),
    Column("reliability", Double),
    Column("redundancy", Flag, server_default="F"),
    UniqueConstraint("tag", "tagexec"),
)

emachine = Table(
    "emachine",
    metadata,
    Column("machineid", Integer, primary_key=True, autoincrement=False),
    Column("hostname", Text, nullable=False),
    Column("address", Text),
    Column("mflopspersecond", Double),
)

eactivity = Table(
    "eactivity",
    metadata,
    Column("actid", Integer, primary_key=True, autoincrement=False),
    Column("wkfid", Integer, _fk("eworkflow.ewkfid"), nullable=False, index=True),
    Column("tag", Text, nullable=False),
    Column("status", Text),
    Column("starttime", UtcDateTime),
    Column("endtime", UtcDateTime),
    Column("cactid", Integer, _fk("cactivity.actid")),
    Column("templatedir", Text),
)

eactivation = Table(
    "eactivation",
    metadata,
    Column("taskid", Integer, primary_key=True, autoincrement=False),
    Column("actid", Integer, _fk("eactivity.actid"), nullable=False),
    Column("machineid", Integer, _fk("emachine.machineid")),
    Column("exitstatus", Integer),
    Column("commandline", Text),
    Column("workspace", Text),
    Column("failure_tries", Integer),
    Column("terr", Text),
    Column("tout", Text),
    Column("starttime", UtcDateTime),
    Column("endtime", UtcDateTime),
    Column("status", Text),
    Column("extractor", Text),
    Column("constrained", Flag, server_default="F"),
    Column("templatedir", Text),
    Index(None, "actid", "status"),
)

efile = Table(
    "efile",
    metadata,
    Column("fileid", Integer, primary_key=True, autoincrement=False),
    Column("actid", Integer, _fk("eactivity.actid"), nullable=False, index=True),
    Column("taskid", Integer, _fk("eactivation.taskid"), index=True),
    Column("ftemplate", Flag, server_default="F"),
    Column("finstrumented", Flag, server_default="F"),
    Column("fdir", Text),
    Column("fname", Text),
    Column("fsize", BigInteger),
    Column("fdata", UtcDateTime),
    Column("foper", Text),
    Column("fieldname", Text),
)

ekeyspace = Table(
    "ekeyspace",
    metadata,
    Column("taskid", Integer, _fk("eactivation.taskid"), nullable=False),
    Column("actid", Integer, nullable=False),
    Column("relationname", Text, nullable=False),
    Column("iik", Integer),
    Column("fik", Integer),
    Column("relationtype", Text),
    PrimaryKeyConstraint("taskid", "actid", "relationname"),
)

# -- additions (not in the original) -------------------------------------------------------------
eactivation_attempt = Table(
    "eactivation_attempt",
    metadata,
    Column("taskid", Integer, _fk("eactivation.taskid"), nullable=False),
    Column("attempt", Integer, nullable=False),
    Column("machineid", Integer, _fk("emachine.machineid")),
    Column("worker", Text),
    Column("slot", Integer),
    Column("starttime", UtcDateTime),
    Column("endtime", UtcDateTime),
    Column("exitstatus", Integer),
    Column("outcome", Text),
    Column("error", Text),
    PrimaryKeyConstraint("taskid", "attempt"),
)

scicumulus_sequence = Table(
    "scicumulus_sequence",
    metadata,
    Column("name", Text, primary_key=True),
    Column("last_value", BigInteger, nullable=False),
)


# -- relation tables ----------------------------------------------------------------------------
SQL_TYPES = {FieldType.FLOAT: Double, FieldType.STRING: Text, FieldType.FILE: Text}


def relation_table(
    metadata: MetaData,
    schema: str,
    name: str,
    fields: list[tuple[str, FieldType]],
    *,
    output: bool,
    references: str | None = None,
) -> Table:
    """The table of one relation, as the original Setup created it.

    An input relation is ``(ewkfid, ik, fields…)`` keyed by ``(ewkfid, ik)``; an output relation
    is ``(ewkfid, ik, ok, fields…)`` keyed by ``(ewkfid, ok)``. ``references`` names the table
    the keys point to: a dependent input's ``ik`` is its upstream output's ``ok``, and an output's
    ``ik`` is its activity's input ``ik``.
    """
    columns: list[Any] = [Column("ewkfid", Integer, nullable=False), Column("ik", Integer, nullable=False)]
    if output:
        columns.append(Column("ok", Integer, nullable=False))
    columns += [Column(fname.lower(), SQL_TYPES[ftype]) for fname, ftype in fields]
    key = "ok" if output else "ik"
    columns.append(PrimaryKeyConstraint("ewkfid", key, name=f"{name}_pkey"))
    columns.append(Index(f"{name}_key_index", key, unique=True))
    if output:
        columns.append(Index(f"{name}_index", "ik", "ok", unique=True))
    if references is not None:
        target_key = "ik" if output else "ok"
        columns.append(
            ForeignKeyConstraint(
                ["ewkfid", "ik"],
                [f"{schema}.{references}.ewkfid", f"{schema}.{references}.{target_key}"],
                name=f"{name}_fk",
                onupdate="CASCADE",
                ondelete="CASCADE",
            )
        )
    return Table(name.lower(), metadata, *columns, schema=schema)

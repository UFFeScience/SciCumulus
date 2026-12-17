"""The catalog of the original SciCumulus, plus eactivation_attempt and scicumulus_sequence.

Revision ID: 0001
Revises:
"""

from collections.abc import Sequence

import sqlalchemy as sa
from alembic import op

revision: str = "0001"
down_revision: str | None = None
branch_labels: str | Sequence[str] | None = None
depends_on: str | Sequence[str] | None = None

CATALOG = "public"


def upgrade() -> None:
    op.create_table(
        "cworkflow",
        sa.Column("wkfid", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("tag", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("wkfid", name=op.f("pk_cworkflow")),
        sa.UniqueConstraint("tag", name=op.f("uq_cworkflow_tag")),
        schema=CATALOG,
    )
    op.create_table(
        "emachine",
        sa.Column("machineid", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("hostname", sa.Text(), nullable=False),
        sa.Column("address", sa.Text(), nullable=True),
        sa.Column("mflopspersecond", sa.Double(), nullable=True),
        sa.PrimaryKeyConstraint("machineid", name=op.f("pk_emachine")),
        schema=CATALOG,
    )
    op.create_table(
        "scicumulus_sequence",
        sa.Column("name", sa.Text(), nullable=False),
        sa.Column("last_value", sa.BigInteger(), nullable=False),
        sa.PrimaryKeyConstraint("name", name=op.f("pk_scicumulus_sequence")),
        schema=CATALOG,
    )
    op.create_table(
        "cactivity",
        sa.Column("actid", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("wkfid", sa.Integer(), nullable=False),
        sa.Column("tag", sa.Text(), nullable=False),
        sa.Column("atype", sa.Text(), nullable=False),
        sa.Column("description", sa.Text(), nullable=True),
        sa.Column("activation", sa.Text(), nullable=True),
        sa.Column("extractor", sa.Text(), nullable=True),
        sa.Column("constrained", sa.String(length=1), nullable=True),
        sa.Column("templatedir", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["wkfid"],
            ["public.cworkflow.wkfid"],
            name=op.f("fk_cactivity_wkfid"),
            onupdate="CASCADE",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("actid", name=op.f("pk_cactivity")),
        schema=CATALOG,
    )
    op.create_index(op.f("ix_cactivity_wkfid"), "cactivity", ["wkfid"], unique=False, schema=CATALOG)
    op.create_table(
        "eworkflow",
        sa.Column("ewkfid", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("tagexec", sa.Text(), nullable=False),
        sa.Column("expdir", sa.Text(), nullable=True),
        sa.Column("wfdir", sa.Text(), nullable=True),
        sa.Column("tag", sa.Text(), nullable=False),
        sa.Column("maximumfailures", sa.Integer(), nullable=True),
        sa.Column("userinteraction", sa.String(length=1), server_default="F", nullable=True),
        sa.Column("reliability", sa.Double(), nullable=True),
        sa.Column("redundancy", sa.String(length=1), server_default="F", nullable=True),
        sa.ForeignKeyConstraint(
            ["tag"],
            ["public.cworkflow.tag"],
            name=op.f("fk_eworkflow_tag"),
            onupdate="CASCADE",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("ewkfid", name=op.f("pk_eworkflow")),
        sa.UniqueConstraint("tag", "tagexec", name=op.f("uq_eworkflow_tag_tagexec")),
        schema=CATALOG,
    )
    op.create_table(
        "coperand",
        sa.Column("opid", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("actid", sa.Integer(), nullable=False),
        sa.Column("oname", sa.Text(), nullable=True),
        sa.Column("numericvalue", sa.Double(), nullable=True),
        sa.Column("textvalue", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["actid"],
            ["public.cactivity.actid"],
            name=op.f("fk_coperand_actid"),
            onupdate="CASCADE",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("opid", name=op.f("pk_coperand")),
        schema=CATALOG,
    )
    op.create_index(op.f("ix_coperand_actid"), "coperand", ["actid"], unique=False, schema=CATALOG)
    op.create_table(
        "crelation",
        sa.Column("relid", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("actid", sa.Integer(), nullable=False),
        sa.Column("rtype", sa.Text(), nullable=True),
        sa.Column("rname", sa.Text(), nullable=True),
        sa.Column("dependency", sa.Integer(), nullable=True),
        sa.ForeignKeyConstraint(
            ["actid"],
            ["public.cactivity.actid"],
            name=op.f("fk_crelation_actid"),
            onupdate="CASCADE",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["dependency"],
            ["public.cactivity.actid"],
            name=op.f("fk_crelation_dependency"),
            onupdate="CASCADE",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("relid", name=op.f("pk_crelation")),
        schema=CATALOG,
    )
    op.create_index(op.f("ix_crelation_actid"), "crelation", ["actid"], unique=False, schema=CATALOG)
    op.create_table(
        "eactivity",
        sa.Column("actid", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("wkfid", sa.Integer(), nullable=False),
        sa.Column("tag", sa.Text(), nullable=False),
        sa.Column("status", sa.Text(), nullable=True),
        sa.Column("starttime", sa.DateTime(timezone=True), nullable=True),
        sa.Column("endtime", sa.DateTime(timezone=True), nullable=True),
        sa.Column("cactid", sa.Integer(), nullable=True),
        sa.Column("templatedir", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["cactid"],
            ["public.cactivity.actid"],
            name=op.f("fk_eactivity_cactid"),
            onupdate="CASCADE",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["wkfid"],
            ["public.eworkflow.ewkfid"],
            name=op.f("fk_eactivity_wkfid"),
            onupdate="CASCADE",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("actid", name=op.f("pk_eactivity")),
        schema=CATALOG,
    )
    op.create_index(op.f("ix_eactivity_wkfid"), "eactivity", ["wkfid"], unique=False, schema=CATALOG)
    op.create_table(
        "cfield",
        sa.Column("fname", sa.Text(), nullable=False),
        sa.Column("relid", sa.Integer(), nullable=False),
        sa.Column("ftype", sa.Text(), nullable=False),
        sa.Column("decimalplaces", sa.Integer(), nullable=True),
        sa.Column("fileoperation", sa.Text(), nullable=True),
        sa.Column("instrumented", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["relid"],
            ["public.crelation.relid"],
            name=op.f("fk_cfield_relid"),
            onupdate="CASCADE",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("relid", "fname", name=op.f("pk_cfield")),
        schema=CATALOG,
    )
    op.create_table(
        "eactivation",
        sa.Column("taskid", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("actid", sa.Integer(), nullable=False),
        sa.Column("machineid", sa.Integer(), nullable=True),
        sa.Column("exitstatus", sa.Integer(), nullable=True),
        sa.Column("commandline", sa.Text(), nullable=True),
        sa.Column("workspace", sa.Text(), nullable=True),
        sa.Column("failure_tries", sa.Integer(), nullable=True),
        sa.Column("terr", sa.Text(), nullable=True),
        sa.Column("tout", sa.Text(), nullable=True),
        sa.Column("starttime", sa.DateTime(timezone=True), nullable=True),
        sa.Column("endtime", sa.DateTime(timezone=True), nullable=True),
        sa.Column("status", sa.Text(), nullable=True),
        sa.Column("extractor", sa.Text(), nullable=True),
        sa.Column("constrained", sa.String(length=1), server_default="F", nullable=True),
        sa.Column("templatedir", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["actid"],
            ["public.eactivity.actid"],
            name=op.f("fk_eactivation_actid"),
            onupdate="CASCADE",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["machineid"],
            ["public.emachine.machineid"],
            name=op.f("fk_eactivation_machineid"),
            onupdate="CASCADE",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("taskid", name=op.f("pk_eactivation")),
        schema=CATALOG,
    )
    op.create_index(
        op.f("ix_eactivation_actid_status"), "eactivation", ["actid", "status"], unique=False, schema=CATALOG
    )
    op.create_table(
        "eactivation_attempt",
        sa.Column("taskid", sa.Integer(), nullable=False),
        sa.Column("attempt", sa.Integer(), nullable=False),
        sa.Column("machineid", sa.Integer(), nullable=True),
        sa.Column("worker", sa.Text(), nullable=True),
        sa.Column("slot", sa.Integer(), nullable=True),
        sa.Column("starttime", sa.DateTime(timezone=True), nullable=True),
        sa.Column("endtime", sa.DateTime(timezone=True), nullable=True),
        sa.Column("exitstatus", sa.Integer(), nullable=True),
        sa.Column("outcome", sa.Text(), nullable=True),
        sa.Column("error", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["machineid"],
            ["public.emachine.machineid"],
            name=op.f("fk_eactivation_attempt_machineid"),
            onupdate="CASCADE",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["taskid"],
            ["public.eactivation.taskid"],
            name=op.f("fk_eactivation_attempt_taskid"),
            onupdate="CASCADE",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("taskid", "attempt", name=op.f("pk_eactivation_attempt")),
        schema=CATALOG,
    )
    op.create_table(
        "efile",
        sa.Column("fileid", sa.Integer(), autoincrement=False, nullable=False),
        sa.Column("actid", sa.Integer(), nullable=False),
        sa.Column("taskid", sa.Integer(), nullable=True),
        sa.Column("ftemplate", sa.String(length=1), server_default="F", nullable=True),
        sa.Column("finstrumented", sa.String(length=1), server_default="F", nullable=True),
        sa.Column("fdir", sa.Text(), nullable=True),
        sa.Column("fname", sa.Text(), nullable=True),
        sa.Column("fsize", sa.BigInteger(), nullable=True),
        sa.Column("fdata", sa.DateTime(timezone=True), nullable=True),
        sa.Column("foper", sa.Text(), nullable=True),
        sa.Column("fieldname", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["actid"],
            ["public.eactivity.actid"],
            name=op.f("fk_efile_actid"),
            onupdate="CASCADE",
            ondelete="CASCADE",
        ),
        sa.ForeignKeyConstraint(
            ["taskid"],
            ["public.eactivation.taskid"],
            name=op.f("fk_efile_taskid"),
            onupdate="CASCADE",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("fileid", name=op.f("pk_efile")),
        schema=CATALOG,
    )
    op.create_index(op.f("ix_efile_actid"), "efile", ["actid"], unique=False, schema=CATALOG)
    op.create_index(op.f("ix_efile_taskid"), "efile", ["taskid"], unique=False, schema=CATALOG)
    op.create_table(
        "ekeyspace",
        sa.Column("taskid", sa.Integer(), nullable=False),
        sa.Column("actid", sa.Integer(), nullable=False),
        sa.Column("relationname", sa.Text(), nullable=False),
        sa.Column("iik", sa.Integer(), nullable=True),
        sa.Column("fik", sa.Integer(), nullable=True),
        sa.Column("relationtype", sa.Text(), nullable=True),
        sa.ForeignKeyConstraint(
            ["taskid"],
            ["public.eactivation.taskid"],
            name=op.f("fk_ekeyspace_taskid"),
            onupdate="CASCADE",
            ondelete="CASCADE",
        ),
        sa.PrimaryKeyConstraint("taskid", "actid", "relationname", name=op.f("pk_ekeyspace")),
        schema=CATALOG,
    )


def downgrade() -> None:
    op.drop_table("ekeyspace", schema=CATALOG)
    op.drop_table("efile", schema=CATALOG)
    op.drop_table("eactivation_attempt", schema=CATALOG)
    op.drop_table("eactivation", schema=CATALOG)
    op.drop_table("cfield", schema=CATALOG)
    op.drop_table("eactivity", schema=CATALOG)
    op.drop_table("crelation", schema=CATALOG)
    op.drop_table("coperand", schema=CATALOG)
    op.drop_table("eworkflow", schema=CATALOG)
    op.drop_table("cactivity", schema=CATALOG)
    op.drop_table("scicumulus_sequence", schema=CATALOG)
    op.drop_table("emachine", schema=CATALOG)
    op.drop_table("cworkflow", schema=CATALOG)

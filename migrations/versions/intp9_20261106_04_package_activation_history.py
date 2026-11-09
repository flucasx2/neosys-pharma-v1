"""P9 append-only package activation history and explicit tracking cutover."""
from datetime import datetime, timezone
from uuid import UUID, uuid4
from alembic import op
import sqlalchemy as sa

revision = "intp9_20261106_04"
down_revision = "intp9_20261106_03"
branch_labels = None
depends_on = None


def upgrade():
    op.create_unique_constraint(
        "uq_p9_package_version_composition_org",
        "p9_package_composition_versions",
        ["id_version", "composition_id", "organisation_id"],
    )
    op.create_table(
        "p9_package_activation_events",
        sa.Column("id_evenement", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("composition_id", sa.Uuid(), nullable=False),
        sa.Column("version_id", sa.Uuid(), nullable=True),
        sa.Column("version_remplacee_id", sa.Uuid(), nullable=True),
        sa.Column("auteur_id", sa.Uuid(), nullable=True),
        sa.Column("type_evenement", sa.String(24), nullable=False),
        sa.Column("activee_le", sa.DateTime(timezone=True), nullable=True),
        sa.Column("enregistre_le", sa.DateTime(timezone=True), nullable=False),
        sa.PrimaryKeyConstraint("id_evenement", name="pk_p9_package_activation_events"),
        sa.UniqueConstraint("id_evenement", "organisation_id", name="uq_p9_activation_event_org"),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"], name="fk_p9_activation_org"),
        sa.ForeignKeyConstraint(["composition_id", "organisation_id"], ["p9_package_compositions.id_composition", "p9_package_compositions.organisation_id"], name="fk_p9_activation_composition_org"),
        sa.ForeignKeyConstraint(["version_id", "composition_id", "organisation_id"], ["p9_package_composition_versions.id_version", "p9_package_composition_versions.composition_id", "p9_package_composition_versions.organisation_id"], name="fk_p9_activation_version_composition_org"),
        sa.ForeignKeyConstraint(["version_remplacee_id", "composition_id", "organisation_id"], ["p9_package_composition_versions.id_version", "p9_package_composition_versions.composition_id", "p9_package_composition_versions.organisation_id"], name="fk_p9_activation_replaced_version_org"),
        sa.ForeignKeyConstraint(["auteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p9_activation_author_org"),
        sa.CheckConstraint("type_evenement IN ('ACTIVATION', 'BASELINE')", name="ck_p9_activation_event_type"),
        sa.CheckConstraint("version_id IS NULL OR version_remplacee_id IS NULL OR version_id <> version_remplacee_id", name="ck_p9_activation_versions_differ"),
        sa.CheckConstraint("(type_evenement = 'ACTIVATION' AND version_id IS NOT NULL AND auteur_id IS NOT NULL AND activee_le IS NOT NULL) OR (type_evenement = 'BASELINE' AND auteur_id IS NULL AND activee_le IS NULL AND version_remplacee_id IS NULL)", name="ck_p9_activation_event_payload"),
    )
    op.create_index("ix_p9_package_activation_events_organisation_id", "p9_package_activation_events", ["organisation_id"])
    op.create_index("ix_p9_package_activation_events_composition_id", "p9_package_activation_events", ["composition_id"])
    op.create_index("uq_p9_activation_once", "p9_package_activation_events", ["composition_id", "version_id"], unique=True, postgresql_where=sa.text("type_evenement = 'ACTIVATION'"))
    op.create_index("uq_p9_activation_baseline_once", "p9_package_activation_events", ["composition_id"], unique=True, postgresql_where=sa.text("type_evenement = 'BASELINE'"))
    if op.get_bind().dialect.name == "postgresql":
        op.execute("""CREATE FUNCTION p9_reject_package_activation_event_change() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'P9 package activation journal is append-only'; END $$""")
        op.execute("CREATE TRIGGER p9_package_activation_event_immutable BEFORE UPDATE OR DELETE ON p9_package_activation_events FOR EACH ROW EXECUTE FUNCTION p9_reject_package_activation_event_change()")
        op.execute("CREATE TRIGGER p9_package_activation_event_no_truncate BEFORE TRUNCATE ON p9_package_activation_events FOR EACH STATEMENT EXECUTE FUNCTION p9_reject_package_activation_event_change()")

    # Cut over without claiming an activation date or actor. Each marker records
    # the pointer observed when tracking begins; older unlogged versions remain unknown.
    event_table = sa.table(
        "p9_package_activation_events",
        sa.column("id_evenement", sa.Uuid()), sa.column("organisation_id", sa.Uuid()),
        sa.column("composition_id", sa.Uuid()), sa.column("version_id", sa.Uuid()),
        sa.column("version_remplacee_id", sa.Uuid()), sa.column("auteur_id", sa.Uuid()),
        sa.column("type_evenement", sa.String()), sa.column("activee_le", sa.DateTime(timezone=True)),
        sa.column("enregistre_le", sa.DateTime(timezone=True)),
    )
    composition_table = sa.table(
        "p9_package_compositions", sa.column("id_composition", sa.Uuid()),
        sa.column("organisation_id", sa.Uuid()), sa.column("version_active", sa.Integer()),
    )
    version_table = sa.table(
        "p9_package_composition_versions", sa.column("id_version", sa.Uuid()),
        sa.column("composition_id", sa.Uuid()), sa.column("organisation_id", sa.Uuid()),
        sa.column("numero_version", sa.Integer()),
    )
    connection = op.get_bind()
    now = datetime.now(timezone.utc)
    baselines = []
    rows = connection.execute(sa.select(
        composition_table.c.id_composition, composition_table.c.organisation_id,
        composition_table.c.version_active,
    )).all()
    for composition_id, organisation_id, active_number in rows:
        active_id = None
        if active_number is not None:
            active_id = connection.execute(sa.select(version_table.c.id_version).where(
                version_table.c.composition_id == composition_id,
                version_table.c.organisation_id == organisation_id,
                version_table.c.numero_version == active_number,
            )).scalar_one_or_none()
            if active_id is None:
                raise RuntimeError("P9 baseline refused: active version pointer does not resolve")
        baselines.append({
            "id_evenement": uuid4(), "organisation_id": organisation_id,
            "composition_id": composition_id, "version_id": active_id,
            "version_remplacee_id": None, "auteur_id": None,
            "type_evenement": "BASELINE", "activee_le": None, "enregistre_le": now,
        })
    if baselines:
        connection.execute(event_table.insert(), baselines)


def downgrade():
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS p9_package_activation_event_no_truncate ON p9_package_activation_events")
        op.execute("DROP TRIGGER IF EXISTS p9_package_activation_event_immutable ON p9_package_activation_events")
        op.execute("DROP FUNCTION IF EXISTS p9_reject_package_activation_event_change()")
    op.drop_index("uq_p9_activation_baseline_once", table_name="p9_package_activation_events")
    op.drop_index("uq_p9_activation_once", table_name="p9_package_activation_events")
    op.drop_index("ix_p9_package_activation_events_composition_id", table_name="p9_package_activation_events")
    op.drop_index("ix_p9_package_activation_events_organisation_id", table_name="p9_package_activation_events")
    op.drop_table("p9_package_activation_events")
    op.drop_constraint("uq_p9_package_version_composition_org", "p9_package_composition_versions", type_="unique")

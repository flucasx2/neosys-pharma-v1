"""P9 promotion ceiling, lifecycle event history, and editorial metadata."""
from datetime import datetime, timezone
from hashlib import sha256
import json
from uuid import uuid4, uuid5, UUID

from alembic import op
import sqlalchemy as sa


revision = "intp9_20261107_05"
down_revision = "intp9_20261106_04"
branch_labels = None
depends_on = None

NAMESPACE = UUID("48d451e3-8f1b-46cf-a725-b0c3f2c5190a")
PERMISSION_NAMESPACE = UUID("5e0d5c59-9934-40a6-b798-92d3f544667d")
NEW_PERMISSIONS = (
    ("promotion.plafond.gerer", "Configurer le plafond promotionnel de l’organisation"),
    ("paquetage.assembler", "Assembler des paquetages dans un emplacement autorisé"),
)


def _immutable(table, function):
    connection = op.get_bind()
    if connection.dialect.name == "sqlite":
        op.execute(f"CREATE TRIGGER {function}_update BEFORE UPDATE ON {table} BEGIN SELECT RAISE(ABORT, 'P9 audit history is immutable'); END")
        op.execute(f"CREATE TRIGGER {function}_delete BEFORE DELETE ON {table} BEGIN SELECT RAISE(ABORT, 'P9 audit history is immutable'); END")
    elif connection.dialect.name == "postgresql":
        op.execute(f"CREATE OR REPLACE FUNCTION {function}() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'P9 audit history is immutable'; END $$")
        op.execute(f"CREATE TRIGGER {function} BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION {function}()")
        op.execute(f"CREATE TRIGGER {function}_no_truncate BEFORE TRUNCATE ON {table} FOR EACH STATEMENT EXECUTE FUNCTION {function}()")


def upgrade():
    op.add_column("p9_promotions", sa.Column("description", sa.String(2000), nullable=True))
    op.add_column("vente_lignes", sa.Column("promotion_appliquee", sa.JSON(), nullable=True))
    op.create_index("uq_p9_promotion_version_id_org", "p9_promotion_versions", ["id", "organisation_id"], unique=True)

    op.create_table(
        "p9_promotion_policy_versions",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("plafond_taux", sa.Numeric(7, 4), nullable=False),
        sa.Column("auteur_id", sa.Uuid(), nullable=False),
        sa.Column("effective_le", sa.DateTime(timezone=True), nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), nullable=False),
        sa.Column("cle_idempotence", sa.Uuid(), nullable=False),
        sa.Column("empreinte", sa.String(64), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_p9_promotion_policy_versions"),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"], name="fk_p9_policy_org"),
        sa.ForeignKeyConstraint(["auteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p9_policy_author_org"),
        sa.UniqueConstraint("organisation_id", "revision", name="uq_p9_policy_org_revision"),
        sa.UniqueConstraint("organisation_id", "cle_idempotence", name="uq_p9_policy_idempotency"),
        sa.CheckConstraint("revision >= 1", name="ck_p9_policy_revision_positive"),
        sa.CheckConstraint("plafond_taux >= 0 AND plafond_taux <= 100", name="ck_p9_policy_ceiling_range"),
        sa.CheckConstraint("length(empreinte) = 64", name="ck_p9_policy_hash_length"),
    )
    op.create_index("ix_p9_promotion_policy_versions_organisation_id", "p9_promotion_policy_versions", ["organisation_id"])

    op.create_table(
        "p9_promotion_events",
        sa.Column("id", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("promotion_id", sa.Uuid(), nullable=False),
        sa.Column("version_id", sa.Uuid(), nullable=True),
        sa.Column("type_evenement", sa.String(32), nullable=False),
        sa.Column("effective_le", sa.DateTime(timezone=True), nullable=True),
        sa.Column("enregistre_le", sa.DateTime(timezone=True), nullable=False),
        sa.Column("auteur_id", sa.Uuid(), nullable=True),
        sa.Column("motif", sa.String(2000), nullable=True),
        sa.Column("donnees", sa.JSON(), nullable=False),
        sa.Column("cle_idempotence", sa.Uuid(), nullable=False),
        sa.Column("empreinte", sa.String(64), nullable=False),
        sa.PrimaryKeyConstraint("id", name="pk_p9_promotion_events"),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"], name="fk_p9_event_org"),
        sa.ForeignKeyConstraint(["promotion_id", "organisation_id"], ["p9_promotions.id_promotion", "p9_promotions.organisation_id"], name="fk_p9_event_promotion_org"),
        sa.ForeignKeyConstraint(["version_id", "organisation_id"], ["p9_promotion_versions.id", "p9_promotion_versions.organisation_id"], name="fk_p9_event_version_org"),
        sa.ForeignKeyConstraint(["auteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p9_event_author_org"),
        sa.UniqueConstraint("organisation_id", "cle_idempotence", name="uq_p9_promotion_event_idempotency"),
        sa.CheckConstraint("type_evenement IN ('BROUILLON', 'IMPORT_BROUILLON', 'BASELINE', 'VALIDEE', 'ACTIVEE', 'ANNULEE', 'ARRETEE', 'REPRISE', 'CHANGEMENT_EDITORIAL')", name="ck_p9_event_type"),
        sa.CheckConstraint("length(empreinte) = 64", name="ck_p9_event_hash_length"),
    )
    op.create_index("ix_p9_promotion_events_organisation_id", "p9_promotion_events", ["organisation_id"])
    op.create_index("ix_p9_promotion_events_promotion_id", "p9_promotion_events", ["promotion_id"])
    op.create_index("ix_p9_promotion_events_version_id", "p9_promotion_events", ["version_id"])

    connection = op.get_bind()
    permissions = sa.table("permissions", sa.column("id_permission", sa.Uuid()), sa.column("code", sa.String()), sa.column("nom", sa.String()))
    for code, label in NEW_PERMISSIONS:
        permission_id = uuid5(PERMISSION_NAMESPACE, "permission:" + code)
        if not connection.execute(sa.select(permissions.c.id_permission).where(permissions.c.code == code)).first():
            connection.execute(permissions.insert().values(id_permission=permission_id, code=code, nom=label))

    # Preserve existing promotions without inventing an original validator or activation instant.
    promotions = sa.table(
        "p9_promotions", sa.column("id_promotion", sa.Uuid()), sa.column("organisation_id", sa.Uuid()),
        sa.column("active", sa.Boolean()), sa.column("debut", sa.Date()), sa.column("fin", sa.Date()),
    )
    versions = sa.table(
        "p9_promotion_versions", sa.column("id", sa.Uuid()), sa.column("organisation_id", sa.Uuid()),
        sa.column("promotion_id", sa.Uuid()), sa.column("version", sa.Integer()), sa.column("snapshot_hash", sa.String()),
    )
    events = sa.table(
        "p9_promotion_events", sa.column("id", sa.Uuid()), sa.column("organisation_id", sa.Uuid()),
        sa.column("promotion_id", sa.Uuid()), sa.column("version_id", sa.Uuid()), sa.column("type_evenement", sa.String()),
        sa.column("effective_le", sa.DateTime(timezone=True)), sa.column("enregistre_le", sa.DateTime(timezone=True)),
        sa.column("auteur_id", sa.Uuid()), sa.column("motif", sa.String()), sa.column("donnees", sa.JSON()),
        sa.column("cle_idempotence", sa.Uuid()), sa.column("empreinte", sa.String()),
    )
    rows = connection.execute(sa.select(promotions).order_by(promotions.c.id_promotion)).mappings().all()
    now = datetime.now(timezone.utc)
    for promo in rows:
        version = connection.execute(sa.select(versions).where(
            versions.c.organisation_id == promo["organisation_id"], versions.c.promotion_id == promo["id_promotion"]
        ).order_by(versions.c.version.desc()).limit(1)).mappings().first()
        if version is None:
            continue
        details = {
            "source": "BASELINE_P9_05",
            "statut_anterieur_inconnu": True,
            "active_au_cadrage": bool(promo["active"]),
            "debut_legacy": promo["debut"].isoformat() if promo["debut"] else None,
            "fin_legacy": promo["fin"].isoformat() if promo["fin"] else None,
            "version_snapshot": version["version"],
        }
        key = uuid5(NAMESPACE, f"baseline:{version['id']}")
        fingerprint = sha256(json.dumps(details, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        connection.execute(events.insert().values(
            id=uuid4(), organisation_id=promo["organisation_id"], promotion_id=promo["id_promotion"],
            version_id=version["id"], type_evenement="BASELINE", effective_le=None, enregistre_le=now,
            auteur_id=None, motif="Reprise de l’état préexistant ; acteur et instant historiques inconnus.",
            donnees=details, cle_idempotence=key, empreinte=fingerprint,
        ))

    _immutable("p9_promotion_policy_versions", "p9_promotion_policy_versions_immutable")
    _immutable("p9_promotion_events", "p9_promotion_events_immutable")


def downgrade():
    connection = op.get_bind()
    for table, function in (("p9_promotion_events", "p9_promotion_events_immutable"), ("p9_promotion_policy_versions", "p9_promotion_policy_versions_immutable")):
        if connection.dialect.name == "sqlite":
            op.execute(f"DROP TRIGGER IF EXISTS {function}_update")
            op.execute(f"DROP TRIGGER IF EXISTS {function}_delete")
        elif connection.dialect.name == "postgresql":
            op.execute(f"DROP TRIGGER IF EXISTS {function} ON {table}")
            op.execute(f"DROP TRIGGER IF EXISTS {function}_no_truncate ON {table}")
            op.execute(f"DROP FUNCTION IF EXISTS {function}()")
        op.drop_table(table)
    permissions = sa.table("permissions", sa.column("id_permission", sa.Uuid()))
    for code, _ in NEW_PERMISSIONS:
        connection.execute(permissions.delete().where(permissions.c.id_permission == uuid5(PERMISSION_NAMESPACE, "permission:" + code)))
    op.drop_index("uq_p9_promotion_version_id_org", table_name="p9_promotion_versions")
    op.drop_column("vente_lignes", "promotion_appliquee")
    op.drop_column("p9_promotions", "description")

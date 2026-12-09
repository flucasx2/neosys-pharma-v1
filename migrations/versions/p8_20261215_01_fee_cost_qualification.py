"""Append-only qualification of import fees for future acquisition costing.

Revision ID: p8_20261215_01
Revises: p7_20261214_01
"""
from uuid import UUID, uuid5

import sqlalchemy as sa
from alembic import op


revision = "p8_20261215_01"
down_revision = "p7_20261214_01"
branch_labels = None
depends_on = None

_NAMESPACE = UUID("5e0d5c59-9934-40a6-b798-92d3f544667d")
_PERMISSION = ("frais_import.cout.qualifier",
               "Qualifier le caractère incorporable des frais d'importation avec justification")


def _register_permission():
    code, label = _PERMISSION
    expected = uuid5(_NAMESPACE, "permission:" + code)
    bind = op.get_bind()
    bind.execute(sa.text("""INSERT INTO permissions (id_permission, code, nom)
      VALUES (:id,:code,:label) ON CONFLICT (code) DO NOTHING""").bindparams(
          id=expected, code=code, label=label))
    actual = bind.execute(sa.text(
        "SELECT id_permission FROM permissions WHERE code=:code").bindparams(code=code)).scalar_one()
    if actual != expected:
        raise RuntimeError("Permission P8 de qualification déjà enregistrée avec un UUID inattendu.")


def upgrade():
    op.create_table(
        "p8_qualifications_frais_import",
        sa.Column("id_qualification", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("dossier_id", sa.Uuid(), nullable=False),
        sa.Column("frais_id", sa.Uuid(), nullable=False),
        sa.Column("id_version", sa.Uuid(), nullable=False),
        sa.Column("portee", sa.String(20), nullable=False),
        sa.Column("cle_portee", sa.String(128), nullable=False),
        sa.Column("reference_composante", sa.String(120), nullable=True),
        sa.Column("montant_composante", sa.Numeric(20, 4), nullable=True),
        sa.Column("devise", sa.String(3), nullable=False),
        sa.Column("decision", sa.String(20), nullable=False),
        sa.Column("traitement_fiscal", sa.String(24), nullable=False),
        sa.Column("motif", sa.String(2000), nullable=False),
        sa.Column("provenance_document", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("nature_decision", sa.String(12), nullable=False),
        sa.Column("revision", sa.BigInteger(), nullable=False),
        sa.Column("cle_idempotence", sa.String(120), nullable=False),
        sa.Column("acteur_id", sa.Uuid(), nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.PrimaryKeyConstraint("id_qualification", name="pk_p8_qualifications_frais_import"),
        sa.UniqueConstraint("id_version", "cle_portee", "revision", name="uq_p8_fee_qualification_revision"),
        sa.UniqueConstraint("organisation_id", "cle_idempotence", name="uq_p8_fee_qualification_idempotency"),
        sa.ForeignKeyConstraint(
            ["id_version", "organisation_id", "site_id", "dossier_id", "frais_id"],
            ["p8_frais_import_versions.id_version", "p8_frais_import_versions.organisation_id", "p8_frais_import_versions.site_id", "p8_frais_import_versions.dossier_id", "p8_frais_import_versions.frais_id"],
            name="fk_p8_fee_qualification_version_scope"),
        sa.ForeignKeyConstraint(["acteur_id", "organisation_id"],
            ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"],
            name="fk_p8_fee_qualification_actor_scope"),
        sa.CheckConstraint("portee IN ('FRAIS','COMPOSANTE_FISCALE')", name="ck_p8_fee_qualification_scope"),
        sa.CheckConstraint("decision IN ('INCORPORABLE','NON_INCORPORABLE','A_DETERMINER')", name="ck_p8_fee_qualification_decision"),
        sa.CheckConstraint("traitement_fiscal IN ('NON_APPLICABLE','RECUPERABLE','NON_RECUPERABLE','INDETERMINEE')", name="ck_p8_fee_qualification_tax"),
        sa.CheckConstraint("nature_decision IN ('DECISION','CORRECTION')", name="ck_p8_fee_qualification_kind"),
        sa.CheckConstraint("revision > 0 AND length(trim(motif)) > 0 AND length(trim(cle_idempotence)) > 0", name="ck_p8_fee_qualification_revision_reason"),
        sa.CheckConstraint("length(devise)=3 AND devise=upper(devise)", name="ck_p8_fee_qualification_currency"),
        sa.CheckConstraint("(portee='FRAIS' AND cle_portee='FRAIS' AND reference_composante IS NULL AND montant_composante IS NULL) OR (portee='COMPOSANTE_FISCALE' AND cle_portee<>'FRAIS' AND length(trim(reference_composante))>0 AND montant_composante>0 AND traitement_fiscal<>'NON_APPLICABLE')", name="ck_p8_fee_qualification_component"),
        sa.CheckConstraint("traitement_fiscal <> 'RECUPERABLE' OR decision='NON_INCORPORABLE'", name="ck_p8_fee_qualification_recoverable_excluded"),
        sa.CheckConstraint("traitement_fiscal <> 'INDETERMINEE' OR decision<>'INCORPORABLE'", name="ck_p8_fee_qualification_undetermined_blocked"),
    )
    op.create_index("ix_p8_fee_qualification_current", "p8_qualifications_frais_import",
                    ["organisation_id", "site_id", "dossier_id", "frais_id", "id_version", "cle_portee", "revision"])
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("""CREATE FUNCTION p8_fee_qualification_guard() RETURNS trigger AS $$
        BEGIN
          IF TG_OP <> 'INSERT' THEN RAISE EXCEPTION 'P8 fee qualification history is immutable'; END IF;
          IF NOT EXISTS (SELECT 1 FROM p8_frais_import_versions v
            WHERE v.id_version=NEW.id_version AND v.organisation_id=NEW.organisation_id
              AND v.site_id=NEW.site_id AND v.dossier_id=NEW.dossier_id
              AND v.frais_id=NEW.frais_id AND v.devise=NEW.devise)
          THEN RAISE EXCEPTION 'P8 fee qualification snapshot scope or currency mismatch'; END IF;
          RETURN NEW;
        END; $$ LANGUAGE plpgsql""")
        op.execute("""CREATE TRIGGER p8_fee_qualification_guard
        BEFORE INSERT OR UPDATE OR DELETE ON p8_qualifications_frais_import
        FOR EACH ROW EXECUTE FUNCTION p8_fee_qualification_guard()""")
    elif bind.dialect.name == "sqlite":
        op.execute("""CREATE TRIGGER p8_fee_qualification_insert_scope BEFORE INSERT ON p8_qualifications_frais_import
        WHEN NOT EXISTS (SELECT 1 FROM p8_frais_import_versions v
          WHERE v.id_version=NEW.id_version AND v.organisation_id=NEW.organisation_id
            AND v.site_id=NEW.site_id AND v.dossier_id=NEW.dossier_id
            AND v.frais_id=NEW.frais_id AND v.devise=NEW.devise)
        BEGIN SELECT RAISE(ABORT, 'P8 fee qualification snapshot scope or currency mismatch'); END""")
        op.execute("""CREATE TRIGGER p8_fee_qualification_immutable_update BEFORE UPDATE ON p8_qualifications_frais_import
        BEGIN SELECT RAISE(ABORT, 'P8 fee qualification history is immutable'); END""")
        op.execute("""CREATE TRIGGER p8_fee_qualification_immutable_delete BEFORE DELETE ON p8_qualifications_frais_import
        BEGIN SELECT RAISE(ABORT, 'P8 fee qualification history is immutable'); END""")
    else:
        raise RuntimeError(f"Dialecte non pris en charge pour qualification P8 : {bind.dialect.name}")
    _register_permission()


def downgrade():
    bind = op.get_bind()
    if bind.execute(sa.text("SELECT 1 FROM p8_qualifications_frais_import LIMIT 1")).first():
        raise RuntimeError("Downgrade P8 refusé : l'historique de qualification doit être archivé explicitement.")
    if bind.dialect.name == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS p8_fee_qualification_guard ON p8_qualifications_frais_import")
        op.execute("DROP FUNCTION IF EXISTS p8_fee_qualification_guard()")
    elif bind.dialect.name == "sqlite":
        for trigger in ("p8_fee_qualification_insert_scope", "p8_fee_qualification_immutable_update",
                        "p8_fee_qualification_immutable_delete"):
            op.execute(f"DROP TRIGGER IF EXISTS {trigger}")
    op.drop_index("ix_p8_fee_qualification_current", table_name="p8_qualifications_frais_import")
    op.drop_table("p8_qualifications_frais_import")
    code, _ = _PERMISSION
    bind.execute(sa.text("""DELETE FROM permissions p WHERE p.code=:code
      AND NOT EXISTS (SELECT 1 FROM roles_permissions rp WHERE rp.permission_id=p.id_permission)""").bindparams(code=code))

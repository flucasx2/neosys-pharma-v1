"""Add P2 product/pack qualification state and immutable audit history."""
from uuid import UUID, uuid5

from alembic import op
import sqlalchemy as sa


revision = "intp2_20261119_01"
down_revision = "intp2_20261118_01"
branch_labels = None
depends_on = None

NAMESPACE = UUID("5e0d5c59-9934-40a6-b798-92d3f544667d")


def upgrade():
    for table in ("catalogue_produits", "catalogue_conditionnements"):
        with op.batch_alter_table(table) as batch:
            if table == "catalogue_produits":
                batch.add_column(sa.Column("caracteristiques_techniques", sa.String(2000), nullable=True))
                batch.add_column(sa.Column("decisions_qualification", sa.JSON(), nullable=False, server_default=sa.text("'{}'")))
            batch.add_column(sa.Column("etat_qualification", sa.String(24), nullable=False, server_default="A_QUALIFIER"))
            batch.add_column(sa.Column("version_qualification", sa.Integer(), nullable=False, server_default="1"))
            batch.add_column(sa.Column("empreinte_qualification", sa.String(64), nullable=True))
            batch.create_check_constraint(
                f"ck_{table}_etat_qualification",
                "etat_qualification IN ('A_QUALIFIER','PRET_A_VALIDER','QUALIFIE','A_REQUALIFIER')",
            )
            batch.create_check_constraint(f"ck_{table}_version_qualification", "version_qualification > 0")

    op.create_table(
        "catalogue_qualification_audits",
        sa.Column("id_evenement", sa.Uuid(), primary_key=True),
        sa.Column("organisation_id", sa.Uuid(), sa.ForeignKey("organisations.id_organisation"), nullable=False),
        sa.Column("ressource", sa.String(24), nullable=False),
        sa.Column("produit_id", sa.Uuid(), nullable=True),
        sa.Column("conditionnement_id", sa.Uuid(), nullable=True),
        sa.Column("version_ressource", sa.Integer(), nullable=False),
        sa.Column("empreinte", sa.String(64), nullable=False),
        sa.Column("acteur_id", sa.Uuid(), nullable=False),
        sa.Column("horodate_serveur", sa.DateTime(timezone=True), nullable=False, server_default=sa.func.now()),
        sa.Column("etat_precedent", sa.String(24), nullable=False),
        sa.Column("nouvel_etat", sa.String(24), nullable=False),
        sa.Column("motifs", sa.JSON(), nullable=False),
        sa.Column("criteres", sa.JSON(), nullable=False),
        sa.CheckConstraint(
            "(ressource = 'PRODUIT' AND produit_id IS NOT NULL AND conditionnement_id IS NULL) OR "
            "(ressource = 'CONDITIONNEMENT' AND produit_id IS NULL AND conditionnement_id IS NOT NULL)",
            name="ck_catalogue_qualification_ressource",
        ),
        sa.CheckConstraint(
            "etat_precedent IN ('A_QUALIFIER','PRET_A_VALIDER','QUALIFIE','A_REQUALIFIER') AND "
            "nouvel_etat IN ('A_QUALIFIER','PRET_A_VALIDER','QUALIFIE','A_REQUALIFIER')",
            name="ck_catalogue_qualification_states",
        ),
        sa.CheckConstraint("version_ressource > 0", name="ck_catalogue_qualification_version"),
        sa.ForeignKeyConstraint(["produit_id", "organisation_id"], ["catalogue_produits.id_produit", "catalogue_produits.organisation_id"], name="fk_catalogue_qualification_produit_org"),
        sa.ForeignKeyConstraint(["conditionnement_id", "organisation_id"], ["catalogue_conditionnements.id_conditionnement", "catalogue_conditionnements.organisation_id"], name="fk_catalogue_qualification_conditionnement_org"),
        sa.ForeignKeyConstraint(["acteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_catalogue_qualification_acteur_org"),
        sa.UniqueConstraint("id_evenement", "organisation_id", name="uq_catalogue_qualification_event_org"),
    )
    op.create_index("ix_catalogue_qualification_audits_organisation_id", "catalogue_qualification_audits", ["organisation_id"])
    op.create_index("ix_catalogue_qualification_audits_produit_id", "catalogue_qualification_audits", ["produit_id"])
    op.create_index("ix_catalogue_qualification_audits_conditionnement_id", "catalogue_qualification_audits", ["conditionnement_id"])

    permissions = sa.table(
        "permissions",
        sa.column("id_permission", sa.Uuid()), sa.column("code", sa.String()), sa.column("nom", sa.String()),
    )
    op.bulk_insert(permissions, [{
        "id_permission": uuid5(NAMESPACE, "permission:catalogue.qualifier"),
        "code": "catalogue.qualifier",
        "nom": "Valider et requalifier les produits et conditionnements",
    }])
    if op.get_bind().dialect.name == "postgresql":
        op.execute("""
        CREATE OR REPLACE FUNCTION catalogue_qualification_audit_immutable()
        RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
            RAISE EXCEPTION 'catalogue qualification audit is append-only';
        END;
        $$
        """)
        op.execute("""
        CREATE TRIGGER catalogue_qualification_audit_no_update_delete
        BEFORE UPDATE OR DELETE ON catalogue_qualification_audits
        FOR EACH ROW EXECUTE FUNCTION catalogue_qualification_audit_immutable()
        """)


def downgrade():
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS catalogue_qualification_audit_no_update_delete ON catalogue_qualification_audits")
        op.execute("DROP FUNCTION IF EXISTS catalogue_qualification_audit_immutable()")
    op.execute("DELETE FROM roles_permissions WHERE permission_id = (SELECT id_permission FROM permissions WHERE code = 'catalogue.qualifier')")
    op.execute("DELETE FROM permissions WHERE code = 'catalogue.qualifier'")
    op.drop_index("ix_catalogue_qualification_audits_conditionnement_id", table_name="catalogue_qualification_audits")
    op.drop_index("ix_catalogue_qualification_audits_produit_id", table_name="catalogue_qualification_audits")
    op.drop_index("ix_catalogue_qualification_audits_organisation_id", table_name="catalogue_qualification_audits")
    op.drop_table("catalogue_qualification_audits")
    for table in ("catalogue_conditionnements", "catalogue_produits"):
        with op.batch_alter_table(table) as batch:
            batch.drop_constraint(f"ck_{table}_version_qualification", type_="check")
            batch.drop_constraint(f"ck_{table}_etat_qualification", type_="check")
            batch.drop_column("empreinte_qualification")
            batch.drop_column("version_qualification")
            batch.drop_column("etat_qualification")
            if table == "catalogue_produits":
                batch.drop_column("decisions_qualification")
                batch.drop_column("caracteristiques_techniques")

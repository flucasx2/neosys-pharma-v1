"""Append-only line allocations for existing P7 supplier-return settlements.

Revision ID: p7_20261216_01
Revises: p3_20261218_01
"""
from alembic import op
import sqlalchemy as sa


revision = "p7_20261216_01"
down_revision = "p3_20261218_01"
branch_labels = None
depends_on = None


_APPEND_ONLY = """
CREATE OR REPLACE FUNCTION p7_return_allocation_append_only() RETURNS trigger
LANGUAGE plpgsql AS $$ BEGIN
    RAISE EXCEPTION 'P7 return settlement allocations are append-only';
END $$
"""


def upgrade():
    op.create_unique_constraint(
        "uq_p7_return_settlement_full_scope", "p7_regularisations_retour_fournisseur",
        ["id_regularisation", "retour_id", "organisation_id", "site_id", "fournisseur_id"],
    )
    op.create_table(
        "p7_affectations_regularisation_retour",
        sa.Column("id_affectation", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("fournisseur_id", sa.Uuid(), nullable=False),
        sa.Column("retour_id", sa.Uuid(), nullable=False),
        sa.Column("ligne_retour_id", sa.Uuid(), nullable=False),
        sa.Column("regularisation_id", sa.Uuid(), nullable=False),
        sa.Column("type_evenement", sa.String(length=16), nullable=False),
        sa.Column("nature_snapshot", sa.String(length=32), nullable=False),
        sa.Column("affectation_origine_id", sa.Uuid(), nullable=True),
        sa.Column("montant", sa.Numeric(20, 4), nullable=True),
        sa.Column("devise", sa.String(length=3), nullable=True),
        sa.Column("quantite_payante", sa.BigInteger(), nullable=True),
        sa.Column("quantite_gratuite", sa.BigInteger(), nullable=True),
        sa.Column("facture_id", sa.Uuid(), nullable=True),
        sa.Column("justificatif_id", sa.Uuid(), nullable=True),
        sa.Column("reference_document", sa.String(length=160), nullable=True),
        sa.Column("chevauchement_justifie", sa.Boolean(), server_default=sa.false(), nullable=False),
        sa.Column("motif", sa.Text(), nullable=False),
        sa.Column("cle_idempotence", sa.String(length=120), nullable=False),
        sa.Column("acteur_id", sa.Uuid(), nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id_affectation", name="pk_p7_return_settlement_allocation"),
        sa.UniqueConstraint("id_affectation", "retour_id", "organisation_id", "site_id", "fournisseur_id", name="uq_p7_return_settlement_allocation_scope"),
        sa.UniqueConstraint("organisation_id", "cle_idempotence", name="uq_p7_return_settlement_allocation_idem"),
        sa.UniqueConstraint("affectation_origine_id", name="uq_p7_return_settlement_allocation_reversal_once"),
        sa.ForeignKeyConstraint(["regularisation_id", "retour_id", "organisation_id", "site_id", "fournisseur_id"], ["p7_regularisations_retour_fournisseur.id_regularisation", "p7_regularisations_retour_fournisseur.retour_id", "p7_regularisations_retour_fournisseur.organisation_id", "p7_regularisations_retour_fournisseur.site_id", "p7_regularisations_retour_fournisseur.fournisseur_id"], name="fk_p7_return_allocation_origin_scope"),
        sa.ForeignKeyConstraint(["ligne_retour_id", "retour_id", "organisation_id", "site_id", "fournisseur_id"], ["p7_lignes_retour_fournisseur.id_ligne_retour", "p7_lignes_retour_fournisseur.retour_id", "p7_lignes_retour_fournisseur.organisation_id", "p7_lignes_retour_fournisseur.site_id", "p7_lignes_retour_fournisseur.fournisseur_id"], name="fk_p7_return_allocation_line_scope"),
        sa.ForeignKeyConstraint(["facture_id", "organisation_id", "site_id", "fournisseur_id"], ["p7_factures_fournisseur.id_facture", "p7_factures_fournisseur.organisation_id", "p7_factures_fournisseur.site_id", "p7_factures_fournisseur.fournisseur_id"], name="fk_p7_return_allocation_invoice_scope"),
        sa.ForeignKeyConstraint(["acteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p7_return_allocation_actor_scope"),
        sa.ForeignKeyConstraint(["affectation_origine_id"], ["p7_affectations_regularisation_retour.id_affectation"], name="fk_p7_return_allocation_reversal"),
        sa.ForeignKeyConstraint(["justificatif_id"], ["p7_justificatifs_retour_fournisseur.id_justificatif"], name="fk_p7_return_allocation_evidence"),
        sa.ForeignKeyConstraint(["devise"], ["p1_devises.code"], name="fk_p7_return_allocation_currency"),
        sa.CheckConstraint("type_evenement IN ('AFFECTATION','ANNULATION')", name="ck_p7_return_allocation_event"),
        sa.CheckConstraint("nature_snapshot IN ('AVOIR','REMBOURSEMENT_DECLARE','REMPLACEMENT','LIVRAISON_COMPLEMENTAIRE','ACCORD_COMMERCIAL')", name="ck_p7_return_allocation_nature"),
        sa.CheckConstraint("(montant IS NULL AND devise IS NULL) OR (montant > 0 AND length(devise)=3 AND devise=upper(devise))", name="ck_p7_return_allocation_amount_currency"),
        sa.CheckConstraint("(quantite_payante IS NULL AND quantite_gratuite IS NULL) OR (quantite_payante >= 0 AND quantite_gratuite >= 0 AND quantite_payante + quantite_gratuite > 0)", name="ck_p7_return_allocation_quantities"),
        sa.CheckConstraint("(type_evenement='AFFECTATION' AND affectation_origine_id IS NULL AND length(trim(motif))>0 AND (montant IS NOT NULL OR quantite_payante IS NOT NULL OR quantite_gratuite IS NOT NULL)) OR (type_evenement='ANNULATION' AND affectation_origine_id IS NOT NULL AND montant IS NULL AND devise IS NULL AND quantite_payante IS NULL AND quantite_gratuite IS NULL AND length(trim(motif))>0)", name="ck_p7_return_allocation_event_shape"),
        sa.CheckConstraint("(nature_snapshot NOT IN ('AVOIR','REMBOURSEMENT_DECLARE') OR (montant IS NOT NULL AND quantite_payante IS NULL AND quantite_gratuite IS NULL)) AND (nature_snapshot NOT IN ('REMPLACEMENT','LIVRAISON_COMPLEMENTAIRE') OR (montant IS NULL AND (quantite_payante IS NOT NULL OR quantite_gratuite IS NOT NULL)))", name="ck_p7_return_allocation_nature_shape"),
    )
    op.create_index("ix_p7_return_allocation_line", "p7_affectations_regularisation_retour", ["organisation_id", "retour_id", "ligne_retour_id"])
    op.create_index("ix_p7_return_allocation_origin", "p7_affectations_regularisation_retour", ["organisation_id", "regularisation_id"])
    if op.get_bind().dialect.name == "postgresql":
        op.execute(_APPEND_ONLY)
        op.execute("CREATE TRIGGER p7_return_allocation_append_only BEFORE UPDATE OR DELETE ON p7_affectations_regularisation_retour FOR EACH ROW EXECUTE FUNCTION p7_return_allocation_append_only()")


def downgrade():
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS p7_return_allocation_append_only ON p7_affectations_regularisation_retour")
        op.execute("DROP FUNCTION IF EXISTS p7_return_allocation_append_only()")
    op.drop_index("ix_p7_return_allocation_origin", table_name="p7_affectations_regularisation_retour")
    op.drop_index("ix_p7_return_allocation_line", table_name="p7_affectations_regularisation_retour")
    op.drop_table("p7_affectations_regularisation_retour")
    op.drop_constraint("uq_p7_return_settlement_full_scope", "p7_regularisations_retour_fournisseur", type_="unique")

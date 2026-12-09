"""Additive P7 V1 reception foundation."""

from alembic import op
import sqlalchemy as sa


revision = "intp7_20261124_01"
down_revision = "intp6_20261123_05"
branch_labels = None
depends_on = None


def upgrade() -> None:
    op.create_table(
        "p7_bons_reception",
        sa.Column("id_bon", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("commande_id", sa.Uuid(), nullable=False),
        sa.Column("reference", sa.String(80), nullable=False),
        sa.Column("statut", sa.String(16), server_default="BROUILLON", nullable=False),
        sa.Column("prepare_par", sa.Uuid(), nullable=False),
        sa.Column("prepare_le", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("confirme_par", sa.Uuid(), nullable=True),
        sa.Column("confirme_le", sa.DateTime(timezone=True), nullable=True),
        sa.Column("motif_abandon", sa.String(2000), nullable=True),
        sa.Column("cle_idempotence", sa.String(120), nullable=False),
        sa.Column("fingerprint", sa.String(64), nullable=False),
        sa.Column("revision", sa.Integer(), server_default="1", nullable=False),
        sa.Column("correlation_id", sa.String(120), nullable=True),
        sa.Column("cree_le", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("modifie_le", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.CheckConstraint("statut IN ('BROUILLON','CONFIRME','ABANDONNE')", name="ck_p7_bon_statut"),
        sa.CheckConstraint("revision > 0", name="ck_p7_bon_revision"),
        sa.CheckConstraint("confirme_par IS NULL OR confirme_par <> prepare_par", name="ck_p7_bon_acteurs_distincts"),
        sa.CheckConstraint("(statut = 'CONFIRME') = (confirme_par IS NOT NULL AND confirme_le IS NOT NULL)", name="ck_p7_bon_confirmation_complete"),
        sa.CheckConstraint("(statut = 'ABANDONNE') = (motif_abandon IS NOT NULL)", name="ck_p7_bon_abandon_motive"),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"], name="fk_p7_bon_organisation"),
        sa.ForeignKeyConstraint(["commande_id", "organisation_id"], ["p6_commandes_fournisseur.id_commande", "p6_commandes_fournisseur.organisation_id"], name="fk_p7_bon_commande_org"),
        sa.ForeignKeyConstraint(["site_id", "organisation_id"], ["sites.id_site", "sites.organisation_id"], name="fk_p7_bon_site_org"),
        sa.ForeignKeyConstraint(["prepare_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p7_bon_preparateur_org"),
        sa.ForeignKeyConstraint(["confirme_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p7_bon_confirmateur_org"),
        sa.PrimaryKeyConstraint("id_bon", name="pk_p7_bons_reception"),
        sa.UniqueConstraint("id_bon", "organisation_id", name="uq_p7_bon_org"),
        sa.UniqueConstraint("id_bon", "site_id", name="uq_p7_bon_site"),
        sa.UniqueConstraint("id_bon", "organisation_id", "site_id", name="uq_p7_bon_scope"),
        sa.UniqueConstraint("organisation_id", "reference", name="uq_p7_bon_reference"),
        sa.UniqueConstraint("organisation_id", "cle_idempotence", name="uq_p7_bon_idempotence"),
    )
    op.create_index("ix_p7_bons_reception_organisation_id", "p7_bons_reception", ["organisation_id"])
    op.create_index("ix_p7_bons_reception_site_id", "p7_bons_reception", ["site_id"])
    op.create_index("ix_p7_bons_reception_commande_id", "p7_bons_reception", ["commande_id"])
    op.create_index("ix_p7_bon_org_site_statut", "p7_bons_reception", ["organisation_id", "site_id", "statut"])
    op.create_index("ix_p7_bon_commande", "p7_bons_reception", ["organisation_id", "commande_id"])

    op.create_table(
        "p7_lignes_bon_reception",
        sa.Column("id_ligne_reception", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("bon_id", sa.Uuid(), nullable=False),
        sa.Column("ligne_commande_id", sa.Uuid(), nullable=False),
        sa.Column("quantite_commandee_payante", sa.BigInteger(), nullable=False),
        sa.Column("quantite_commandee_gratuite", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("livree_payante", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("livree_gratuite", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("acceptee_payante", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("acceptee_gratuite", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("refusee_payante", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("refusee_gratuite", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("excedent", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("unite_stock", sa.String(40), nullable=False),
        sa.Column("facteur_numerateur", sa.BigInteger(), server_default="1", nullable=False),
        sa.Column("facteur_denominateur", sa.BigInteger(), server_default="1", nullable=False),
        sa.Column("justification_ecart", sa.String(2000), nullable=True),
        sa.CheckConstraint("quantite_commandee_payante >= 0 AND quantite_commandee_gratuite >= 0", name="ck_p7_ligne_commandee_nonnegative"),
        sa.CheckConstraint("livree_payante >= 0 AND livree_gratuite >= 0 AND acceptee_payante >= 0 AND acceptee_gratuite >= 0 AND refusee_payante >= 0 AND refusee_gratuite >= 0 AND excedent >= 0", name="ck_p7_ligne_quantites_nonnegative"),
        sa.CheckConstraint("acceptee_payante + refusee_payante <= livree_payante AND acceptee_gratuite + refusee_gratuite <= livree_gratuite", name="ck_p7_ligne_livree_bornee"),
        sa.CheckConstraint("facteur_numerateur > 0 AND facteur_denominateur > 0", name="ck_p7_ligne_facteur_positif"),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"], name="fk_p7_ligne_organisation"),
        sa.ForeignKeyConstraint(["bon_id", "organisation_id"], ["p7_bons_reception.id_bon", "p7_bons_reception.organisation_id"], name="fk_p7_ligne_bon_org"),
        sa.ForeignKeyConstraint(["ligne_commande_id"], ["p6_lignes_commande_fournisseur.id_ligne"], name="fk_p7_ligne_commande"),
        sa.PrimaryKeyConstraint("id_ligne_reception", name="pk_p7_lignes_bon_reception"),
        sa.UniqueConstraint("id_ligne_reception", "organisation_id", name="uq_p7_ligne_org"),
        sa.UniqueConstraint("id_ligne_reception", "organisation_id", "bon_id", name="uq_p7_ligne_bon_scope"),
        sa.UniqueConstraint("bon_id", "ligne_commande_id", name="uq_p7_ligne_commande"),
    )
    op.create_index("ix_p7_lignes_bon_reception_organisation_id", "p7_lignes_bon_reception", ["organisation_id"])
    op.create_index("ix_p7_lignes_bon_reception_bon_id", "p7_lignes_bon_reception", ["bon_id"])
    op.create_index("ix_p7_lignes_bon_reception_ligne_commande_id", "p7_lignes_bon_reception", ["ligne_commande_id"])
    op.create_index("ix_p7_ligne_bon", "p7_lignes_bon_reception", ["organisation_id", "bon_id"])
    op.create_index("ix_p7_ligne_commande", "p7_lignes_bon_reception", ["organisation_id", "ligne_commande_id"])

    op.create_table(
        "p7_details_lots_reception",
        sa.Column("id_detail", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("ligne_reception_id", sa.Uuid(), nullable=False),
        sa.Column("bon_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("lot_id", sa.Uuid(), nullable=False),
        sa.Column("emplacement_id", sa.Uuid(), nullable=False),
        sa.Column("mouvement_id", sa.Uuid(), nullable=False),
        sa.Column("quantite_acceptee_stock", sa.BigInteger(), nullable=False),
        sa.Column("unite_stock", sa.String(40), nullable=False),
        sa.Column("facteur_numerateur", sa.BigInteger(), server_default="1", nullable=False),
        sa.Column("facteur_denominateur", sa.BigInteger(), server_default="1", nullable=False),
        sa.Column("peremption_observee", sa.Date(), nullable=True),
        sa.Column("provenance", sa.JSON(), server_default="{}", nullable=False),
        sa.CheckConstraint("quantite_acceptee_stock > 0", name="ck_p7_detail_quantite_positive"),
        sa.CheckConstraint("facteur_numerateur > 0 AND facteur_denominateur > 0", name="ck_p7_detail_facteur_positif"),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"], name="fk_p7_detail_organisation"),
        sa.ForeignKeyConstraint(["ligne_reception_id", "organisation_id"], ["p7_lignes_bon_reception.id_ligne_reception", "p7_lignes_bon_reception.organisation_id"], name="fk_p7_detail_ligne_org"),
        sa.ForeignKeyConstraint(["ligne_reception_id", "organisation_id", "bon_id"], ["p7_lignes_bon_reception.id_ligne_reception", "p7_lignes_bon_reception.organisation_id", "p7_lignes_bon_reception.bon_id"], name="fk_p7_detail_ligne_bon_scope"),
        sa.ForeignKeyConstraint(["bon_id", "organisation_id", "site_id"], ["p7_bons_reception.id_bon", "p7_bons_reception.organisation_id", "p7_bons_reception.site_id"], name="fk_p7_detail_bon_site_scope"),
        sa.ForeignKeyConstraint(["emplacement_id", "site_id"], ["emplacements.id_emplacement", "emplacements.site_id"], name="fk_p7_detail_emplacement_site"),
        sa.ForeignKeyConstraint(["lot_id", "organisation_id"], ["stock_lots.id", "stock_lots.organisation_id"], name="fk_p7_detail_lot_org"),
        sa.ForeignKeyConstraint(["mouvement_id"], ["stock_mouvements.id"], name="fk_p7_detail_mouvement"),
        sa.PrimaryKeyConstraint("id_detail", name="pk_p7_details_lots_reception"),
        sa.UniqueConstraint("mouvement_id", name="uq_p7_detail_mouvement"),
    )
    for column in ("organisation_id", "ligne_reception_id", "bon_id", "site_id", "lot_id", "emplacement_id"):
        op.create_index(f"ix_p7_details_lots_reception_{column}", "p7_details_lots_reception", [column])
    op.create_index("ix_p7_detail_ligne", "p7_details_lots_reception", ["organisation_id", "ligne_reception_id"])

    op.create_table(
        "p7_evenements_reception",
        sa.Column("id_evenement", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("bon_id", sa.Uuid(), nullable=False),
        sa.Column("action", sa.String(16), nullable=False),
        sa.Column("avant", sa.String(16), nullable=True),
        sa.Column("apres", sa.String(16), nullable=False),
        sa.Column("acteur_id", sa.Uuid(), nullable=False),
        sa.Column("date_utc", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.Column("justification", sa.String(2000), nullable=True),
        sa.Column("correlation_id", sa.String(120), nullable=True),
        sa.Column("empreinte", sa.String(64), nullable=False),
        sa.Column("references_json", sa.JSON(), server_default="{}", nullable=False),
        sa.CheckConstraint("action IN ('PREPARE','CONFIRME','ABANDONNE')", name="ck_p7_event_action"),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"], name="fk_p7_event_organisation"),
        sa.ForeignKeyConstraint(["bon_id", "organisation_id"], ["p7_bons_reception.id_bon", "p7_bons_reception.organisation_id"], name="fk_p7_event_bon_org"),
        sa.ForeignKeyConstraint(["acteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p7_event_acteur_org"),
        sa.PrimaryKeyConstraint("id_evenement", name="pk_p7_evenements_reception"),
    )
    op.create_index("ix_p7_evenements_reception_organisation_id", "p7_evenements_reception", ["organisation_id"])
    op.create_index("ix_p7_evenements_reception_bon_id", "p7_evenements_reception", ["bon_id"])
    op.create_index("ix_p7_event_bon_date", "p7_evenements_reception", ["organisation_id", "bon_id", "date_utc"])

    if op.get_bind().dialect.name == "postgresql":
        op.execute("""
        CREATE FUNCTION p7_evenements_reception_immutable() RETURNS trigger
        LANGUAGE plpgsql AS $$ BEGIN
            RAISE EXCEPTION 'P7 reception event journal is append-only';
        END $$
        """)
        op.execute("""
        CREATE TRIGGER p7_evenements_reception_no_update_delete
        BEFORE UPDATE OR DELETE ON p7_evenements_reception
        FOR EACH ROW EXECUTE FUNCTION p7_evenements_reception_immutable()
        """)
    elif op.get_bind().dialect.name == "sqlite":
        op.execute("CREATE TRIGGER p7_evenements_reception_no_update BEFORE UPDATE ON p7_evenements_reception BEGIN SELECT RAISE(ABORT, 'Journal P7 immuable'); END")
        op.execute("CREATE TRIGGER p7_evenements_reception_no_delete BEFORE DELETE ON p7_evenements_reception BEGIN SELECT RAISE(ABORT, 'Journal P7 immuable'); END")


def downgrade() -> None:
    bind = op.get_bind()
    if bind.dialect.name == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS p7_evenements_reception_no_update_delete ON p7_evenements_reception")
        op.execute("DROP FUNCTION IF EXISTS p7_evenements_reception_immutable()")
    elif bind.dialect.name == "sqlite":
        op.execute("DROP TRIGGER IF EXISTS p7_evenements_reception_no_update")
        op.execute("DROP TRIGGER IF EXISTS p7_evenements_reception_no_delete")
    op.drop_table("p7_evenements_reception")
    op.drop_table("p7_details_lots_reception")
    op.drop_table("p7_lignes_bon_reception")
    op.drop_table("p7_bons_reception")

"""P7 supplier returns, physical P3 outflow link and commercial outcomes.

Revision ID: p7_20261213_01
Revises: p8_20261212_01
"""
from alembic import op
import sqlalchemy as sa

revision = "p7_20261213_01"
down_revision = "p8_20261212_01"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "p7_retours_fournisseur",
        sa.Column("id_retour", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("fournisseur_id", sa.Uuid(), nullable=False),
        sa.Column("commande_id", sa.Uuid(), nullable=False),
        sa.Column("dossier_id", sa.Uuid(), nullable=True),
        sa.Column("mode_approvisionnement", sa.String(16), nullable=False),
        sa.Column("reference", sa.String(80), nullable=False),
        sa.Column("statut", sa.String(32), server_default="BROUILLON", nullable=False),
        sa.Column("revision", sa.BigInteger(), server_default="1", nullable=False),
        sa.Column("motif_general", sa.Text(), nullable=True),
        sa.Column("cle_idempotence", sa.String(120), nullable=False),
        sa.Column("cree_par", sa.Uuid(), nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("modifie_le", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id_retour", name="pk_p7_retours_fournisseur"),
        sa.UniqueConstraint("organisation_id", "reference", name="uq_p7_return_reference"),
        sa.UniqueConstraint("id_retour", "organisation_id", "site_id", "fournisseur_id", name="uq_p7_return_scope"),
        sa.UniqueConstraint("organisation_id", "cle_idempotence", name="uq_p7_return_idempotency"),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"], name="fk_p7_return_org"),
        sa.ForeignKeyConstraint(["commande_id", "organisation_id"], ["p6_commandes_fournisseur.id_commande", "p6_commandes_fournisseur.organisation_id"], name="fk_p7_return_order_scope"),
        sa.ForeignKeyConstraint(["site_id", "organisation_id"], ["sites.id_site", "sites.organisation_id"], name="fk_p7_return_site_scope"),
        sa.ForeignKeyConstraint(["fournisseur_id", "organisation_id"], ["fournisseurs.id_fournisseur", "fournisseurs.organisation_id"], name="fk_p7_return_supplier_scope"),
        sa.ForeignKeyConstraint(["dossier_id", "organisation_id", "site_id"], ["p8_dossiers_import.id_dossier", "p8_dossiers_import.organisation_id", "p8_dossiers_import.site_id"], name="fk_p7_return_import_scope"),
        sa.ForeignKeyConstraint(["cree_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p7_return_creator_scope"),
        sa.CheckConstraint("statut IN ('BROUILLON','VALIDE','EXPEDIE','CONFIRME_PHYSIQUEMENT','ACCEPTE','REFUSE','CLOTURE','ANNULE')", name="ck_p7_return_status"),
        sa.CheckConstraint("mode_approvisionnement IN ('LOCAL','IMPORTATION')", name="ck_p7_return_supply_mode"),
        sa.CheckConstraint("revision > 0 AND length(trim(reference)) > 0", name="ck_p7_return_revision_reference"),
    )
    op.create_index("ix_p7_return_org_site_status", "p7_retours_fournisseur", ["organisation_id", "site_id", "statut"])
    op.create_index("ix_p7_return_order", "p7_retours_fournisseur", ["organisation_id", "commande_id"])

    op.create_table(
        "p7_lignes_retour_fournisseur",
        sa.Column("id_ligne_retour", sa.Uuid(), nullable=False), sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False), sa.Column("fournisseur_id", sa.Uuid(), nullable=False),
        sa.Column("retour_id", sa.Uuid(), nullable=False), sa.Column("bon_reception_id", sa.Uuid(), nullable=False),
        sa.Column("detail_reception_id", sa.Uuid(), nullable=False), sa.Column("ligne_commande_id", sa.Uuid(), nullable=False),
        sa.Column("lot_id", sa.Uuid(), nullable=False), sa.Column("quantite_payante", sa.BigInteger(), nullable=False),
        sa.Column("quantite_gratuite", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("quantite_stock", sa.BigInteger(), nullable=False), sa.Column("facteur_numerateur", sa.BigInteger(), nullable=False),
        sa.Column("facteur_denominateur", sa.BigInteger(), nullable=False), sa.Column("motif", sa.String(32), nullable=False),
        sa.Column("motif_detail", sa.Text(), nullable=True),
        sa.PrimaryKeyConstraint("id_ligne_retour", name="pk_p7_lignes_retour_fournisseur"),
        sa.UniqueConstraint("id_ligne_retour", "retour_id", "organisation_id", "site_id", "fournisseur_id", name="uq_p7_return_line_scope"),
        sa.UniqueConstraint("retour_id", "detail_reception_id", name="uq_p7_return_detail_once"),
        sa.ForeignKeyConstraint(["retour_id", "organisation_id", "site_id", "fournisseur_id"], ["p7_retours_fournisseur.id_retour", "p7_retours_fournisseur.organisation_id", "p7_retours_fournisseur.site_id", "p7_retours_fournisseur.fournisseur_id"], name="fk_p7_return_line_header_scope"),
        sa.ForeignKeyConstraint(["detail_reception_id", "organisation_id", "bon_reception_id"], ["p7_details_lots_reception.id_detail", "p7_details_lots_reception.organisation_id", "p7_details_lots_reception.bon_id"], name="fk_p7_return_line_confirmed_receipt_detail"),
        sa.ForeignKeyConstraint(["ligne_commande_id", "organisation_id"], ["p6_lignes_commande_fournisseur.id_ligne", "p6_lignes_commande_fournisseur.organisation_id"], name="fk_p7_return_line_p6_scope"),
        sa.ForeignKeyConstraint(["lot_id", "organisation_id"], ["stock_lots.id", "stock_lots.organisation_id"], name="fk_p7_return_line_lot_scope"),
        sa.CheckConstraint("quantite_payante >= 0 AND quantite_gratuite >= 0 AND quantite_stock > 0 AND quantite_payante + quantite_gratuite > 0", name="ck_p7_return_line_quantities"),
        sa.CheckConstraint("facteur_numerateur > 0 AND facteur_denominateur > 0", name="ck_p7_return_line_conversion"),
        sa.CheckConstraint("motif IN ('ERREUR_LIVRAISON','ENDOMMAGE','NON_CONFORMITE','PEREMPTION','AUTRE')", name="ck_p7_return_line_reason"),
        sa.CheckConstraint("motif <> 'AUTRE' OR length(trim(coalesce(motif_detail,''))) > 0", name="ck_p7_return_line_other_reason"),
    )
    op.create_index("ix_p7_return_line_source", "p7_lignes_retour_fournisseur", ["organisation_id", "bon_reception_id", "detail_reception_id"])

    op.create_table(
        "p7_evenements_retour_fournisseur",
        sa.Column("id_evenement", sa.Uuid(), nullable=False), sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False), sa.Column("fournisseur_id", sa.Uuid(), nullable=False),
        sa.Column("retour_id", sa.Uuid(), nullable=False), sa.Column("action", sa.String(32), nullable=False),
        sa.Column("avant", sa.String(32), nullable=True), sa.Column("apres", sa.String(32), nullable=False),
        sa.Column("acteur_id", sa.Uuid(), nullable=False), sa.Column("cle_idempotence", sa.String(120), nullable=False),
        sa.Column("details", sa.JSON(), server_default="{}", nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id_evenement", name="pk_p7_evenements_retour_fournisseur"),
        sa.ForeignKeyConstraint(["retour_id", "organisation_id", "site_id", "fournisseur_id"], ["p7_retours_fournisseur.id_retour", "p7_retours_fournisseur.organisation_id", "p7_retours_fournisseur.site_id", "p7_retours_fournisseur.fournisseur_id"], name="fk_p7_return_event_scope"),
        sa.ForeignKeyConstraint(["acteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p7_return_event_actor_scope"),
        sa.UniqueConstraint("organisation_id", "cle_idempotence", name="uq_p7_return_event_idempotency"),
        sa.CheckConstraint("action IN ('CREATION','VALIDATION','EXPEDITION','CONFIRMATION_PHYSIQUE','DECISION_FOURNISSEUR','CLOTURE','ANNULATION','REGULARISATION','JUSTIFICATIF_AJOUTE')", name="ck_p7_return_event_action"),
    )
    op.create_index("ix_p7_return_event_history", "p7_evenements_retour_fournisseur", ["organisation_id", "site_id", "retour_id", "cree_le"])

    op.create_table(
        "p7_justificatifs_retour_fournisseur",
        sa.Column("id_justificatif", sa.Uuid(), nullable=False), sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False), sa.Column("fournisseur_id", sa.Uuid(), nullable=False),
        sa.Column("retour_id", sa.Uuid(), nullable=False), sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("media_type", sa.String(80), nullable=False), sa.Column("taille_octets", sa.BigInteger(), nullable=False),
        sa.Column("nom_fichier", sa.String(255), nullable=False), sa.Column("cle_stockage_prive", sa.String(500), nullable=False),
        sa.Column("ajoute_par", sa.Uuid(), nullable=False), sa.Column("ajoute_le", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id_justificatif", name="pk_p7_justificatifs_retour_fournisseur"),
        sa.ForeignKeyConstraint(["retour_id", "organisation_id", "site_id", "fournisseur_id"], ["p7_retours_fournisseur.id_retour", "p7_retours_fournisseur.organisation_id", "p7_retours_fournisseur.site_id", "p7_retours_fournisseur.fournisseur_id"], name="fk_p7_return_evidence_scope"),
        sa.ForeignKeyConstraint(["ajoute_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p7_return_evidence_actor"),
        sa.UniqueConstraint("retour_id", "sha256", name="uq_p7_return_evidence_hash"),
        sa.CheckConstraint("length(sha256)=64 AND taille_octets > 0 AND taille_octets <= 20971520", name="ck_p7_return_evidence_integrity_size"),
        sa.CheckConstraint("media_type IN ('application/pdf','image/jpeg','image/png')", name="ck_p7_return_evidence_media"),
        sa.CheckConstraint("length(trim(cle_stockage_prive)) > 0", name="ck_p7_return_evidence_storage_key"),
    )
    op.create_index("ix_p7_return_evidence_scope", "p7_justificatifs_retour_fournisseur", ["organisation_id", "site_id", "retour_id"])

    op.create_table(
        "p7_mouvements_retour_fournisseur",
        sa.Column("id_liaison", sa.Uuid(), nullable=False), sa.Column("ligne_retour_id", sa.Uuid(), nullable=False),
        sa.Column("retour_id", sa.Uuid(), nullable=False), sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False), sa.Column("fournisseur_id", sa.Uuid(), nullable=False),
        sa.Column("mouvement_id", sa.Uuid(), nullable=False), sa.Column("cree_le", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id_liaison", name="pk_p7_mouvements_retour_fournisseur"),
        sa.UniqueConstraint("ligne_retour_id", name="uq_p7_return_line_stock_movement_once"),
        sa.UniqueConstraint("mouvement_id", name="uq_p7_return_stock_movement_once"),
        sa.ForeignKeyConstraint(["ligne_retour_id", "retour_id", "organisation_id", "site_id", "fournisseur_id"], ["p7_lignes_retour_fournisseur.id_ligne_retour", "p7_lignes_retour_fournisseur.retour_id", "p7_lignes_retour_fournisseur.organisation_id", "p7_lignes_retour_fournisseur.site_id", "p7_lignes_retour_fournisseur.fournisseur_id"], name="fk_p7_return_movement_line_scope"),
        sa.ForeignKeyConstraint(["mouvement_id"], ["stock_mouvements.id"], name="fk_p7_return_stock_movement"),
    )

    op.create_table(
        "p7_regularisations_retour_fournisseur",
        sa.Column("id_regularisation", sa.Uuid(), nullable=False), sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False), sa.Column("fournisseur_id", sa.Uuid(), nullable=False),
        sa.Column("retour_id", sa.Uuid(), nullable=False), sa.Column("type_regularisation", sa.String(32), nullable=False),
        sa.Column("facture_id", sa.Uuid(), nullable=True), sa.Column("regularisation_origine_id", sa.Uuid(), nullable=True),
        sa.Column("reference_document", sa.String(160), nullable=True),
        sa.Column("montant", sa.Numeric(20, 4), nullable=True), sa.Column("devise", sa.String(3), nullable=True),
        sa.Column("motif", sa.Text(), nullable=False), sa.Column("justificatif", sa.JSON(), nullable=True),
        sa.Column("cle_idempotence", sa.String(120), nullable=False), sa.Column("cree_par", sa.Uuid(), nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id_regularisation", name="pk_p7_regularisations_retour_fournisseur"),
        sa.ForeignKeyConstraint(["retour_id", "organisation_id", "site_id", "fournisseur_id"], ["p7_retours_fournisseur.id_retour", "p7_retours_fournisseur.organisation_id", "p7_retours_fournisseur.site_id", "p7_retours_fournisseur.fournisseur_id"], name="fk_p7_return_settlement_scope"),
        sa.ForeignKeyConstraint(["facture_id", "organisation_id", "site_id", "fournisseur_id"], ["p7_factures_fournisseur.id_facture", "p7_factures_fournisseur.organisation_id", "p7_factures_fournisseur.site_id", "p7_factures_fournisseur.fournisseur_id"], name="fk_p7_return_settlement_invoice_scope"),
        sa.ForeignKeyConstraint(["regularisation_origine_id"], ["p7_regularisations_retour_fournisseur.id_regularisation"], name="fk_p7_return_settlement_reversal"),
        sa.ForeignKeyConstraint(["devise"], ["p1_devises.code"], name="fk_p7_return_settlement_currency"),
        sa.ForeignKeyConstraint(["cree_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p7_return_settlement_actor_scope"),
        sa.UniqueConstraint("organisation_id", "cle_idempotence", name="uq_p7_return_settlement_idempotency"),
        sa.CheckConstraint("type_regularisation IN ('AVOIR','REMBOURSEMENT_DECLARE','REMPLACEMENT','LIVRAISON_COMPLEMENTAIRE','ACCORD_COMMERCIAL','ANNULATION_REGULARISATION')", name="ck_p7_return_settlement_type"),
        sa.UniqueConstraint("regularisation_origine_id", name="uq_p7_return_settlement_reversal_once"),
        sa.CheckConstraint("(montant IS NULL AND devise IS NULL) OR (montant > 0 AND length(devise)=3 AND devise=upper(devise))", name="ck_p7_return_settlement_amount_currency"),
        sa.CheckConstraint("type_regularisation NOT IN ('AVOIR','REMBOURSEMENT_DECLARE') OR montant IS NOT NULL", name="ck_p7_return_settlement_amount_required"),
        sa.CheckConstraint("(type_regularisation='ANNULATION_REGULARISATION' AND regularisation_origine_id IS NOT NULL AND montant IS NULL AND facture_id IS NULL) OR (type_regularisation<>'ANNULATION_REGULARISATION' AND regularisation_origine_id IS NULL)", name="ck_p7_return_settlement_reversal_shape"),
        sa.CheckConstraint("length(trim(motif)) > 0", name="ck_p7_return_settlement_reason"),
    )
    op.create_index("ix_p7_return_settlement_scope", "p7_regularisations_retour_fournisseur", ["organisation_id", "site_id", "retour_id", "cree_le"])

    if op.get_bind().dialect.name == "postgresql":
        op.execute("""CREATE FUNCTION p7_return_line_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE h p7_retours_fournisseur%ROWTYPE; r p7_bons_reception%ROWTYPE; rl p7_lignes_bon_reception%ROWTYPE;
          d p7_details_lots_reception%ROWTYPE; c p6_commandes_fournisseur%ROWTYPE; used_paid bigint; used_free bigint;
        BEGIN
          IF TG_OP <> 'INSERT' THEN RAISE EXCEPTION 'P7 supplier-return lines are immutable'; END IF;
          SELECT * INTO h FROM p7_retours_fournisseur WHERE id_retour=NEW.retour_id AND organisation_id=NEW.organisation_id FOR UPDATE;
          SELECT * INTO d FROM p7_details_lots_reception WHERE id_detail=NEW.detail_reception_id AND organisation_id=NEW.organisation_id FOR UPDATE;
          SELECT * INTO r FROM p7_bons_reception WHERE id_bon=NEW.bon_reception_id AND organisation_id=NEW.organisation_id;
          SELECT * INTO rl FROM p7_lignes_bon_reception WHERE id_ligne_reception=d.ligne_reception_id AND organisation_id=NEW.organisation_id FOR UPDATE;
          SELECT * INTO c FROM p6_commandes_fournisseur WHERE id_commande=h.commande_id AND organisation_id=h.organisation_id;
          IF h.statut <> 'BROUILLON' OR d.bon_id <> r.id_bon OR r.statut <> 'CONFIRME'
             OR r.commande_id <> h.commande_id OR r.site_id <> h.site_id OR c.fournisseur_id <> h.fournisseur_id
             OR c.mode_approvisionnement <> h.mode_approvisionnement
             OR rl.ligne_commande_id <> NEW.ligne_commande_id OR d.lot_id <> NEW.lot_id
             OR d.site_id <> h.site_id OR NEW.facteur_numerateur <> d.facteur_numerateur OR NEW.facteur_denominateur <> d.facteur_denominateur
             OR (h.dossier_id IS NOT NULL AND NOT EXISTS (SELECT 1 FROM p8_dossiers_commandes dc
                 WHERE dc.dossier_id=h.dossier_id AND dc.commande_id=h.commande_id AND dc.organisation_id=h.organisation_id
                   AND dc.site_id=h.site_id AND dc.actif=true))
             OR ((NEW.quantite_payante+NEW.quantite_gratuite)::numeric*NEW.facteur_numerateur::numeric) <> (NEW.quantite_stock::numeric*NEW.facteur_denominateur::numeric)
             OR mod((NEW.quantite_payante+NEW.quantite_gratuite)::numeric*NEW.facteur_numerateur::numeric,NEW.facteur_denominateur::numeric) <> 0 THEN
            RAISE EXCEPTION 'P7 supplier-return line must match a confirmed receipt, original P6 order and stock conversion';
          END IF;
          SELECT coalesce(sum(l.quantite_payante),0),coalesce(sum(l.quantite_gratuite),0) INTO used_paid,used_free
            FROM p7_lignes_retour_fournisseur l JOIN p7_retours_fournisseur x ON x.id_retour=l.retour_id
            WHERE l.organisation_id=NEW.organisation_id AND x.statut <> 'ANNULE'
              AND l.detail_reception_id IN (SELECT id_detail FROM p7_details_lots_reception WHERE ligne_reception_id=rl.id_ligne_reception);
          IF NEW.quantite_payante > rl.acceptee_payante-used_paid OR NEW.quantite_gratuite > rl.acceptee_gratuite-used_free
             OR NEW.quantite_stock > d.quantite_acceptee_stock-coalesce((SELECT sum(l.quantite_stock) FROM p7_lignes_retour_fournisseur l
                  JOIN p7_retours_fournisseur x ON x.id_retour=l.retour_id WHERE l.detail_reception_id=NEW.detail_reception_id AND x.statut<>'ANNULE'),0) THEN
            RAISE EXCEPTION 'P7 supplier-return quantity exceeds eligible confirmed receipt after earlier returns';
          END IF;
          RETURN NEW;
        END $$""")
        op.execute("CREATE TRIGGER p7_return_line_guard BEFORE INSERT OR UPDATE OR DELETE ON p7_lignes_retour_fournisseur FOR EACH ROW EXECUTE FUNCTION p7_return_line_guard()")
        op.execute("""CREATE FUNCTION p7_return_header_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF TG_OP='DELETE' THEN RAISE EXCEPTION 'P7 supplier returns cannot be deleted'; END IF;
          IF ROW(NEW.organisation_id,NEW.site_id,NEW.fournisseur_id,NEW.commande_id,NEW.dossier_id,NEW.mode_approvisionnement,NEW.reference,NEW.cree_par,NEW.cree_le,NEW.cle_idempotence)
             IS DISTINCT FROM ROW(OLD.organisation_id,OLD.site_id,OLD.fournisseur_id,OLD.commande_id,OLD.dossier_id,OLD.mode_approvisionnement,OLD.reference,OLD.cree_par,OLD.cree_le,OLD.cle_idempotence)
             OR NEW.revision <> OLD.revision+1 OR NOT (
               (OLD.statut='BROUILLON' AND NEW.statut IN ('VALIDE','ANNULE')) OR
               (OLD.statut='VALIDE' AND NEW.statut IN ('EXPEDIE','ANNULE')) OR
               (OLD.statut='EXPEDIE' AND NEW.statut='CONFIRME_PHYSIQUEMENT') OR
               (OLD.statut='CONFIRME_PHYSIQUEMENT' AND NEW.statut IN ('ACCEPTE','REFUSE')) OR
               (OLD.statut IN ('ACCEPTE','REFUSE') AND NEW.statut='CLOTURE')) THEN
            RAISE EXCEPTION 'P7 supplier-return transition or immutable identity check failed';
          END IF;
          RETURN NEW;
        END $$""")
        op.execute("CREATE TRIGGER p7_return_header_guard BEFORE UPDATE OR DELETE ON p7_retours_fournisseur FOR EACH ROW EXECUTE FUNCTION p7_return_header_guard()")
        op.execute("""CREATE FUNCTION p7_return_settlement_scope_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE h p7_retours_fournisseur%ROWTYPE; eligible boolean;
        BEGIN
          SELECT * INTO h FROM p7_retours_fournisseur WHERE id_retour=NEW.retour_id
            AND organisation_id=NEW.organisation_id AND site_id=NEW.site_id FOR UPDATE;
          IF NEW.facture_id IS NOT NULL THEN
            SELECT EXISTS (SELECT 1 FROM p7_factures_fournisseur f JOIN p7_lignes_facture_fournisseur fl
                ON fl.facture_id=f.id_facture AND fl.organisation_id=f.organisation_id
              WHERE f.id_facture=NEW.facture_id AND f.organisation_id=NEW.organisation_id
                AND f.site_id=NEW.site_id AND f.fournisseur_id=NEW.fournisseur_id
                AND fl.commande_id=h.commande_id AND (h.dossier_id IS NULL OR f.dossier_id=h.dossier_id)) INTO eligible;
            IF NOT eligible THEN RAISE EXCEPTION 'P7 supplier-return settlement invoice is outside the original order, supplier, site or dossier'; END IF;
          END IF;
          IF NEW.regularisation_origine_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM p7_regularisations_retour_fournisseur origin
             WHERE origin.id_regularisation=NEW.regularisation_origine_id
               AND origin.retour_id=NEW.retour_id AND origin.organisation_id=NEW.organisation_id
               AND origin.site_id=NEW.site_id AND origin.fournisseur_id=NEW.fournisseur_id
               AND origin.type_regularisation <> 'ANNULATION_REGULARISATION') THEN
            RAISE EXCEPTION 'P7 supplier-return reversal must reference an original regularization in the same return scope';
          END IF;
          IF h.statut NOT IN ('CONFIRME_PHYSIQUEMENT','ACCEPTE','REFUSE') THEN
            RAISE EXCEPTION 'P7 supplier-return settlement requires physical confirmation';
          END IF;
          RETURN NEW;
        END $$""")
        op.execute("CREATE TRIGGER p7_return_settlement_scope_guard BEFORE INSERT ON p7_regularisations_retour_fournisseur FOR EACH ROW EXECUTE FUNCTION p7_return_settlement_scope_guard()")
        for table, fn in (("p7_evenements_retour_fournisseur","p7_return_event_immutable"),("p7_regularisations_retour_fournisseur","p7_return_settlement_immutable"),("p7_mouvements_retour_fournisseur","p7_return_movement_immutable"),("p7_justificatifs_retour_fournisseur","p7_return_evidence_immutable")):
            op.execute(f"CREATE FUNCTION {fn}() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'P7 supplier return journals are append-only'; END $$")
            op.execute(f"CREATE TRIGGER {fn}_guard BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION {fn}()")


def downgrade():
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS p7_return_settlement_scope_guard ON p7_regularisations_retour_fournisseur")
        op.execute("DROP FUNCTION IF EXISTS p7_return_settlement_scope_guard()")
        for fn, table in (("p7_return_line_guard","p7_lignes_retour_fournisseur"),("p7_return_header_guard","p7_retours_fournisseur"),
                          ("p7_return_event_immutable","p7_evenements_retour_fournisseur"),
                          ("p7_return_settlement_immutable","p7_regularisations_retour_fournisseur"),
                          ("p7_return_movement_immutable","p7_mouvements_retour_fournisseur"),
                          ("p7_return_evidence_immutable","p7_justificatifs_retour_fournisseur")):
            op.execute(f"DROP TRIGGER IF EXISTS {fn}_guard ON {table}")
            op.execute(f"DROP FUNCTION IF EXISTS {fn}()")
    op.drop_table("p7_regularisations_retour_fournisseur")
    op.drop_table("p7_mouvements_retour_fournisseur")
    op.drop_index("ix_p7_return_evidence_scope", table_name="p7_justificatifs_retour_fournisseur")
    op.drop_table("p7_justificatifs_retour_fournisseur")
    op.drop_index("ix_p7_return_event_history", table_name="p7_evenements_retour_fournisseur")
    op.drop_table("p7_evenements_retour_fournisseur")
    op.drop_index("ix_p7_return_line_source", table_name="p7_lignes_retour_fournisseur")
    op.drop_table("p7_lignes_retour_fournisseur")
    op.drop_index("ix_p7_return_order", table_name="p7_retours_fournisseur")
    op.drop_index("ix_p7_return_org_site_status", table_name="p7_retours_fournisseur")
    op.drop_table("p7_retours_fournisseur")

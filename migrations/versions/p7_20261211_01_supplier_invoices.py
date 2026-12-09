"""P7 definitive supplier invoices with immutable versions and line reconciliation.

P6 commercial snapshots, confirmed P7 receipts and P8 import payments remain
owned by their existing modules. This migration only adds invoice evidence.
"""
from uuid import UUID, uuid5

import sqlalchemy as sa
from alembic import op

revision = "p7_20261211_01"
down_revision = "p8_20261210_01"
branch_labels = None
depends_on = None

_NAMESPACE = UUID("7a670748-607e-4bfd-bfb5-c8159dc281e5")
_PERMISSIONS = (
    ("facture_fournisseur.consulter", "Consulter les factures fournisseurs définitives"),
    ("facture_fournisseur.enregistrer", "Enregistrer une facture fournisseur définitive"),
    ("facture_fournisseur.corriger", "Créer une nouvelle version corrective de facture"),
    ("facture_fournisseur.statut.modifier", "Faire évoluer le traitement d'une facture fournisseur"),
    ("facture_fournisseur.justificatif.gerer", "Gérer les justificatifs de facture fournisseur"),
)


def _register_permissions():
    bind = op.get_bind()
    for code, label in _PERMISSIONS:
        expected = uuid5(_NAMESPACE, "permission:" + code)
        bind.execute(sa.text("""INSERT INTO permissions (id_permission, code, nom)
          VALUES (:id,:code,:label) ON CONFLICT (code) DO NOTHING""").bindparams(
              id=expected, code=code, label=label))
        actual = bind.execute(sa.text("SELECT id_permission FROM permissions WHERE code=:code").bindparams(code=code)).scalar_one()
        if actual != expected:
            raise RuntimeError(f"Permission {code!r} déjà enregistrée avec un UUID inattendu.")


def upgrade():
    op.create_table(
        "p7_factures_fournisseur",
        sa.Column("id_facture", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("fournisseur_id", sa.Uuid(), nullable=False),
        sa.Column("dossier_id", sa.Uuid(), nullable=True),
        sa.Column("reference_fournisseur", sa.String(120), nullable=False),
        sa.Column("date_facture", sa.Date(), nullable=False),
        sa.Column("cree_par", sa.Uuid(), nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"], name="fk_p7_factures_fournisseur_org"),
        sa.ForeignKeyConstraint(["site_id", "organisation_id"], ["sites.id_site", "sites.organisation_id"], name="fk_p7_invoice_site_org"),
        sa.ForeignKeyConstraint(["fournisseur_id", "organisation_id"], ["fournisseurs.id_fournisseur", "fournisseurs.organisation_id"], name="fk_p7_invoice_supplier_org"),
        sa.ForeignKeyConstraint(["dossier_id", "organisation_id", "site_id"], ["p8_dossiers_import.id_dossier", "p8_dossiers_import.organisation_id", "p8_dossiers_import.site_id"], name="fk_p7_invoice_dossier_scope"),
        sa.ForeignKeyConstraint(["cree_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p7_invoice_creator_org"),
        sa.PrimaryKeyConstraint("id_facture"),
        sa.UniqueConstraint("organisation_id", "fournisseur_id", "reference_fournisseur", name="uq_p7_invoice_supplier_reference"),
        sa.UniqueConstraint("id_facture", "organisation_id", "site_id", "fournisseur_id", name="uq_p7_invoice_scope"),
    )
    op.create_index("ix_p7_invoice_org_site_date", "p7_factures_fournisseur", ["organisation_id", "site_id", "date_facture"])
    op.create_index("ix_p7_invoice_dossier", "p7_factures_fournisseur", ["organisation_id", "dossier_id"])
    op.create_index("ix_p7_invoice_supplier", "p7_factures_fournisseur", ["organisation_id", "fournisseur_id"])
    op.create_table(
        "p7_versions_facture_fournisseur",
        sa.Column("id_version", sa.Uuid(), nullable=False), sa.Column("facture_id", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False), sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("fournisseur_id", sa.Uuid(), nullable=False), sa.Column("revision", sa.Integer(), nullable=False),
        sa.Column("date_facture", sa.Date(), nullable=False), sa.Column("devise", sa.String(3), nullable=False),
        sa.Column("montant_ht", sa.Numeric(20, 4)), sa.Column("montant_taxes", sa.Numeric(20, 4)), sa.Column("montant_ttc", sa.Numeric(20, 4)),
        sa.Column("base_fiscale", sa.String(16), nullable=False), sa.Column("conditions_fiscales", sa.JSON(), server_default="{}", nullable=False),
        sa.Column("statut", sa.String(16), server_default="ENREGISTREE", nullable=False), sa.Column("motif_correction", sa.Text()),
        sa.Column("cle_idempotence", sa.String(120), nullable=False), sa.Column("fingerprint", sa.String(64), nullable=False), sa.Column("cree_par", sa.Uuid(), nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["facture_id", "organisation_id", "site_id", "fournisseur_id"], ["p7_factures_fournisseur.id_facture", "p7_factures_fournisseur.organisation_id", "p7_factures_fournisseur.site_id", "p7_factures_fournisseur.fournisseur_id"], name="fk_p7_invoice_version_root_scope"),
        sa.ForeignKeyConstraint(["devise"], ["p1_devises.code"], name="fk_p7_invoice_currency"),
        sa.ForeignKeyConstraint(["cree_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p7_invoice_version_creator_org"),
        sa.CheckConstraint("revision > 0", name="ck_p7_invoice_revision"),
        sa.CheckConstraint("statut IN ('ENREGISTREE','RAPPROCHEE','CONTESTEE','ANNULEE')", name="ck_p7_invoice_status"),
        sa.CheckConstraint("base_fiscale IN ('HT','TTC','NON_PRECISEE')", name="ck_p7_invoice_tax_basis"),
        sa.CheckConstraint("(montant_ht IS NULL OR montant_ht >= 0) AND (montant_taxes IS NULL OR montant_taxes >= 0) AND (montant_ttc IS NULL OR montant_ttc >= 0)", name="ck_p7_invoice_amounts_nonnegative"),
        sa.CheckConstraint("montant_ht IS NOT NULL OR montant_taxes IS NOT NULL OR montant_ttc IS NOT NULL", name="ck_p7_invoice_amount_present"),
        sa.CheckConstraint("length(devise) = 3 AND devise = upper(devise)", name="ck_p7_invoice_currency_format"),
        sa.PrimaryKeyConstraint("id_version"),
        sa.UniqueConstraint("facture_id", "revision", name="uq_p7_invoice_version"),
        sa.UniqueConstraint("organisation_id", "cle_idempotence", name="uq_p7_invoice_version_idempotency"),
        sa.UniqueConstraint("id_version", "facture_id", "organisation_id", "site_id", "fournisseur_id", name="uq_p7_invoice_version_scope"),
    )
    op.create_index("ix_p7_invoice_version_status", "p7_versions_facture_fournisseur", ["organisation_id", "site_id", "statut"])
    op.create_table(
        "p7_lignes_facture_fournisseur",
        sa.Column("id_ligne_facture", sa.Uuid(), nullable=False), sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column("facture_id", sa.Uuid(), nullable=False), sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False), sa.Column("fournisseur_id", sa.Uuid(), nullable=False),
        sa.Column("commande_id", sa.Uuid(), nullable=False), sa.Column("ligne_commande_id", sa.Uuid(), nullable=False),
        sa.Column("bon_reception_id", sa.Uuid()), sa.Column("ligne_reception_id", sa.Uuid()),
        sa.Column("quantite_payante", sa.BigInteger(), nullable=False), sa.Column("quantite_gratuite", sa.BigInteger(), server_default="0", nullable=False),
        sa.Column("quantite_commandee_payante_snapshot", sa.BigInteger(), nullable=False),
        sa.Column("quantite_commandee_gratuite_snapshot", sa.BigInteger(), nullable=False),
        sa.Column("quantite_recue_acceptee_payante_snapshot", sa.BigInteger(), nullable=False),
        sa.Column("quantite_recue_acceptee_gratuite_snapshot", sa.BigInteger(), nullable=False),
        sa.Column("prix_unitaire", sa.Numeric(20, 4)), sa.Column("montant_ligne", sa.Numeric(20, 4)),
        sa.Column("devise", sa.String(3), nullable=False), sa.Column("base_prix", sa.String(16), nullable=False),
        sa.Column("description_snapshot", sa.String(500)),
        sa.ForeignKeyConstraint(["version_id", "facture_id", "organisation_id", "site_id", "fournisseur_id"], ["p7_versions_facture_fournisseur.id_version", "p7_versions_facture_fournisseur.facture_id", "p7_versions_facture_fournisseur.organisation_id", "p7_versions_facture_fournisseur.site_id", "p7_versions_facture_fournisseur.fournisseur_id"], name="fk_p7_invoice_line_version_scope"),
        sa.ForeignKeyConstraint(["ligne_commande_id", "organisation_id"], ["p6_lignes_commande_fournisseur.id_ligne", "p6_lignes_commande_fournisseur.organisation_id"], name="fk_p7_invoice_line_p6_scope"),
        sa.ForeignKeyConstraint(["bon_reception_id", "organisation_id"], ["p7_bons_reception.id_bon", "p7_bons_reception.organisation_id"], name="fk_p7_invoice_line_receipt_scope"),
        sa.ForeignKeyConstraint(["ligne_reception_id", "organisation_id", "bon_reception_id"], ["p7_lignes_bon_reception.id_ligne_reception", "p7_lignes_bon_reception.organisation_id", "p7_lignes_bon_reception.bon_id"], name="fk_p7_invoice_line_receipt_line_scope"),
        sa.ForeignKeyConstraint(["devise"], ["p1_devises.code"], name="fk_p7_invoice_line_currency"),
        sa.CheckConstraint("quantite_payante >= 0 AND quantite_gratuite >= 0 AND (quantite_payante + quantite_gratuite) > 0", name="ck_p7_invoice_line_quantities"),
        sa.CheckConstraint("quantite_commandee_payante_snapshot >= 0 AND quantite_commandee_gratuite_snapshot >= 0 AND quantite_recue_acceptee_payante_snapshot >= 0 AND quantite_recue_acceptee_gratuite_snapshot >= 0", name="ck_p7_invoice_line_comparison_quantities"),
        sa.CheckConstraint("prix_unitaire IS NULL OR prix_unitaire >= 0", name="ck_p7_invoice_line_price"),
        sa.CheckConstraint("montant_ligne IS NULL OR montant_ligne >= 0", name="ck_p7_invoice_line_amount"),
        sa.CheckConstraint("(bon_reception_id IS NULL) = (ligne_reception_id IS NULL)", name="ck_p7_invoice_line_receipt_pair"),
        sa.CheckConstraint("base_prix IN ('HT','TTC','NON_PRECISEE')", name="ck_p7_invoice_line_price_basis"),
        sa.CheckConstraint("length(devise) = 3 AND devise = upper(devise)", name="ck_p7_invoice_line_currency_format"),
        sa.PrimaryKeyConstraint("id_ligne_facture"),
        sa.UniqueConstraint("id_ligne_facture", "facture_id", "organisation_id", "site_id", "fournisseur_id", name="uq_p7_invoice_line_scope"),
        sa.UniqueConstraint("version_id", "ligne_commande_id", name="uq_p7_invoice_version_order_line"),
    )
    op.create_index("ix_p7_invoice_line_scope", "p7_lignes_facture_fournisseur", ["organisation_id", "site_id", "facture_id"])
    op.create_index("ix_p7_invoice_line_p6", "p7_lignes_facture_fournisseur", ["organisation_id", "ligne_commande_id"])
    op.create_table(
        "p7_evenements_facture_fournisseur",
        sa.Column("id_evenement", sa.Uuid(), nullable=False), sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column("facture_id", sa.Uuid(), nullable=False), sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False), sa.Column("fournisseur_id", sa.Uuid(), nullable=False),
        sa.Column("action", sa.String(32), nullable=False), sa.Column("acteur_id", sa.Uuid(), nullable=False),
        sa.Column("details", sa.JSON(), server_default="{}", nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["version_id", "facture_id", "organisation_id", "site_id", "fournisseur_id"], ["p7_versions_facture_fournisseur.id_version", "p7_versions_facture_fournisseur.facture_id", "p7_versions_facture_fournisseur.organisation_id", "p7_versions_facture_fournisseur.site_id", "p7_versions_facture_fournisseur.fournisseur_id"], name="fk_p7_invoice_event_version_scope"),
        sa.ForeignKeyConstraint(["acteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p7_invoice_event_actor_org"),
        sa.PrimaryKeyConstraint("id_evenement"),
    )
    op.create_index("ix_p7_invoice_event_scope_date", "p7_evenements_facture_fournisseur", ["organisation_id", "site_id", "facture_id", "cree_le"])
    op.create_table(
        "p7_justificatifs_facture_fournisseur",
        sa.Column("id_justificatif", sa.Uuid(), nullable=False), sa.Column("version_id", sa.Uuid(), nullable=False),
        sa.Column("facture_id", sa.Uuid(), nullable=False), sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False), sa.Column("fournisseur_id", sa.Uuid(), nullable=False),
        sa.Column("cle_stockage_prive", sa.String(500), nullable=False), sa.Column("nom_fichier", sa.String(255), nullable=False),
        sa.Column("type_media", sa.String(120), nullable=False), sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("ajoute_par", sa.Uuid(), nullable=False), sa.Column("ajoute_le", sa.DateTime(timezone=True), server_default=sa.text("now()"), nullable=False),
        sa.ForeignKeyConstraint(["version_id", "facture_id", "organisation_id", "site_id", "fournisseur_id"], ["p7_versions_facture_fournisseur.id_version", "p7_versions_facture_fournisseur.facture_id", "p7_versions_facture_fournisseur.organisation_id", "p7_versions_facture_fournisseur.site_id", "p7_versions_facture_fournisseur.fournisseur_id"], name="fk_p7_invoice_evidence_version_scope"),
        sa.ForeignKeyConstraint(["ajoute_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p7_invoice_evidence_actor_org"),
        sa.PrimaryKeyConstraint("id_justificatif"),
        sa.CheckConstraint("length(sha256) = 64", name="ck_p7_invoice_evidence_sha256"),
    )
    op.create_index("ix_p7_invoice_evidence_scope", "p7_justificatifs_facture_fournisseur", ["organisation_id", "site_id", "facture_id"])
    if op.get_bind().dialect.name == "postgresql":
        op.execute("""CREATE FUNCTION p7_invoice_reject_mutation() RETURNS trigger LANGUAGE plpgsql AS $$
          BEGIN RAISE EXCEPTION 'P7 supplier invoice evidence is append-only'; END $$""")
        op.execute("""CREATE FUNCTION p7_invoice_line_scope_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE root p7_factures_fournisseur%ROWTYPE; version_row p7_versions_facture_fournisseur%ROWTYPE;
                command_row p6_commandes_fournisseur%ROWTYPE;
                receipt p7_bons_reception%ROWTYPE; line_row p6_lignes_commande_fournisseur%ROWTYPE;
        BEGIN
          SELECT * INTO root FROM p7_factures_fournisseur WHERE id_facture=NEW.facture_id
            AND organisation_id=NEW.organisation_id AND site_id=NEW.site_id
            AND fournisseur_id=NEW.fournisseur_id FOR UPDATE;
          IF root.id_facture IS NULL THEN RAISE EXCEPTION 'P7 invoice line root scope mismatch'; END IF;
          SELECT * INTO version_row FROM p7_versions_facture_fournisseur WHERE id_version=NEW.version_id
            AND facture_id=NEW.facture_id AND organisation_id=NEW.organisation_id;
          IF version_row.id_version IS NULL OR version_row.devise<>NEW.devise THEN
            RAISE EXCEPTION 'P7 invoice line currency must match its invoice version'; END IF;
          SELECT * INTO command_row FROM p6_commandes_fournisseur WHERE id_commande=NEW.commande_id
            AND organisation_id=NEW.organisation_id AND site_id=NEW.site_id
            AND fournisseur_id=NEW.fournisseur_id AND statut IN ('VALIDEE','TRANSMISE') FOR UPDATE;
          IF command_row.id_commande IS NULL THEN RAISE EXCEPTION 'P7 invoice line P6 order is not eligible in this scope'; END IF;
          SELECT * INTO line_row FROM p6_lignes_commande_fournisseur WHERE id_ligne=NEW.ligne_commande_id
            AND organisation_id=NEW.organisation_id AND commande_id=NEW.commande_id;
          IF line_row.id_ligne IS NULL THEN RAISE EXCEPTION 'P7 invoice line does not belong to its P6 order'; END IF;
          IF root.dossier_id IS NOT NULL AND NOT EXISTS (
            SELECT 1 FROM p8_dossiers_commandes dl WHERE dl.organisation_id=NEW.organisation_id
              AND dl.site_id=NEW.site_id AND dl.dossier_id=root.dossier_id
              AND dl.commande_id=NEW.commande_id AND dl.actif
              AND command_row.mode_approvisionnement='IMPORTATION'
          ) THEN RAISE EXCEPTION 'P7 invoice order is not actively linked to its P8 dossier'; END IF;
          IF NEW.bon_reception_id IS NOT NULL THEN
            SELECT * INTO receipt FROM p7_bons_reception WHERE id_bon=NEW.bon_reception_id
              AND organisation_id=NEW.organisation_id AND site_id=NEW.site_id
              AND commande_id=NEW.commande_id AND statut='CONFIRME';
            IF receipt.id_bon IS NULL OR NOT EXISTS (
              SELECT 1 FROM p7_lignes_bon_reception rl WHERE rl.id_ligne_reception=NEW.ligne_reception_id
                AND rl.bon_id=NEW.bon_reception_id AND rl.organisation_id=NEW.organisation_id
                AND rl.ligne_commande_id=NEW.ligne_commande_id
            ) THEN RAISE EXCEPTION 'P7 invoice receipt reference must be a confirmed matching receipt line'; END IF;
          END IF;
          IF EXISTS (SELECT 1 FROM p7_evenements_facture_fournisseur ev
             WHERE ev.version_id=NEW.version_id AND ev.facture_id=NEW.facture_id
               AND ev.organisation_id=NEW.organisation_id) THEN
            RAISE EXCEPTION 'P7 invoice version lines are immutable after its event is recorded';
          END IF;
          RETURN NEW;
        END $$""")
        op.execute("CREATE TRIGGER p7_invoice_line_scope_insert BEFORE INSERT ON p7_lignes_facture_fournisseur FOR EACH ROW EXECUTE FUNCTION p7_invoice_line_scope_guard()")
        for table, trigger in (
            ("p7_factures_fournisseur", "p7_invoice_root_immutable"),
            ("p7_versions_facture_fournisseur", "p7_invoice_version_immutable"),
            ("p7_lignes_facture_fournisseur", "p7_invoice_line_immutable"),
            ("p7_evenements_facture_fournisseur", "p7_invoice_event_immutable"),
            ("p7_justificatifs_facture_fournisseur", "p7_invoice_evidence_immutable"),
        ):
            op.execute(f"CREATE TRIGGER {trigger} BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION p7_invoice_reject_mutation()")
    _register_permissions()


def downgrade():
    raise NotImplementedError("P7 definitive supplier invoices are historical evidence; use a reviewed forward-repair plan instead of destructive downgrade.")

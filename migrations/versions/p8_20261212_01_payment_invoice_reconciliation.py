"""Affectations financières séparées entre paiements P8 et factures P7."""
import sqlalchemy as sa
from alembic import op

revision = "p8_20261212_01"
down_revision = "p7_20261211_01"
branch_labels = None
depends_on = None


def upgrade():
    op.create_table(
        "p8_affectations_paiement_facture",
        sa.Column("id_affectation_facture", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("dossier_id", sa.Uuid(), nullable=False),
        sa.Column("fournisseur_id", sa.Uuid(), nullable=False),
        sa.Column("paiement_id", sa.Uuid(), nullable=False),
        sa.Column("facture_id", sa.Uuid(), nullable=False),
        sa.Column("version_facture_id", sa.Uuid(), nullable=False),
        sa.Column("montant", sa.Numeric(20, 4), nullable=False),
        sa.Column("devise", sa.String(3), nullable=False),
        sa.Column("statut", sa.String(12), server_default="ACTIVE", nullable=False),
        sa.Column("cle_idempotence", sa.String(120), nullable=False),
        sa.Column("cree_par", sa.Uuid(), nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("annule_par", sa.Uuid(), nullable=True),
        sa.Column("annule_le", sa.DateTime(timezone=True), nullable=True),
        sa.Column("motif_annulation", sa.String(2000), nullable=True),
        sa.PrimaryKeyConstraint("id_affectation_facture", name="pk_p8_affectations_paiement_facture"),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"], name="fk_p8_payment_invoice_org"),
        sa.ForeignKeyConstraint(["paiement_id", "organisation_id", "site_id", "dossier_id", "fournisseur_id"],
            ["p8_paiements_import.id_paiement", "p8_paiements_import.organisation_id", "p8_paiements_import.site_id", "p8_paiements_import.dossier_id", "p8_paiements_import.fournisseur_id"], name="fk_p8_payment_invoice_payment_scope"),
        sa.ForeignKeyConstraint(["facture_id", "organisation_id", "site_id", "fournisseur_id"],
            ["p7_factures_fournisseur.id_facture", "p7_factures_fournisseur.organisation_id", "p7_factures_fournisseur.site_id", "p7_factures_fournisseur.fournisseur_id"], name="fk_p8_payment_invoice_invoice_scope"),
        sa.ForeignKeyConstraint(["version_facture_id", "facture_id", "organisation_id", "site_id", "fournisseur_id"],
            ["p7_versions_facture_fournisseur.id_version", "p7_versions_facture_fournisseur.facture_id", "p7_versions_facture_fournisseur.organisation_id", "p7_versions_facture_fournisseur.site_id", "p7_versions_facture_fournisseur.fournisseur_id"], name="fk_p8_payment_invoice_version_scope"),
        sa.ForeignKeyConstraint(["cree_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p8_payment_invoice_creator_org"),
        sa.ForeignKeyConstraint(["annule_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p8_payment_invoice_canceller_org"),
        sa.ForeignKeyConstraint(["devise"], ["p1_devises.code"], name="fk_p8_payment_invoice_currency"),
        sa.UniqueConstraint("id_affectation_facture", "organisation_id", "site_id", "dossier_id", "fournisseur_id", name="uq_p8_payment_invoice_allocation_scope"),
        sa.UniqueConstraint("organisation_id", "cle_idempotence", name="uq_p8_payment_invoice_allocation_idempotency"),
        sa.CheckConstraint("montant > 0", name="ck_p8_payment_invoice_amount_positive"),
        sa.CheckConstraint("length(devise) = 3 AND devise = upper(devise)", name="ck_p8_payment_invoice_currency_format"),
        sa.CheckConstraint("statut IN ('ACTIVE','ANNULEE')", name="ck_p8_payment_invoice_status"),
        sa.CheckConstraint("length(trim(cle_idempotence)) > 0", name="ck_p8_payment_invoice_idempotency"),
        sa.CheckConstraint("(statut = 'ACTIVE' AND annule_par IS NULL AND annule_le IS NULL AND motif_annulation IS NULL) OR (statut = 'ANNULEE' AND annule_par IS NOT NULL AND annule_le IS NOT NULL AND length(trim(coalesce(motif_annulation, ''))) > 0)", name="ck_p8_payment_invoice_cancel"),
    )
    op.create_index("ix_p8_payment_invoice_payment", "p8_affectations_paiement_facture", ["organisation_id", "paiement_id", "statut"])
    op.create_index("ix_p8_payment_invoice_invoice", "p8_affectations_paiement_facture", ["organisation_id", "facture_id", "version_facture_id", "statut"])
    if op.get_bind().dialect.name == "postgresql":
        op.execute("""CREATE FUNCTION p8_payment_invoice_allocation_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE d p8_dossiers_import%ROWTYPE; p p8_paiements_import%ROWTYPE; f p7_factures_fournisseur%ROWTYPE;
          v p7_versions_facture_fournisseur%ROWTYPE; latest uuid; used_payment numeric; used_invoice numeric;
        BEGIN
          IF TG_OP='DELETE' THEN RAISE EXCEPTION 'P8 invoice allocations are immutable; cancel with a reason'; END IF;
          IF TG_OP='UPDATE' THEN
            IF OLD.statut<>'ACTIVE' OR NEW.statut<>'ANNULEE'
              OR NEW.id_affectation_facture IS DISTINCT FROM OLD.id_affectation_facture
              OR NEW.organisation_id IS DISTINCT FROM OLD.organisation_id OR NEW.site_id IS DISTINCT FROM OLD.site_id
              OR NEW.dossier_id IS DISTINCT FROM OLD.dossier_id OR NEW.fournisseur_id IS DISTINCT FROM OLD.fournisseur_id
              OR NEW.paiement_id IS DISTINCT FROM OLD.paiement_id OR NEW.facture_id IS DISTINCT FROM OLD.facture_id
              OR NEW.version_facture_id IS DISTINCT FROM OLD.version_facture_id OR NEW.montant IS DISTINCT FROM OLD.montant
              OR NEW.devise IS DISTINCT FROM OLD.devise OR NEW.cle_idempotence IS DISTINCT FROM OLD.cle_idempotence
              OR NEW.cree_par IS DISTINCT FROM OLD.cree_par OR NEW.cree_le IS DISTINCT FROM OLD.cree_le
              OR NEW.annule_par IS NULL OR NEW.annule_le IS NULL OR NEW.motif_annulation IS NULL
              OR length(trim(NEW.motif_annulation))=0 THEN
              RAISE EXCEPTION 'P8 invoice allocation only permits a reasoned cancellation';
            END IF;
            RETURN NEW;
          END IF;
          SELECT * INTO d FROM p8_dossiers_import WHERE id_dossier=NEW.dossier_id
            AND organisation_id=NEW.organisation_id AND site_id=NEW.site_id FOR UPDATE;
          SELECT * INTO p FROM p8_paiements_import WHERE id_paiement=NEW.paiement_id
            AND organisation_id=NEW.organisation_id AND site_id=NEW.site_id AND dossier_id=NEW.dossier_id
            AND fournisseur_id=NEW.fournisseur_id FOR UPDATE;
          SELECT * INTO f FROM p7_factures_fournisseur WHERE id_facture=NEW.facture_id
            AND organisation_id=NEW.organisation_id AND site_id=NEW.site_id AND fournisseur_id=NEW.fournisseur_id FOR UPDATE;
          SELECT * INTO v FROM p7_versions_facture_fournisseur WHERE id_version=NEW.version_facture_id
            AND facture_id=NEW.facture_id AND organisation_id=NEW.organisation_id AND site_id=NEW.site_id
            AND fournisseur_id=NEW.fournisseur_id;
          SELECT id_version INTO latest FROM p7_versions_facture_fournisseur WHERE facture_id=NEW.facture_id
            AND organisation_id=NEW.organisation_id ORDER BY revision DESC LIMIT 1;
          IF d.id_dossier IS NULL OR d.statut NOT IN ('BROUILLON','OUVERT')
            OR p.id_paiement IS NULL OR p.statut<>'ENREGISTRE' OR f.id_facture IS NULL
            OR f.dossier_id IS DISTINCT FROM NEW.dossier_id
            OR NEW.statut<>'ACTIVE' OR v.id_version IS NULL OR v.id_version IS DISTINCT FROM latest
            OR v.statut NOT IN ('ENREGISTREE','RAPPROCHEE') OR v.montant_ttc IS NULL
            OR NEW.devise<>p.devise OR NEW.devise<>v.devise THEN
            RAISE EXCEPTION 'P8 invoice allocation requires an active payment and current eligible invoice in the same scope and currency';
          END IF;
          SELECT coalesce(sum(montant),0) INTO used_payment FROM p8_affectations_paiement_facture
            WHERE paiement_id=NEW.paiement_id AND organisation_id=NEW.organisation_id AND statut='ACTIVE';
          SELECT coalesce(sum(montant),0) INTO used_invoice FROM p8_affectations_paiement_facture
            WHERE facture_id=NEW.facture_id AND organisation_id=NEW.organisation_id AND statut='ACTIVE';
          IF NEW.montant<=0 OR NEW.montant>p.montant-used_payment OR NEW.montant>v.montant_ttc-used_invoice THEN
            RAISE EXCEPTION 'P8 invoice allocation exceeds paid amount or current invoice balance';
          END IF;
          RETURN NEW;
        END $$""")
        op.execute("CREATE TRIGGER p8_payment_invoice_allocation_guard BEFORE INSERT OR UPDATE OR DELETE ON p8_affectations_paiement_facture FOR EACH ROW EXECUTE FUNCTION p8_payment_invoice_allocation_guard()")


def downgrade():
    if op.get_bind().dialect.name == "postgresql":
        op.execute("DROP TRIGGER IF EXISTS p8_payment_invoice_allocation_guard ON p8_affectations_paiement_facture")
        op.execute("DROP FUNCTION IF EXISTS p8_payment_invoice_allocation_guard()")
    op.drop_table("p8_affectations_paiement_facture")

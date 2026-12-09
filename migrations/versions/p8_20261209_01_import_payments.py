"""P8-IMP-03A: paiements d'importation et affectations traçables."""
from uuid import UUID, uuid5

import sqlalchemy as sa
from alembic import op

revision = "p8_20261209_01"
down_revision = "p8_20261208_01"
branch_labels = None
depends_on = None

_NAMESPACE = UUID("5e0d5c59-9934-40a6-b798-92d3d544667d")
_PERMISSIONS = (
    ("paiement_import.consulter", "Consulter les règlements déclarés des dossiers d'importation"),
    ("paiement_import.enregistrer", "Enregistrer un paiement fournisseur d'importation"),
    ("paiement_import.affecter", "Affecter et rapprocher un paiement d'importation"),
    ("paiement_import.annuler", "Annuler un paiement ou une affectation avec motif"),
    ("paiement_import.convertir", "Consulter et lier une conversion P1 à un paiement d'importation"),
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
            raise RuntimeError(f"Permission P8 {code!r} déjà enregistrée avec un UUID inattendu.")


def upgrade():
    op.create_table(
        "p8_paiements_import",
        sa.Column("id_paiement", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("dossier_id", sa.Uuid(), nullable=False),
        sa.Column("fournisseur_id", sa.Uuid(), nullable=False),
        sa.Column("reference", sa.String(120), nullable=False),
        sa.Column("date_paiement", sa.Date(), nullable=False),
        sa.Column("montant", sa.Numeric(20, 4), nullable=False),
        sa.Column("devise", sa.String(3), nullable=False),
        sa.Column("moyen_paiement", sa.String(40), nullable=False),
        sa.Column("observations", sa.String(2000), nullable=True),
        sa.Column("statut", sa.String(16), server_default="ENREGISTRE", nullable=False),
        sa.Column("revision", sa.BigInteger(), server_default="1", nullable=False),
        sa.Column("cle_idempotence", sa.String(120), nullable=False),
        sa.Column("cree_par", sa.Uuid(), nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("annule_par", sa.Uuid(), nullable=True),
        sa.Column("annule_le", sa.DateTime(timezone=True), nullable=True),
        sa.Column("motif_annulation", sa.String(2000), nullable=True),
        sa.PrimaryKeyConstraint("id_paiement", name="pk_p8_paiements_import"),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"], name="fk_p8_payment_org"),
        sa.ForeignKeyConstraint(["dossier_id", "organisation_id", "site_id"], ["p8_dossiers_import.id_dossier", "p8_dossiers_import.organisation_id", "p8_dossiers_import.site_id"], name="fk_p8_payment_dossier_scope"),
        sa.ForeignKeyConstraint(["fournisseur_id", "organisation_id"], ["fournisseurs.id_fournisseur", "fournisseurs.organisation_id"], name="fk_p8_payment_supplier_org"),
        sa.ForeignKeyConstraint(["cree_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p8_payment_creator_org"),
        sa.ForeignKeyConstraint(["annule_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p8_payment_canceller_org"),
        sa.ForeignKeyConstraint(["devise"], ["p1_devises.code"], name="fk_p8_payment_currency"),
        sa.UniqueConstraint("organisation_id", "reference", name="uq_p8_payment_org_reference"),
        sa.UniqueConstraint("organisation_id", "cle_idempotence", name="uq_p8_payment_idempotency"),
        sa.UniqueConstraint("id_paiement", "organisation_id", "site_id", "dossier_id", "fournisseur_id", name="uq_p8_payment_scope"),
        sa.CheckConstraint("montant > 0", name="ck_p8_payment_positive_amount"),
        sa.CheckConstraint("length(trim(reference)) > 0 AND length(trim(moyen_paiement)) > 0", name="ck_p8_payment_required_text"),
        sa.CheckConstraint("length(devise) = 3 AND devise = upper(devise)", name="ck_p8_payment_currency_format"),
        sa.CheckConstraint("statut IN ('ENREGISTRE','ANNULE')", name="ck_p8_payment_status"),
        sa.CheckConstraint("(statut = 'ENREGISTRE' AND annule_par IS NULL AND annule_le IS NULL AND motif_annulation IS NULL) OR (statut = 'ANNULE' AND annule_par IS NOT NULL AND annule_le IS NOT NULL AND length(trim(motif_annulation)) > 0)", name="ck_p8_payment_cancellation"),
        sa.CheckConstraint("revision > 0", name="ck_p8_payment_revision"),
    )
    op.create_index("ix_p8_payment_org_site_dossier_date", "p8_paiements_import", ["organisation_id", "site_id", "dossier_id", "date_paiement"])
    op.create_index("ix_p8_payment_supplier_currency", "p8_paiements_import", ["organisation_id", "fournisseur_id", "devise", "date_paiement"])

    op.create_table(
        "p8_affectations_paiement_import",
        sa.Column("id_affectation", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("dossier_id", sa.Uuid(), nullable=False),
        sa.Column("fournisseur_id", sa.Uuid(), nullable=False),
        sa.Column("paiement_id", sa.Uuid(), nullable=False),
        sa.Column("version_proforma_id", sa.Uuid(), nullable=False),
        sa.Column("montant", sa.Numeric(20, 4), nullable=False),
        sa.Column("statut", sa.String(12), server_default="ACTIVE", nullable=False),
        sa.Column("cle_idempotence", sa.String(120), nullable=False),
        sa.Column("cree_par", sa.Uuid(), nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.Column("annule_par", sa.Uuid(), nullable=True),
        sa.Column("annule_le", sa.DateTime(timezone=True), nullable=True),
        sa.Column("motif_annulation", sa.String(2000), nullable=True),
        sa.PrimaryKeyConstraint("id_affectation", name="pk_p8_affectations_paiement_import"),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"], name="fk_p8_payment_allocation_org"),
        sa.ForeignKeyConstraint(["paiement_id", "organisation_id", "site_id", "dossier_id", "fournisseur_id"], ["p8_paiements_import.id_paiement", "p8_paiements_import.organisation_id", "p8_paiements_import.site_id", "p8_paiements_import.dossier_id", "p8_paiements_import.fournisseur_id"], name="fk_p8_payment_allocation_payment_scope"),
        sa.ForeignKeyConstraint(["version_proforma_id"], ["l10_versions_proforma_fournisseur.id_version"], name="fk_p8_payment_allocation_proforma"),
        sa.ForeignKeyConstraint(["cree_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p8_payment_allocation_creator_org"),
        sa.ForeignKeyConstraint(["annule_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p8_payment_allocation_canceller_org"),
        sa.UniqueConstraint("id_affectation", "organisation_id", "site_id", "dossier_id", "fournisseur_id", name="uq_p8_payment_allocation_scope"),
        sa.UniqueConstraint("organisation_id", "cle_idempotence", name="uq_p8_payment_allocation_idempotency"),
        sa.CheckConstraint("montant > 0", name="ck_p8_payment_allocation_positive"),
        sa.CheckConstraint("statut IN ('ACTIVE','ANNULEE')", name="ck_p8_payment_allocation_status"),
        sa.CheckConstraint("(statut = 'ACTIVE' AND annule_par IS NULL AND annule_le IS NULL AND motif_annulation IS NULL) OR (statut = 'ANNULEE' AND annule_par IS NOT NULL AND annule_le IS NOT NULL AND length(trim(motif_annulation)) > 0)", name="ck_p8_payment_allocation_cancel"),
    )
    op.create_index("ix_p8_payment_allocation_doc", "p8_affectations_paiement_import", ["organisation_id", "version_proforma_id", "statut"])
    op.create_index("ix_p8_payment_allocation_payment", "p8_affectations_paiement_import", ["organisation_id", "paiement_id", "statut"])

    op.create_table(
        "p8_conversions_paiement_import",
        sa.Column("id_conversion", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("dossier_id", sa.Uuid(), nullable=False),
        sa.Column("fournisseur_id", sa.Uuid(), nullable=False),
        sa.Column("paiement_id", sa.Uuid(), nullable=False),
        sa.Column("snapshot_conversion_id", sa.Uuid(), nullable=False),
        sa.Column("acteur_id", sa.Uuid(), nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id_conversion", name="pk_p8_conversions_paiement_import"),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"], name="fk_p8_payment_conversion_org"),
        sa.ForeignKeyConstraint(["paiement_id", "organisation_id", "site_id", "dossier_id", "fournisseur_id"], ["p8_paiements_import.id_paiement", "p8_paiements_import.organisation_id", "p8_paiements_import.site_id", "p8_paiements_import.dossier_id", "p8_paiements_import.fournisseur_id"], name="fk_p8_payment_conversion_payment_scope"),
        sa.ForeignKeyConstraint(["snapshot_conversion_id"], ["p1_snapshots_conversion.id"], name="fk_p8_payment_p1_snapshot"),
        sa.ForeignKeyConstraint(["acteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p8_payment_conversion_actor_org"),
        sa.UniqueConstraint("snapshot_conversion_id", name="uq_p8_payment_conversion_once"),
    )
    op.create_index("ix_p8_payment_conversion_scope", "p8_conversions_paiement_import", ["organisation_id", "site_id", "dossier_id", "paiement_id"])

    op.create_table(
        "p8_justificatifs_paiement_import",
        sa.Column("id_justificatif", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("dossier_id", sa.Uuid(), nullable=False),
        sa.Column("fournisseur_id", sa.Uuid(), nullable=False),
        sa.Column("paiement_id", sa.Uuid(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("media_type", sa.String(80), nullable=False),
        sa.Column("taille_octets", sa.BigInteger(), nullable=False),
        sa.Column("cle_stockage_prive", sa.String(500), nullable=False),
        sa.Column("depose_par", sa.Uuid(), nullable=False),
        sa.Column("depose_le", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id_justificatif", name="pk_p8_justificatifs_paiement_import"),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"], name="fk_p8_payment_evidence_org"),
        sa.ForeignKeyConstraint(["paiement_id", "organisation_id", "site_id", "dossier_id", "fournisseur_id"], ["p8_paiements_import.id_paiement", "p8_paiements_import.organisation_id", "p8_paiements_import.site_id", "p8_paiements_import.dossier_id", "p8_paiements_import.fournisseur_id"], name="fk_p8_payment_evidence_payment_scope"),
        sa.ForeignKeyConstraint(["depose_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p8_payment_evidence_actor_org"),
        sa.UniqueConstraint("paiement_id", "sha256", name="uq_p8_payment_evidence_hash"),
        sa.CheckConstraint("length(sha256) = 64", name="ck_p8_payment_evidence_sha"),
        sa.CheckConstraint("taille_octets > 0 AND taille_octets <= 20971520", name="ck_p8_payment_evidence_size"),
        sa.CheckConstraint("media_type IN ('application/pdf','image/jpeg','image/png')", name="ck_p8_payment_evidence_media"),
        sa.CheckConstraint("length(trim(cle_stockage_prive)) > 0", name="ck_p8_payment_evidence_storage_key"),
    )
    op.create_index("ix_p8_payment_evidence_scope", "p8_justificatifs_paiement_import", ["organisation_id", "site_id", "dossier_id", "paiement_id"])

    op.create_table(
        "p8_evenements_paiement_import",
        sa.Column("id_evenement", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("dossier_id", sa.Uuid(), nullable=False),
        sa.Column("fournisseur_id", sa.Uuid(), nullable=False),
        sa.Column("paiement_id", sa.Uuid(), nullable=False),
        sa.Column("operation", sa.String(48), nullable=False),
        sa.Column("acteur_id", sa.Uuid(), nullable=False),
        sa.Column("cle_idempotence", sa.String(120), nullable=False),
        sa.Column("avant", sa.JSON(), nullable=True),
        sa.Column("apres", sa.JSON(), nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id_evenement", name="pk_p8_evenements_paiement_import"),
        sa.ForeignKeyConstraint(["organisation_id"], ["organisations.id_organisation"], name="fk_p8_payment_event_org"),
        sa.ForeignKeyConstraint(["paiement_id", "organisation_id", "site_id", "dossier_id", "fournisseur_id"], ["p8_paiements_import.id_paiement", "p8_paiements_import.organisation_id", "p8_paiements_import.site_id", "p8_paiements_import.dossier_id", "p8_paiements_import.fournisseur_id"], name="fk_p8_payment_event_scope"),
        sa.ForeignKeyConstraint(["acteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p8_payment_event_actor_org"),
        sa.UniqueConstraint("organisation_id", "operation", "cle_idempotence", name="uq_p8_payment_event_idempotency"),
        sa.CheckConstraint("length(trim(operation)) > 0 AND length(trim(cle_idempotence)) > 0", name="ck_p8_payment_event_key"),
    )
    op.create_index("ix_p8_payment_event_scope_date", "p8_evenements_paiement_import", ["organisation_id", "site_id", "dossier_id", "paiement_id", "cree_le"])

    if op.get_bind().dialect.name == "postgresql":
        op.execute("""CREATE FUNCTION p8_payment_insert_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE d p8_dossiers_import%ROWTYPE;
        BEGIN
          SELECT * INTO d FROM p8_dossiers_import WHERE id_dossier=NEW.dossier_id
            AND organisation_id=NEW.organisation_id AND site_id=NEW.site_id FOR UPDATE;
          IF d.id_dossier IS NULL OR d.statut NOT IN ('BROUILLON','OUVERT') THEN
            RAISE EXCEPTION 'P8 payment requires an open dossier';
          END IF;
          IF NOT EXISTS (SELECT 1 FROM p8_dossiers_commandes dl
            JOIN p6_commandes_fournisseur c ON c.id_commande=dl.commande_id AND c.organisation_id=dl.organisation_id
            WHERE dl.organisation_id=NEW.organisation_id AND dl.site_id=NEW.site_id
              AND dl.dossier_id=NEW.dossier_id AND dl.actif AND c.fournisseur_id=NEW.fournisseur_id
              AND c.mode_approvisionnement='IMPORTATION') THEN
            RAISE EXCEPTION 'P8 payment supplier must be represented by an active IMPORTATION P6 order in the dossier';
          END IF;
          RETURN NEW;
        END $$""")
        op.execute("CREATE TRIGGER p8_payment_insert_guard BEFORE INSERT ON p8_paiements_import FOR EACH ROW EXECUTE FUNCTION p8_payment_insert_guard()")
        op.execute("""CREATE FUNCTION p8_payment_immutable() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF TG_OP='DELETE' THEN RAISE EXCEPTION 'P8 payment records are immutable; cancel with a reason'; END IF;
          IF NEW.id_paiement IS DISTINCT FROM OLD.id_paiement OR NEW.organisation_id IS DISTINCT FROM OLD.organisation_id
            OR NEW.site_id IS DISTINCT FROM OLD.site_id OR NEW.dossier_id IS DISTINCT FROM OLD.dossier_id
            OR NEW.fournisseur_id IS DISTINCT FROM OLD.fournisseur_id OR NEW.reference IS DISTINCT FROM OLD.reference
            OR NEW.date_paiement IS DISTINCT FROM OLD.date_paiement OR NEW.montant IS DISTINCT FROM OLD.montant
            OR NEW.devise IS DISTINCT FROM OLD.devise OR NEW.moyen_paiement IS DISTINCT FROM OLD.moyen_paiement
            OR NEW.observations IS DISTINCT FROM OLD.observations OR NEW.cle_idempotence IS DISTINCT FROM OLD.cle_idempotence
            OR NEW.cree_par IS DISTINCT FROM OLD.cree_par OR NEW.cree_le IS DISTINCT FROM OLD.cree_le THEN
            RAISE EXCEPTION 'P8 payment commercial facts are immutable';
          END IF;
          IF NEW.statut IS DISTINCT FROM OLD.statut AND NOT (OLD.statut='ENREGISTRE' AND NEW.statut='ANNULE') THEN
            RAISE EXCEPTION 'P8 payment status transition is invalid';
          END IF;
          IF OLD.statut='ANNULE' OR (NEW.statut=OLD.statut AND
            (NEW.annule_par IS DISTINCT FROM OLD.annule_par OR NEW.annule_le IS DISTINCT FROM OLD.annule_le
             OR NEW.motif_annulation IS DISTINCT FROM OLD.motif_annulation OR NEW.revision IS DISTINCT FROM OLD.revision)) THEN
            RAISE EXCEPTION 'P8 payment cancellation is final and immutable';
          END IF;
          IF NEW.statut='ANNULE' AND NEW.revision<>OLD.revision+1 THEN
            RAISE EXCEPTION 'P8 payment cancellation must increment its revision exactly once';
          END IF;
          IF NEW.statut='ANNULE' AND EXISTS (SELECT 1 FROM p8_affectations_paiement_import a
            WHERE a.paiement_id=OLD.id_paiement AND a.organisation_id=OLD.organisation_id AND a.statut='ACTIVE') THEN
            RAISE EXCEPTION 'P8 payment cannot be cancelled while active allocations remain';
          END IF;
          RETURN NEW;
        END $$""")
        op.execute("CREATE TRIGGER p8_payment_immutable_guard BEFORE UPDATE OR DELETE ON p8_paiements_import FOR EACH ROW EXECUTE FUNCTION p8_payment_immutable()")
        op.execute("""CREATE FUNCTION p8_payment_allocation_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE p p8_paiements_import%ROWTYPE; v l10_versions_proforma_fournisseur%ROWTYPE;
          decision l10_decisions_proforma%ROWTYPE; paid_used numeric; doc_used numeric; doc_cap numeric; free_unused boolean;
        BEGIN
          IF TG_OP='DELETE' THEN RAISE EXCEPTION 'P8 payment allocations are immutable; cancel with a reason'; END IF;
          IF TG_OP='UPDATE' THEN
            IF NEW.id_affectation IS DISTINCT FROM OLD.id_affectation OR NEW.organisation_id IS DISTINCT FROM OLD.organisation_id
              OR NEW.site_id IS DISTINCT FROM OLD.site_id OR NEW.dossier_id IS DISTINCT FROM OLD.dossier_id
              OR NEW.fournisseur_id IS DISTINCT FROM OLD.fournisseur_id OR NEW.paiement_id IS DISTINCT FROM OLD.paiement_id
              OR NEW.version_proforma_id IS DISTINCT FROM OLD.version_proforma_id OR NEW.montant IS DISTINCT FROM OLD.montant
              OR NEW.cle_idempotence IS DISTINCT FROM OLD.cle_idempotence OR NEW.cree_par IS DISTINCT FROM OLD.cree_par
              OR NEW.cree_le IS DISTINCT FROM OLD.cree_le OR OLD.statut<>'ACTIVE' OR NEW.statut<>'ANNULEE' THEN
              RAISE EXCEPTION 'P8 payment allocation facts are immutable';
            END IF;
            RETURN NEW;
          END IF;
          SELECT * INTO p FROM p8_paiements_import WHERE id_paiement=NEW.paiement_id
            AND organisation_id=NEW.organisation_id AND site_id=NEW.site_id
            AND dossier_id=NEW.dossier_id AND fournisseur_id=NEW.fournisseur_id FOR UPDATE;
          IF p.id_paiement IS NULL OR p.statut<>'ENREGISTRE' THEN RAISE EXCEPTION 'P8 allocation payment is unavailable'; END IF;
          IF NEW.statut<>'ACTIVE' THEN RAISE EXCEPTION 'P8 allocation must be created active'; END IF;
          PERFORM 1 FROM p8_dossiers_import WHERE id_dossier=NEW.dossier_id
            AND organisation_id=NEW.organisation_id AND site_id=NEW.site_id
            AND statut IN ('BROUILLON','OUVERT') FOR UPDATE;
          IF NOT FOUND THEN RAISE EXCEPTION 'P8 allocation requires an open dossier'; END IF;
          SELECT * INTO v FROM l10_versions_proforma_fournisseur WHERE id_version=NEW.version_proforma_id FOR UPDATE;
          IF v.id_version IS NULL OR v.organisation_id<>NEW.organisation_id OR v.site_id<>NEW.site_id
            OR v.fournisseur_id<>NEW.fournisseur_id OR v.devise<>p.devise OR v.statut<>'DEPOSEE' THEN
            RAISE EXCEPTION 'P8 allocation proforma scope, status, or currency mismatch';
          END IF;
          SELECT * INTO decision FROM l10_decisions_proforma WHERE version_id=v.id_version
            AND organisation_id=NEW.organisation_id AND resultat IN ('ACCEPTEE','ACCEPTEE_PARTIELLEMENT')
            AND mode_approvisionnement='IMPORTATION';
          IF decision.id_decision IS NULL OR NOT EXISTS (
            SELECT 1 FROM p6_commandes_fournisseur c JOIN p8_dossiers_commandes dl
              ON dl.commande_id=c.id_commande AND dl.organisation_id=c.organisation_id
            WHERE c.organisation_id=NEW.organisation_id AND c.site_id=NEW.site_id
              AND c.fournisseur_id=NEW.fournisseur_id AND c.source_decision_id=decision.id_decision
              AND c.mode_approvisionnement='IMPORTATION' AND dl.site_id=NEW.site_id
              AND dl.dossier_id=NEW.dossier_id AND dl.actif) THEN
            RAISE EXCEPTION 'P8 allocation requires an accepted IMPORTATION decision linked to a P6 order in this dossier';
          END IF;
          SELECT COALESCE(SUM(a.montant),0) INTO paid_used FROM p8_affectations_paiement_import a
            WHERE a.organisation_id=NEW.organisation_id AND a.paiement_id=NEW.paiement_id AND a.statut='ACTIVE';
          IF paid_used + NEW.montant > p.montant THEN RAISE EXCEPTION 'P8 allocations exceed the actual payment amount'; END IF;
          SELECT COALESCE(SUM(l.quantite_payante_acceptee * q.prix_unitaire),0) INTO doc_cap
            FROM l10_lignes_decision_proforma l JOIN l10_lignes_proforma_fournisseur q
              ON q.id_ligne_proforma=l.ligne_proforma_id AND q.version_id=l.version_id
              AND q.organisation_id=l.organisation_id
            WHERE l.decision_id=decision.id_decision AND l.organisation_id=NEW.organisation_id
              AND (l.quantite_payante_acceptee=0 OR q.prix_unitaire IS NOT NULL);
          IF EXISTS (SELECT 1 FROM l10_lignes_decision_proforma l JOIN l10_lignes_proforma_fournisseur q
              ON q.id_ligne_proforma=l.ligne_proforma_id AND q.version_id=l.version_id AND q.organisation_id=l.organisation_id
              WHERE l.decision_id=decision.id_decision AND l.organisation_id=NEW.organisation_id
                AND l.quantite_payante_acceptee>0 AND q.prix_unitaire IS NULL) THEN
            RAISE EXCEPTION 'P8 allocation cannot value an accepted proforma line without a price';
          END IF;
          SELECT COALESCE(SUM(a.montant),0) INTO doc_used FROM p8_affectations_paiement_import a
            WHERE a.organisation_id=NEW.organisation_id AND a.version_proforma_id=NEW.version_proforma_id AND a.statut='ACTIVE';
          IF doc_used + NEW.montant > doc_cap THEN RAISE EXCEPTION 'P8 allocations exceed the accepted proforma amount'; END IF;
          RETURN NEW;
        END $$""")
        op.execute("CREATE TRIGGER p8_payment_allocation_guard BEFORE INSERT OR UPDATE OR DELETE ON p8_affectations_paiement_import FOR EACH ROW EXECUTE FUNCTION p8_payment_allocation_guard()")
        op.execute("""CREATE FUNCTION p8_payment_order_link_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        BEGIN
          IF OLD.actif AND NOT NEW.actif AND EXISTS (
            SELECT 1 FROM p8_paiements_import p
            JOIN p6_commandes_fournisseur c ON c.organisation_id=p.organisation_id AND c.fournisseur_id=p.fournisseur_id
            WHERE p.organisation_id=OLD.organisation_id AND p.site_id=OLD.site_id AND p.dossier_id=OLD.dossier_id
              AND c.id_commande=OLD.commande_id AND c.mode_approvisionnement='IMPORTATION'
              AND NOT EXISTS (SELECT 1 FROM p8_dossiers_commandes other_link
                JOIN p6_commandes_fournisseur other_order ON other_order.id_commande=other_link.commande_id
                  AND other_order.organisation_id=other_link.organisation_id
                WHERE other_link.organisation_id=OLD.organisation_id AND other_link.site_id=OLD.site_id
                  AND other_link.dossier_id=OLD.dossier_id AND other_link.actif
                  AND other_link.id_liaison<>OLD.id_liaison
                  AND other_order.fournisseur_id=p.fournisseur_id AND other_order.mode_approvisionnement='IMPORTATION')) THEN
            RAISE EXCEPTION 'P8 order link is the last supplier provenance for one or more recorded payments';
          END IF;
          RETURN NEW;
        END $$""")
        op.execute("CREATE TRIGGER p8_payment_order_link_guard BEFORE UPDATE OF actif ON p8_dossiers_commandes FOR EACH ROW EXECUTE FUNCTION p8_payment_order_link_guard()")
        op.execute("""CREATE FUNCTION p8_payment_conversion_scope_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE p p8_paiements_import%ROWTYPE; s p1_snapshots_conversion%ROWTYPE; target_currency text;
        BEGIN
          SELECT * INTO p FROM p8_paiements_import WHERE id_paiement=NEW.paiement_id
            AND organisation_id=NEW.organisation_id AND site_id=NEW.site_id
            AND dossier_id=NEW.dossier_id AND fournisseur_id=NEW.fournisseur_id FOR KEY SHARE;
          SELECT * INTO s FROM p1_snapshots_conversion WHERE id=NEW.snapshot_conversion_id FOR KEY SHARE;
          SELECT devise_reference INTO target_currency FROM p1_organisation_monnaie
            WHERE organisation_id=NEW.organisation_id;
          IF p.id_paiement IS NULL OR s.id IS NULL OR s.organisation_id<>NEW.organisation_id
            OR s.montant_original<>p.montant OR s.devise_source<>p.devise
            OR s.devise_cible<>target_currency OR s.date_valeur<>p.date_paiement OR s.finalite<>'VALIDATION' THEN
            RAISE EXCEPTION 'P8 linked P1 snapshot must match payment amount, currencies, date and VALIDATION finality';
          END IF;
          RETURN NEW;
        END $$""")
        op.execute("CREATE TRIGGER p8_payment_conversion_scope_guard BEFORE INSERT ON p8_conversions_paiement_import FOR EACH ROW EXECUTE FUNCTION p8_payment_conversion_scope_guard()")
        for table, function, trigger in (
            ("p8_conversions_paiement_import", "p8_payment_conversion_immutable", "p8_payment_conversion_immutable_guard"),
            ("p8_justificatifs_paiement_import", "p8_payment_evidence_immutable", "p8_payment_evidence_immutable_guard"),
            ("p8_evenements_paiement_import", "p8_payment_event_immutable", "p8_payment_event_immutable_guard"),
        ):
            op.execute(f"CREATE FUNCTION {function}() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'P8 payment audit evidence is immutable'; END $$")
            op.execute(f"CREATE TRIGGER {trigger} BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION {function}()")
    elif op.get_bind().dialect.name == "sqlite":
        op.execute("""CREATE TRIGGER p8_payment_insert_guard BEFORE INSERT ON p8_paiements_import
          WHEN NOT EXISTS (SELECT 1 FROM p8_dossiers_import d WHERE d.id_dossier=NEW.dossier_id
            AND d.organisation_id=NEW.organisation_id AND d.site_id=NEW.site_id AND d.statut IN ('BROUILLON','OUVERT')
            AND EXISTS (SELECT 1 FROM p8_dossiers_commandes dl JOIN p6_commandes_fournisseur c
              ON c.id_commande=dl.commande_id AND c.organisation_id=dl.organisation_id
              WHERE dl.organisation_id=NEW.organisation_id AND dl.site_id=NEW.site_id
                AND dl.dossier_id=NEW.dossier_id AND dl.actif=1 AND c.fournisseur_id=NEW.fournisseur_id
                AND c.mode_approvisionnement='IMPORTATION'))
          BEGIN SELECT RAISE(ABORT, 'P8 payment requires open dossier and linked IMPORTATION supplier'); END""")
        op.execute("""CREATE TRIGGER p8_payment_allocation_guard_insert BEFORE INSERT ON p8_affectations_paiement_import
        WHEN NEW.statut<>'ACTIVE' OR NOT EXISTS (SELECT 1 FROM p8_paiements_import p JOIN l10_versions_proforma_fournisseur v
          ON v.id_version=NEW.version_proforma_id AND v.organisation_id=NEW.organisation_id
          AND v.site_id=NEW.site_id AND v.fournisseur_id=NEW.fournisseur_id AND v.devise=p.devise AND v.statut='DEPOSEE'
          JOIN l10_decisions_proforma d ON d.version_id=v.id_version AND d.organisation_id=v.organisation_id
          AND d.resultat IN ('ACCEPTEE','ACCEPTEE_PARTIELLEMENT') AND d.mode_approvisionnement='IMPORTATION'
          WHERE p.id_paiement=NEW.paiement_id AND p.organisation_id=NEW.organisation_id
            AND p.site_id=NEW.site_id AND p.dossier_id=NEW.dossier_id AND p.fournisseur_id=NEW.fournisseur_id
            AND p.statut='ENREGISTRE' AND (SELECT COALESCE(SUM(a.montant),0) FROM p8_affectations_paiement_import a
              WHERE a.paiement_id=p.id_paiement AND a.organisation_id=p.organisation_id AND a.statut='ACTIVE')+NEW.montant<=p.montant)
        BEGIN SELECT RAISE(ABORT, 'P8 allocation payment or proforma scope mismatch'); END""")
        op.execute("""CREATE TRIGGER p8_payment_allocation_document_guard_insert BEFORE INSERT ON p8_affectations_paiement_import
        WHEN NOT EXISTS (SELECT 1 FROM l10_versions_proforma_fournisseur v
          JOIN l10_decisions_proforma d ON d.version_id=v.id_version AND d.organisation_id=v.organisation_id
            AND d.resultat IN ('ACCEPTEE','ACCEPTEE_PARTIELLEMENT') AND d.mode_approvisionnement='IMPORTATION'
          WHERE v.id_version=NEW.version_proforma_id AND v.organisation_id=NEW.organisation_id
            AND v.site_id=NEW.site_id AND v.fournisseur_id=NEW.fournisseur_id AND v.statut='DEPOSEE'
            AND EXISTS (SELECT 1 FROM p6_commandes_fournisseur c JOIN p8_dossiers_commandes dl
              ON dl.commande_id=c.id_commande AND dl.organisation_id=c.organisation_id
              WHERE c.organisation_id=NEW.organisation_id AND c.site_id=NEW.site_id
                AND c.fournisseur_id=NEW.fournisseur_id AND c.source_decision_id=d.id_decision
                AND c.mode_approvisionnement='IMPORTATION' AND dl.site_id=NEW.site_id
                AND dl.dossier_id=NEW.dossier_id AND dl.actif=1)
            AND NOT EXISTS (SELECT 1 FROM l10_lignes_decision_proforma ld
              JOIN l10_lignes_proforma_fournisseur q ON q.id_ligne_proforma=ld.ligne_proforma_id
                AND q.version_id=ld.version_id AND q.organisation_id=ld.organisation_id
              WHERE ld.decision_id=d.id_decision AND ld.organisation_id=NEW.organisation_id
                AND ld.quantite_payante_acceptee>0 AND q.prix_unitaire IS NULL)
            AND (SELECT COALESCE(SUM(a.montant),0) FROM p8_affectations_paiement_import a
              WHERE a.organisation_id=NEW.organisation_id AND a.version_proforma_id=v.id_version
                AND a.statut='ACTIVE')+NEW.montant <=
              (SELECT COALESCE(SUM(ld.quantite_payante_acceptee*q.prix_unitaire),0)
                FROM l10_lignes_decision_proforma ld JOIN l10_lignes_proforma_fournisseur q
                  ON q.id_ligne_proforma=ld.ligne_proforma_id AND q.version_id=ld.version_id
                  AND q.organisation_id=ld.organisation_id
                WHERE ld.decision_id=d.id_decision AND ld.organisation_id=NEW.organisation_id
                  AND (ld.quantite_payante_acceptee=0 OR q.prix_unitaire IS NOT NULL)))
        BEGIN SELECT RAISE(ABORT, 'P8 allocations exceed accepted proforma or dossier supplier scope'); END""")
        op.execute("""CREATE TRIGGER p8_payment_immutable_update BEFORE UPDATE ON p8_paiements_import
          WHEN NEW.id_paiement<>OLD.id_paiement OR NEW.organisation_id<>OLD.organisation_id OR NEW.site_id<>OLD.site_id
            OR NEW.dossier_id<>OLD.dossier_id OR NEW.fournisseur_id<>OLD.fournisseur_id OR NEW.reference<>OLD.reference
            OR NEW.date_paiement<>OLD.date_paiement OR NEW.montant<>OLD.montant OR NEW.devise<>OLD.devise
            OR NEW.moyen_paiement<>OLD.moyen_paiement OR COALESCE(NEW.observations,'')<>COALESCE(OLD.observations,'')
            OR NEW.cle_idempotence<>OLD.cle_idempotence OR NEW.cree_par<>OLD.cree_par OR NEW.cree_le<>OLD.cree_le
            OR OLD.statut<>'ENREGISTRE' OR NEW.statut<>'ANNULE'
            OR NEW.revision<>OLD.revision+1
            OR EXISTS (SELECT 1 FROM p8_affectations_paiement_import a WHERE a.paiement_id=OLD.id_paiement
              AND a.organisation_id=OLD.organisation_id AND a.statut='ACTIVE')
          BEGIN SELECT RAISE(ABORT, 'P8 payment facts are immutable; cancel once after allocations are cancelled'); END""")
        op.execute("""CREATE TRIGGER p8_payment_allocation_immutable_update BEFORE UPDATE ON p8_affectations_paiement_import
          WHEN NEW.id_affectation<>OLD.id_affectation OR NEW.organisation_id<>OLD.organisation_id
            OR NEW.site_id<>OLD.site_id OR NEW.dossier_id<>OLD.dossier_id OR NEW.fournisseur_id<>OLD.fournisseur_id
            OR NEW.paiement_id<>OLD.paiement_id OR NEW.version_proforma_id<>OLD.version_proforma_id
            OR NEW.montant<>OLD.montant OR NEW.cle_idempotence<>OLD.cle_idempotence OR NEW.cree_par<>OLD.cree_par
            OR NEW.cree_le<>OLD.cree_le OR OLD.statut<>'ACTIVE' OR NEW.statut<>'ANNULEE'
          BEGIN SELECT RAISE(ABORT, 'P8 allocation facts are immutable; cancel once with a reason'); END""")
        op.execute("""CREATE TRIGGER p8_payment_order_link_guard BEFORE UPDATE OF actif ON p8_dossiers_commandes
          WHEN OLD.actif=1 AND NEW.actif=0 AND EXISTS (SELECT 1 FROM p8_paiements_import p
            JOIN p6_commandes_fournisseur c ON c.organisation_id=p.organisation_id AND c.fournisseur_id=p.fournisseur_id
            WHERE p.organisation_id=OLD.organisation_id AND p.site_id=OLD.site_id AND p.dossier_id=OLD.dossier_id
              AND c.id_commande=OLD.commande_id AND c.mode_approvisionnement='IMPORTATION'
              AND NOT EXISTS (SELECT 1 FROM p8_dossiers_commandes other_link
                JOIN p6_commandes_fournisseur other_order ON other_order.id_commande=other_link.commande_id
                  AND other_order.organisation_id=other_link.organisation_id
                WHERE other_link.organisation_id=OLD.organisation_id AND other_link.site_id=OLD.site_id
                  AND other_link.dossier_id=OLD.dossier_id AND other_link.actif=1
                  AND other_link.id_liaison<>OLD.id_liaison
                  AND other_order.fournisseur_id=p.fournisseur_id AND other_order.mode_approvisionnement='IMPORTATION'))
          BEGIN SELECT RAISE(ABORT, 'P8 order link is last supplier provenance for a payment'); END""")
        op.execute("""CREATE TRIGGER p8_payment_conversion_scope_guard BEFORE INSERT ON p8_conversions_paiement_import
          WHEN NOT EXISTS (SELECT 1 FROM p8_paiements_import p JOIN p1_snapshots_conversion s
            ON s.id=NEW.snapshot_conversion_id AND s.organisation_id=NEW.organisation_id
              AND s.montant_original=p.montant AND s.devise_source=p.devise
              AND s.date_valeur=p.date_paiement AND s.finalite='VALIDATION'
            JOIN p1_organisation_monnaie m ON m.organisation_id=NEW.organisation_id
              AND m.devise_reference=s.devise_cible
            WHERE p.id_paiement=NEW.paiement_id AND p.organisation_id=NEW.organisation_id
              AND p.site_id=NEW.site_id AND p.dossier_id=NEW.dossier_id AND p.fournisseur_id=NEW.fournisseur_id)
          BEGIN SELECT RAISE(ABORT, 'P8 linked P1 snapshot does not match payment scope and actual date'); END""")
        for table, prefix in (("p8_paiements_import", "payment"), ("p8_affectations_paiement_import", "allocation"),
                              ("p8_conversions_paiement_import", "conversion"), ("p8_justificatifs_paiement_import", "evidence"),
                              ("p8_evenements_paiement_import", "event")):
            op.execute(f"CREATE TRIGGER p8_{prefix}_no_delete BEFORE DELETE ON {table} BEGIN SELECT RAISE(ABORT, 'P8 payment records are immutable'); END")
        for table, prefix in (("p8_conversions_paiement_import", "conversion"), ("p8_justificatifs_paiement_import", "evidence"),
                              ("p8_evenements_paiement_import", "event")):
            op.execute(f"CREATE TRIGGER p8_{prefix}_no_update BEFORE UPDATE ON {table} BEGIN SELECT RAISE(ABORT, 'P8 payment audit evidence is immutable'); END")
    else:
        raise RuntimeError(f"Dialecte non pris en charge par P8-IMP-03A : {op.get_bind().dialect.name}")
    _register_permissions()


def downgrade():
    bind = op.get_bind()
    for table in ("p8_paiements_import", "p8_affectations_paiement_import",
                  "p8_conversions_paiement_import", "p8_justificatifs_paiement_import",
                  "p8_evenements_paiement_import"):
        if bind.execute(sa.text(f"SELECT 1 FROM {table} LIMIT 1")).first():
            raise RuntimeError("Downgrade P8 refusé : paiements et justificatifs doivent être archivés, aucune suppression automatique n'est permise.")
    if bind.dialect.name == "postgresql":
        for table, function, trigger in (
            ("p8_paiements_import", "p8_payment_insert_guard", "p8_payment_insert_guard"),
            ("p8_paiements_import", "p8_payment_immutable", "p8_payment_immutable_guard"),
            ("p8_affectations_paiement_import", "p8_payment_allocation_guard", "p8_payment_allocation_guard"),
            ("p8_dossiers_commandes", "p8_payment_order_link_guard", "p8_payment_order_link_guard"),
            ("p8_conversions_paiement_import", "p8_payment_conversion_scope_guard", "p8_payment_conversion_scope_guard"),
            ("p8_conversions_paiement_import", "p8_payment_conversion_immutable", "p8_payment_conversion_immutable_guard"),
            ("p8_justificatifs_paiement_import", "p8_payment_evidence_immutable", "p8_payment_evidence_immutable_guard"),
            ("p8_evenements_paiement_import", "p8_payment_event_immutable", "p8_payment_event_immutable_guard"),
        ):
            op.execute(f"DROP TRIGGER IF EXISTS {trigger} ON {table}")
            op.execute(f"DROP FUNCTION IF EXISTS {function}()")
    elif bind.dialect.name == "sqlite":
        for prefix in ("payment", "allocation", "conversion", "evidence", "event"):
            op.execute(f"DROP TRIGGER IF EXISTS p8_{prefix}_no_delete")
            op.execute(f"DROP TRIGGER IF EXISTS p8_{prefix}_no_update")
        op.execute("DROP TRIGGER IF EXISTS p8_payment_allocation_guard_insert")
        op.execute("DROP TRIGGER IF EXISTS p8_payment_allocation_document_guard_insert")
        op.execute("DROP TRIGGER IF EXISTS p8_payment_immutable_update")
        op.execute("DROP TRIGGER IF EXISTS p8_payment_allocation_immutable_update")
        op.execute("DROP TRIGGER IF EXISTS p8_payment_order_link_guard")
        op.execute("DROP TRIGGER IF EXISTS p8_payment_conversion_scope_guard")
        op.execute("DROP TRIGGER IF EXISTS p8_payment_insert_guard")
    for table, indexes in (
        ("p8_evenements_paiement_import", ("ix_p8_payment_event_scope_date",)),
        ("p8_justificatifs_paiement_import", ("ix_p8_payment_evidence_scope",)),
        ("p8_conversions_paiement_import", ("ix_p8_payment_conversion_scope",)),
        ("p8_affectations_paiement_import", ("ix_p8_payment_allocation_doc", "ix_p8_payment_allocation_payment")),
        ("p8_paiements_import", ("ix_p8_payment_org_site_dossier_date", "ix_p8_payment_supplier_currency")),
    ):
        for index in indexes:
            op.drop_index(index, table_name=table)
    for table in ("p8_evenements_paiement_import", "p8_justificatifs_paiement_import",
                  "p8_conversions_paiement_import", "p8_affectations_paiement_import", "p8_paiements_import"):
        op.drop_table(table)
    for code, _ in _PERMISSIONS:
        bind.execute(sa.text("""DELETE FROM permissions p WHERE p.code=:code
          AND NOT EXISTS (SELECT 1 FROM roles_permissions rp WHERE rp.permission_id=p.id_permission)""").bindparams(code=code))

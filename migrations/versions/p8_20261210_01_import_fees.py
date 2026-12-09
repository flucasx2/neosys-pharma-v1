"""Frais d'importation P8 versionnés, sans ventilation ni valorisation P3."""
from uuid import UUID, uuid5

import sqlalchemy as sa
from alembic import op

revision = "p8_20261210_01"
down_revision = "p8_20261209_01"
branch_labels = None
depends_on = None

_NAMESPACE = UUID("5e0d5c59-9934-40a6-b798-92d3f544667d")
_PERMISSIONS = (
    ("frais_import.consulter", "Consulter les frais des dossiers d'importation"),
    ("frais_import.enregistrer", "Enregistrer un frais d'importation estimé ou engagé"),
    ("frais_import.statut.modifier", "Faire évoluer le statut d'un frais d'importation"),
    ("frais_import.corriger", "Corriger un frais d'importation avec justification"),
    ("frais_import.justificatif.gerer", "Déposer et consulter les justificatifs des frais d'importation"),
    ("frais_import.conversion.consulter", "Lier un snapshot P1 historique à un frais justifié"),
)


def _register_permissions():
    bind = op.get_bind()
    for code, label in _PERMISSIONS:
        expected = uuid5(_NAMESPACE, "permission:" + code)
        bind.execute(sa.text("""INSERT INTO permissions (id_permission, code, nom)
          VALUES (:id,:code,:label) ON CONFLICT (code) DO NOTHING""").bindparams(
              id=expected, code=code, label=label))
        actual = bind.execute(sa.text("SELECT id_permission FROM permissions WHERE code=:code").bindparams(
            code=code)).scalar_one()
        if actual != expected:
            raise RuntimeError(f"Permission P8 {code!r} déjà enregistrée avec un UUID inattendu.")


def upgrade():
    op.create_table(
        "p8_frais_import",
        sa.Column("id_frais", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("dossier_id", sa.Uuid(), nullable=False),
        sa.Column("reference", sa.String(80), nullable=False),
        sa.Column("categorie", sa.String(20), nullable=False),
        sa.Column("classification", sa.String(12), nullable=False),
        sa.Column("portee_commune", sa.String(16), nullable=True),
        sa.Column("base_ventilation", sa.String(20), nullable=True),
        sa.Column("fournisseur_id", sa.Uuid(), nullable=True),
        sa.Column("commande_id", sa.Uuid(), nullable=True),
        sa.Column("ligne_commande_id", sa.Uuid(), nullable=True),
        sa.Column("expedition_id", sa.Uuid(), nullable=True),
        sa.Column("cle_idempotence", sa.String(120), nullable=False),
        sa.Column("cree_par", sa.Uuid(), nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id_frais", name="pk_p8_frais_import"),
        sa.UniqueConstraint("organisation_id", "reference", name="uq_p8_frais_org_reference"),
        sa.UniqueConstraint("id_frais", "organisation_id", "site_id", "dossier_id", name="uq_p8_frais_scope"),
        sa.UniqueConstraint("organisation_id", "cle_idempotence", name="uq_p8_frais_idempotency"),
        sa.ForeignKeyConstraint(["dossier_id", "organisation_id", "site_id"], ["p8_dossiers_import.id_dossier", "p8_dossiers_import.organisation_id", "p8_dossiers_import.site_id"], name="fk_p8_frais_dossier_scope"),
        sa.ForeignKeyConstraint(["fournisseur_id", "organisation_id"], ["fournisseurs.id_fournisseur", "fournisseurs.organisation_id"], name="fk_p8_frais_supplier_scope"),
        sa.ForeignKeyConstraint(["commande_id", "organisation_id"], ["p6_commandes_fournisseur.id_commande", "p6_commandes_fournisseur.organisation_id"], name="fk_p8_frais_order_scope"),
        sa.ForeignKeyConstraint(["ligne_commande_id", "organisation_id"], ["p6_lignes_commande_fournisseur.id_ligne", "p6_lignes_commande_fournisseur.organisation_id"], name="fk_p8_frais_order_line_scope"),
        sa.ForeignKeyConstraint(["expedition_id", "organisation_id", "site_id", "dossier_id"], ["p8_expeditions_import.id_expedition", "p8_expeditions_import.organisation_id", "p8_expeditions_import.site_id", "p8_expeditions_import.dossier_id"], name="fk_p8_frais_expedition_scope"),
        sa.ForeignKeyConstraint(["cree_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p8_frais_creator_scope"),
        sa.CheckConstraint("categorie IN ('TRANSPORT','ASSURANCE','DOUANE','TRANSIT','MANUTENTION','AUTRE')", name="ck_p8_frais_category"),
        sa.CheckConstraint("classification IN ('SPECIFIQUE','COMMUN')", name="ck_p8_frais_classification"),
        sa.CheckConstraint("length(trim(reference))>0 AND length(trim(cle_idempotence))>0", name="ck_p8_frais_required_text"),
        sa.CheckConstraint("(classification='SPECIFIQUE' AND commande_id IS NOT NULL AND ligne_commande_id IS NOT NULL AND expedition_id IS NULL AND portee_commune IS NULL AND base_ventilation IS NULL) OR (classification='COMMUN' AND ligne_commande_id IS NULL AND base_ventilation IN ('VALEUR_ACHAT','POIDS','VOLUME','QUANTITE','INCONNUE') AND ((portee_commune='DOSSIER' AND fournisseur_id IS NULL AND commande_id IS NULL AND expedition_id IS NULL) OR (portee_commune='FOURNISSEUR' AND fournisseur_id IS NOT NULL AND commande_id IS NULL AND expedition_id IS NULL) OR (portee_commune='COMMANDE' AND fournisseur_id IS NULL AND commande_id IS NOT NULL AND expedition_id IS NULL) OR (portee_commune='EXPEDITION' AND fournisseur_id IS NULL AND commande_id IS NULL AND expedition_id IS NOT NULL)))", name="ck_p8_frais_scope_kind"),
        sa.CheckConstraint("portee_commune <> 'FOURNISSEUR' OR fournisseur_id IS NOT NULL", name="ck_p8_frais_supplier_scope"),
        sa.CheckConstraint("portee_commune <> 'COMMANDE' OR commande_id IS NOT NULL", name="ck_p8_frais_order_scope"),
        sa.CheckConstraint("portee_commune <> 'EXPEDITION' OR expedition_id IS NOT NULL", name="ck_p8_frais_expedition_scope"),
    )
    op.create_index("ix_p8_frais_scope", "p8_frais_import", ["organisation_id", "site_id", "dossier_id", "categorie"])

    op.create_table(
        "p8_frais_import_versions",
        sa.Column("id_version", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("dossier_id", sa.Uuid(), nullable=False),
        sa.Column("frais_id", sa.Uuid(), nullable=False),
        sa.Column("revision", sa.BigInteger(), nullable=False),
        sa.Column("nature_version", sa.String(12), nullable=False),
        sa.Column("montant", sa.Numeric(20, 4), nullable=False),
        sa.Column("devise", sa.String(3), nullable=False),
        sa.Column("date_frais", sa.Date(), nullable=False),
        sa.Column("beneficiaire_paiement", sa.String(200), nullable=False),
        sa.Column("reference_document", sa.String(200), nullable=True),
        sa.Column("statut", sa.String(12), nullable=False),
        sa.Column("base_ventilation", sa.String(20), nullable=True),
        sa.Column("provenance", sa.JSON(), nullable=False, server_default="{}"),
        sa.Column("motif", sa.String(2000), nullable=True),
        sa.Column("cle_idempotence", sa.String(120), nullable=False),
        sa.Column("cree_par", sa.Uuid(), nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id_version", name="pk_p8_frais_import_versions"),
        sa.UniqueConstraint("id_version", "organisation_id", "site_id", "dossier_id", "frais_id", name="uq_p8_frais_version_scope"),
        sa.UniqueConstraint("frais_id", "revision", name="uq_p8_frais_revision"),
        sa.UniqueConstraint("organisation_id", "cle_idempotence", name="uq_p8_frais_version_idempotency"),
        sa.ForeignKeyConstraint(["frais_id", "organisation_id", "site_id", "dossier_id"], ["p8_frais_import.id_frais", "p8_frais_import.organisation_id", "p8_frais_import.site_id", "p8_frais_import.dossier_id"], name="fk_p8_frais_version_root_scope"),
        sa.ForeignKeyConstraint(["devise"], ["p1_devises.code"], name="fk_p8_frais_version_currency"),
        sa.ForeignKeyConstraint(["cree_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p8_frais_version_actor_scope"),
        sa.CheckConstraint("montant>0", name="ck_p8_frais_version_positive_amount"),
        sa.CheckConstraint("length(devise)=3 AND devise=upper(devise)", name="ck_p8_frais_version_currency"),
        sa.CheckConstraint("statut IN ('ESTIME','ENGAGE','JUSTIFIE','ANNULE')", name="ck_p8_frais_version_status"),
        sa.CheckConstraint("nature_version IN ('CREATION','TRANSITION','CORRECTION')", name="ck_p8_frais_version_kind"),
        sa.CheckConstraint("revision>0", name="ck_p8_frais_version_revision"),
        sa.CheckConstraint("length(trim(beneficiaire_paiement))>0", name="ck_p8_frais_beneficiary"),
        sa.CheckConstraint("motif IS NULL OR length(trim(motif))>0", name="ck_p8_frais_reason"),
        sa.CheckConstraint("base_ventilation IS NULL OR base_ventilation IN ('VALEUR_ACHAT','POIDS','VOLUME','QUANTITE','INCONNUE')", name="ck_p8_frais_version_base"),
    )
    op.create_index("ix_p8_frais_version_latest", "p8_frais_import_versions", ["organisation_id", "site_id", "dossier_id", "frais_id", "revision"])
    op.create_index("ix_p8_frais_version_status", "p8_frais_import_versions", ["organisation_id", "site_id", "dossier_id", "statut", "devise"])

    op.create_table(
        "p8_justificatifs_frais_import",
        sa.Column("id_justificatif", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("dossier_id", sa.Uuid(), nullable=False),
        sa.Column("frais_id", sa.Uuid(), nullable=False),
        sa.Column("id_version", sa.Uuid(), nullable=False),
        sa.Column("sha256", sa.String(64), nullable=False),
        sa.Column("media_type", sa.String(80), nullable=False),
        sa.Column("taille_octets", sa.BigInteger(), nullable=False),
        sa.Column("cle_stockage_prive", sa.String(500), nullable=False),
        sa.Column("depose_par", sa.Uuid(), nullable=False),
        sa.Column("depose_le", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id_justificatif", name="pk_p8_justificatifs_frais_import"),
        sa.UniqueConstraint("frais_id", "sha256", name="uq_p8_frais_evidence_hash"),
        sa.ForeignKeyConstraint(["id_version", "organisation_id", "site_id", "dossier_id", "frais_id"], ["p8_frais_import_versions.id_version", "p8_frais_import_versions.organisation_id", "p8_frais_import_versions.site_id", "p8_frais_import_versions.dossier_id", "p8_frais_import_versions.frais_id"], name="fk_p8_frais_evidence_version_scope"),
        sa.ForeignKeyConstraint(["depose_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p8_frais_evidence_actor_scope"),
        sa.CheckConstraint("length(sha256)=64", name="ck_p8_frais_evidence_sha"),
        sa.CheckConstraint("taille_octets>0 AND taille_octets<=20971520", name="ck_p8_frais_evidence_size"),
        sa.CheckConstraint("media_type IN ('application/pdf','image/jpeg','image/png')", name="ck_p8_frais_evidence_media"),
        sa.CheckConstraint("length(trim(cle_stockage_prive))>0", name="ck_p8_frais_evidence_storage_key"),
    )
    op.create_index("ix_p8_frais_evidence_scope", "p8_justificatifs_frais_import", ["organisation_id", "site_id", "dossier_id", "frais_id"])

    op.create_table(
        "p8_conversions_frais_import",
        sa.Column("id_conversion", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("dossier_id", sa.Uuid(), nullable=False),
        sa.Column("frais_id", sa.Uuid(), nullable=False),
        sa.Column("id_version", sa.Uuid(), nullable=False),
        sa.Column("snapshot_conversion_id", sa.Uuid(), nullable=False),
        sa.Column("acteur_id", sa.Uuid(), nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id_conversion", name="pk_p8_conversions_frais_import"),
        sa.UniqueConstraint("id_version", name="uq_p8_frais_version_conversion_once"),
        sa.ForeignKeyConstraint(["id_version", "organisation_id", "site_id", "dossier_id", "frais_id"], ["p8_frais_import_versions.id_version", "p8_frais_import_versions.organisation_id", "p8_frais_import_versions.site_id", "p8_frais_import_versions.dossier_id", "p8_frais_import_versions.frais_id"], name="fk_p8_frais_conversion_version_scope"),
        sa.ForeignKeyConstraint(["snapshot_conversion_id"], ["p1_snapshots_conversion.id"], name="fk_p8_frais_conversion_p1_snapshot"),
        sa.ForeignKeyConstraint(["acteur_id", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p8_frais_conversion_actor_scope"),
    )
    op.create_index("ix_p8_frais_conversion_scope", "p8_conversions_frais_import", ["organisation_id", "site_id", "dossier_id", "frais_id"])

    # Références stables aux objets réels. Aucune quote-part, montant ventilé ou
    # écriture P3 n'est calculé ou créé dans ce lot.
    op.create_table(
        "p8_frais_import_cibles_ventilation",
        sa.Column("id_cible", sa.Uuid(), nullable=False),
        sa.Column("organisation_id", sa.Uuid(), nullable=False),
        sa.Column("site_id", sa.Uuid(), nullable=False),
        sa.Column("dossier_id", sa.Uuid(), nullable=False),
        sa.Column("frais_id", sa.Uuid(), nullable=False),
        sa.Column("type_cible", sa.String(16), nullable=False),
        sa.Column("ligne_commande_id", sa.Uuid(), nullable=True),
        sa.Column("ligne_reception_id", sa.Uuid(), nullable=True),
        sa.Column("bon_id", sa.Uuid(), nullable=True),
        sa.Column("couche_id", sa.Uuid(), nullable=True),
        sa.Column("cree_par", sa.Uuid(), nullable=False),
        sa.Column("cree_le", sa.DateTime(timezone=True), server_default=sa.func.now(), nullable=False),
        sa.PrimaryKeyConstraint("id_cible", name="pk_p8_frais_import_cibles_ventilation"),
        sa.UniqueConstraint("id_cible", "organisation_id", "site_id", "dossier_id", name="uq_p8_frais_target_scope"),
        sa.ForeignKeyConstraint(["frais_id", "organisation_id", "site_id", "dossier_id"], ["p8_frais_import.id_frais", "p8_frais_import.organisation_id", "p8_frais_import.site_id", "p8_frais_import.dossier_id"], name="fk_p8_frais_target_root_scope"),
        sa.ForeignKeyConstraint(["ligne_commande_id", "organisation_id"], ["p6_lignes_commande_fournisseur.id_ligne", "p6_lignes_commande_fournisseur.organisation_id"], name="fk_p8_frais_target_p6_line"),
        sa.ForeignKeyConstraint(["ligne_reception_id", "organisation_id", "bon_id"], ["p7_lignes_bon_reception.id_ligne_reception", "p7_lignes_bon_reception.organisation_id", "p7_lignes_bon_reception.bon_id"], name="fk_p8_frais_target_p7_line"),
        sa.ForeignKeyConstraint(["couche_id", "organisation_id"], ["p3_couches_acquisition.id_couche", "p3_couches_acquisition.organisation_id"], name="fk_p8_frais_target_p3_layer"),
        sa.ForeignKeyConstraint(["cree_par", "organisation_id"], ["utilisateurs.id_utilisateur", "utilisateurs.organisation_id"], name="fk_p8_frais_target_actor_scope"),
        sa.CheckConstraint("(CASE WHEN ligne_commande_id IS NOT NULL THEN 1 ELSE 0 END + CASE WHEN ligne_reception_id IS NOT NULL THEN 1 ELSE 0 END + CASE WHEN couche_id IS NOT NULL THEN 1 ELSE 0 END)=1", name="ck_p8_frais_target_one_reference"),
        sa.CheckConstraint("(type_cible='P6' AND ligne_commande_id IS NOT NULL AND ligne_reception_id IS NULL AND bon_id IS NULL AND couche_id IS NULL) OR (type_cible='P7' AND ligne_commande_id IS NULL AND ligne_reception_id IS NOT NULL AND bon_id IS NOT NULL AND couche_id IS NULL) OR (type_cible='P3' AND ligne_commande_id IS NULL AND ligne_reception_id IS NULL AND bon_id IS NULL AND couche_id IS NOT NULL)", name="ck_p8_frais_target_type_reference"),
    )
    op.create_index("ix_p8_frais_target_fee", "p8_frais_import_cibles_ventilation", ["organisation_id", "site_id", "dossier_id", "frais_id"])
    op.create_index("uq_p8_frais_target_p6_once", "p8_frais_import_cibles_ventilation", ["organisation_id", "frais_id", "ligne_commande_id"], unique=True, postgresql_where=sa.text("type_cible='P6'"), sqlite_where=sa.text("type_cible='P6'"))
    op.create_index("uq_p8_frais_target_p7_once", "p8_frais_import_cibles_ventilation", ["organisation_id", "frais_id", "ligne_reception_id", "bon_id"], unique=True, postgresql_where=sa.text("type_cible='P7'"), sqlite_where=sa.text("type_cible='P7'"))
    op.create_index("uq_p8_frais_target_p3_once", "p8_frais_import_cibles_ventilation", ["organisation_id", "frais_id", "couche_id"], unique=True, postgresql_where=sa.text("type_cible='P3'"), sqlite_where=sa.text("type_cible='P3'"))

    if op.get_bind().dialect.name == "postgresql":
        op.execute("""CREATE FUNCTION p8_frais_root_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE d p8_dossiers_import%ROWTYPE; c p6_commandes_fournisseur%ROWTYPE;
        BEGIN
          IF TG_OP IN ('UPDATE','DELETE') THEN RAISE EXCEPTION 'P8 fee identity is immutable'; END IF;
          SELECT * INTO d FROM p8_dossiers_import WHERE id_dossier=NEW.dossier_id
            AND organisation_id=NEW.organisation_id AND site_id=NEW.site_id FOR UPDATE;
          IF d.id_dossier IS NULL OR d.statut NOT IN ('BROUILLON','OUVERT') THEN
            RAISE EXCEPTION 'P8 fee requires an open dossier';
          END IF;
          IF NEW.commande_id IS NOT NULL THEN
            SELECT c0.* INTO c FROM p6_commandes_fournisseur c0 JOIN p8_dossiers_commandes dl
              ON dl.commande_id=c0.id_commande AND dl.organisation_id=c0.organisation_id
            WHERE c0.id_commande=NEW.commande_id AND c0.organisation_id=NEW.organisation_id
              AND c0.site_id=NEW.site_id AND c0.mode_approvisionnement='IMPORTATION'
              AND dl.site_id=NEW.site_id AND dl.dossier_id=NEW.dossier_id AND dl.actif FOR UPDATE OF c0;
            IF c.id_commande IS NULL THEN RAISE EXCEPTION 'P8 fee command must be an active IMPORTATION order in this dossier'; END IF;
            IF NEW.fournisseur_id IS NOT NULL AND c.fournisseur_id<>NEW.fournisseur_id THEN
              RAISE EXCEPTION 'P8 fee supplier does not match its P6 command';
            END IF;
          END IF;
          IF NEW.classification='SPECIFIQUE' AND NOT EXISTS (
            SELECT 1 FROM p6_lignes_commande_fournisseur l WHERE l.id_ligne=NEW.ligne_commande_id
              AND l.commande_id=NEW.commande_id AND l.organisation_id=NEW.organisation_id) THEN
            RAISE EXCEPTION 'P8 specific fee line must belong to its P6 command';
          END IF;
          IF NEW.portee_commune='FOURNISSEUR' AND NOT EXISTS (
            SELECT 1 FROM p6_commandes_fournisseur c0 JOIN p8_dossiers_commandes dl
              ON dl.commande_id=c0.id_commande AND dl.organisation_id=c0.organisation_id
            WHERE dl.organisation_id=NEW.organisation_id AND dl.site_id=NEW.site_id
              AND dl.dossier_id=NEW.dossier_id AND dl.actif AND c0.fournisseur_id=NEW.fournisseur_id
              AND c0.mode_approvisionnement='IMPORTATION') THEN
            RAISE EXCEPTION 'P8 fee supplier must belong to the dossier';
          END IF;
          RETURN NEW;
        END $$""")
        op.execute("CREATE TRIGGER p8_frais_root_guard BEFORE INSERT OR UPDATE OR DELETE ON p8_frais_import FOR EACH ROW EXECUTE FUNCTION p8_frais_root_guard()")
        op.execute("""CREATE FUNCTION p8_frais_version_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE root p8_frais_import%ROWTYPE; prev p8_frais_import_versions%ROWTYPE; latest_revision bigint;
        BEGIN
          IF TG_OP IN ('UPDATE','DELETE') THEN RAISE EXCEPTION 'P8 fee versions are immutable'; END IF;
          SELECT * INTO root FROM p8_frais_import WHERE id_frais=NEW.frais_id
            AND organisation_id=NEW.organisation_id AND site_id=NEW.site_id AND dossier_id=NEW.dossier_id FOR UPDATE;
          IF root.id_frais IS NULL THEN RAISE EXCEPTION 'P8 fee version scope mismatch'; END IF;
          IF NEW.base_ventilation IS DISTINCT FROM root.base_ventilation THEN RAISE EXCEPTION 'P8 fee ventilation basis is immutable in this lot'; END IF;
          SELECT * INTO prev FROM p8_frais_import_versions WHERE frais_id=NEW.frais_id
            AND organisation_id=NEW.organisation_id ORDER BY revision DESC LIMIT 1;
          IF prev.id_version IS NULL THEN
            IF NEW.revision<>1 OR NEW.nature_version<>'CREATION' OR NEW.statut<>'ESTIME' THEN
              RAISE EXCEPTION 'P8 fee must start with version 1 in ESTIME';
            END IF;
          ELSE
            IF NEW.revision<>prev.revision+1 OR NEW.statut='ESTIME' AND prev.statut<>'ESTIME' THEN
              RAISE EXCEPTION 'P8 fee version revision or status sequence mismatch';
            END IF;
            IF NEW.nature_version='TRANSITION' AND NOT (
              (prev.statut='ESTIME' AND NEW.statut IN ('ENGAGE','ANNULE')) OR
              (prev.statut='ENGAGE' AND NEW.statut IN ('JUSTIFIE','ANNULE'))) THEN
              RAISE EXCEPTION 'P8 fee status transition is invalid';
            END IF;
            IF NEW.nature_version='CORRECTION' AND (NEW.statut<>prev.statut OR length(trim(COALESCE(NEW.motif,'')))=0) THEN
              RAISE EXCEPTION 'P8 financial correction must preserve status and state a reason';
            END IF;
            IF NEW.nature_version='TRANSITION' AND length(trim(COALESCE(NEW.motif,'')))=0 THEN
              RAISE EXCEPTION 'P8 fee status transition requires a reason';
            END IF;
            IF NEW.statut='JUSTIFIE' AND NEW.nature_version='TRANSITION'
              AND NEW.reference_document IS NULL AND NOT EXISTS (
                SELECT 1 FROM p8_justificatifs_frais_import e WHERE e.frais_id=NEW.frais_id
                  AND e.organisation_id=NEW.organisation_id) THEN
              RAISE EXCEPTION 'P8 fee justification requires a document reference or evidence';
            END IF;
          END IF;
          RETURN NEW;
        END $$""")
        op.execute("CREATE TRIGGER p8_frais_version_guard BEFORE INSERT OR UPDATE OR DELETE ON p8_frais_import_versions FOR EACH ROW EXECUTE FUNCTION p8_frais_version_guard()")
        for table, function, trigger in (
            ("p8_justificatifs_frais_import", "p8_frais_evidence_immutable", "p8_frais_evidence_guard"),
            ("p8_frais_import_cibles_ventilation", "p8_frais_target_immutable", "p8_frais_target_guard"),
        ):
            op.execute(f"CREATE FUNCTION {function}() RETURNS trigger LANGUAGE plpgsql AS $$ BEGIN RAISE EXCEPTION 'P8 fee evidence and target links are immutable'; END $$")
            op.execute(f"CREATE TRIGGER {trigger} BEFORE UPDATE OR DELETE ON {table} FOR EACH ROW EXECUTE FUNCTION {function}()")
        op.execute("""CREATE FUNCTION p8_frais_conversion_guard() RETURNS trigger LANGUAGE plpgsql AS $$
        DECLARE v p8_frais_import_versions%ROWTYPE; s p1_snapshots_conversion%ROWTYPE; target_currency text;
        BEGIN
          IF TG_OP<>'INSERT' THEN RAISE EXCEPTION 'P8 fee conversions are immutable'; END IF;
          SELECT * INTO v FROM p8_frais_import_versions WHERE id_version=NEW.id_version
            AND frais_id=NEW.frais_id AND organisation_id=NEW.organisation_id
            AND site_id=NEW.site_id AND dossier_id=NEW.dossier_id FOR KEY SHARE;
          SELECT * INTO s FROM p1_snapshots_conversion WHERE id=NEW.snapshot_conversion_id FOR KEY SHARE;
          SELECT devise_reference INTO target_currency FROM p1_organisation_monnaie WHERE organisation_id=NEW.organisation_id;
          IF v.id_version IS NULL OR v.statut<>'JUSTIFIE' OR s.id IS NULL
            OR s.organisation_id<>NEW.organisation_id OR s.montant_original<>v.montant
            OR s.devise_source<>v.devise OR s.devise_cible<>target_currency
            OR s.date_valeur<>v.date_frais OR s.finalite<>'VALIDATION' THEN
            RAISE EXCEPTION 'P8 fee must link an exact historical P1 VALIDATION snapshot';
          END IF;
          RETURN NEW;
        END $$""")
        op.execute("CREATE TRIGGER p8_frais_conversion_guard BEFORE INSERT OR UPDATE OR DELETE ON p8_conversions_frais_import FOR EACH ROW EXECUTE FUNCTION p8_frais_conversion_guard()")
    elif op.get_bind().dialect.name == "sqlite":
        op.execute("""CREATE TRIGGER p8_frais_root_insert_guard BEFORE INSERT ON p8_frais_import
        WHEN NOT EXISTS (SELECT 1 FROM p8_dossiers_import d WHERE d.id_dossier=NEW.dossier_id
          AND d.organisation_id=NEW.organisation_id AND d.site_id=NEW.site_id AND d.statut IN ('BROUILLON','OUVERT'))
        BEGIN SELECT RAISE(ABORT, 'P8 fee requires an open dossier'); END""")
        op.execute("""CREATE TRIGGER p8_frais_root_immutable BEFORE UPDATE ON p8_frais_import
        BEGIN SELECT RAISE(ABORT, 'P8 fee identity is immutable'); END""")
        op.execute("""CREATE TRIGGER p8_frais_root_no_delete BEFORE DELETE ON p8_frais_import
        BEGIN SELECT RAISE(ABORT, 'P8 fee identity is immutable'); END""")
        op.execute("""CREATE TRIGGER p8_frais_version_insert_guard BEFORE INSERT ON p8_frais_import_versions
        WHEN NOT EXISTS (SELECT 1 FROM p8_frais_import r WHERE r.id_frais=NEW.frais_id
          AND r.organisation_id=NEW.organisation_id AND r.site_id=NEW.site_id AND r.dossier_id=NEW.dossier_id
          AND r.base_ventilation IS NEW.base_ventilation
          AND ((NEW.revision=1 AND NEW.nature_version='CREATION' AND NEW.statut='ESTIME') OR
            (NEW.nature_version='TRANSITION' AND NEW.motif IS NOT NULL AND length(trim(NEW.motif))>0 AND EXISTS
              (SELECT 1 FROM p8_frais_import_versions p WHERE p.frais_id=NEW.frais_id AND p.organisation_id=NEW.organisation_id
                AND p.revision=NEW.revision-1 AND ((p.statut='ESTIME' AND NEW.statut IN ('ENGAGE','ANNULE')) OR
                  (p.statut='ENGAGE' AND NEW.statut IN ('JUSTIFIE','ANNULE'))))) OR
            (NEW.nature_version='CORRECTION' AND NEW.motif IS NOT NULL AND length(trim(NEW.motif))>0 AND EXISTS
              (SELECT 1 FROM p8_frais_import_versions p WHERE p.frais_id=NEW.frais_id AND p.organisation_id=NEW.organisation_id
                AND p.revision=NEW.revision-1 AND p.statut=NEW.statut))))
        BEGIN SELECT RAISE(ABORT, 'P8 fee version sequence, scope, or status mismatch'); END""")
        op.execute("""CREATE TRIGGER p8_frais_version_immutable_update BEFORE UPDATE ON p8_frais_import_versions
        BEGIN SELECT RAISE(ABORT, 'P8 fee versions are immutable'); END""")
        op.execute("""CREATE TRIGGER p8_frais_version_no_delete BEFORE DELETE ON p8_frais_import_versions
        BEGIN SELECT RAISE(ABORT, 'P8 fee versions are immutable'); END""")
        for table, prefix in (("p8_justificatifs_frais_import", "evidence"),
                              ("p8_conversions_frais_import", "conversion"),
                              ("p8_frais_import_cibles_ventilation", "target")):
            op.execute(f"CREATE TRIGGER p8_frais_{prefix}_immutable_update BEFORE UPDATE ON {table} BEGIN SELECT RAISE(ABORT, 'P8 fee audit rows are immutable'); END")
            op.execute(f"CREATE TRIGGER p8_frais_{prefix}_no_delete BEFORE DELETE ON {table} BEGIN SELECT RAISE(ABORT, 'P8 fee audit rows are immutable'); END")
        op.execute("""CREATE TRIGGER p8_frais_conversion_scope_insert BEFORE INSERT ON p8_conversions_frais_import
        WHEN NOT EXISTS (SELECT 1 FROM p8_frais_import_versions v JOIN p1_snapshots_conversion s
          ON s.id=NEW.snapshot_conversion_id AND s.organisation_id=NEW.organisation_id
            AND s.montant_original=v.montant AND s.devise_source=v.devise
            AND s.date_valeur=v.date_frais AND s.finalite='VALIDATION'
          JOIN p1_organisation_monnaie m ON m.organisation_id=NEW.organisation_id AND m.devise_reference=s.devise_cible
          WHERE v.id_version=NEW.id_version AND v.frais_id=NEW.frais_id AND v.organisation_id=NEW.organisation_id
            AND v.site_id=NEW.site_id AND v.dossier_id=NEW.dossier_id AND v.statut='JUSTIFIE')
        BEGIN SELECT RAISE(ABORT, 'P8 fee P1 snapshot does not match justified version'); END""")
    else:
        raise RuntimeError(f"Dialecte non pris en charge pour P8 frais : {op.get_bind().dialect.name}")
    _register_permissions()


def downgrade():
    bind = op.get_bind()
    tables = ("p8_frais_import_cibles_ventilation", "p8_conversions_frais_import",
              "p8_justificatifs_frais_import", "p8_frais_import_versions", "p8_frais_import")
    for table in tables:
        if bind.execute(sa.text(f"SELECT 1 FROM {table} LIMIT 1")).first():
            raise RuntimeError("Downgrade P8 refusé : frais et justificatifs doivent être archivés; aucune suppression automatique n'est permise.")
    if bind.dialect.name == "postgresql":
        for table, trigger, function in (
            ("p8_frais_import", "p8_frais_root_guard", "p8_frais_root_guard"),
            ("p8_frais_import_versions", "p8_frais_version_guard", "p8_frais_version_guard"),
            ("p8_justificatifs_frais_import", "p8_frais_evidence_guard", "p8_frais_evidence_immutable"),
            ("p8_conversions_frais_import", "p8_frais_conversion_guard", "p8_frais_conversion_guard"),
            ("p8_frais_import_cibles_ventilation", "p8_frais_target_guard", "p8_frais_target_immutable"),
        ):
            op.execute(f"DROP TRIGGER IF EXISTS {trigger} ON {table}")
            op.execute(f"DROP FUNCTION IF EXISTS {function}()")
        op.execute("DROP FUNCTION IF EXISTS p8_frais_conversion_guard()")
    elif bind.dialect.name == "sqlite":
        for trigger in (
            "p8_frais_root_insert_guard", "p8_frais_root_immutable", "p8_frais_root_no_delete",
            "p8_frais_version_insert_guard", "p8_frais_version_immutable_update", "p8_frais_version_no_delete",
            "p8_frais_conversion_scope_insert",
        ):
            op.execute(f"DROP TRIGGER IF EXISTS {trigger}")
        for prefix in ("evidence", "conversion", "target"):
            op.execute(f"DROP TRIGGER IF EXISTS p8_frais_{prefix}_immutable_update")
            op.execute(f"DROP TRIGGER IF EXISTS p8_frais_{prefix}_no_delete")
    for table, indexes in (
        ("p8_frais_import_cibles_ventilation", ("uq_p8_frais_target_p6_once", "uq_p8_frais_target_p7_once", "uq_p8_frais_target_p3_once", "ix_p8_frais_target_fee")),
        ("p8_conversions_frais_import", ("ix_p8_frais_conversion_scope",)),
        ("p8_justificatifs_frais_import", ("ix_p8_frais_evidence_scope",)),
        ("p8_frais_import_versions", ("ix_p8_frais_version_latest", "ix_p8_frais_version_status")),
        ("p8_frais_import", ("ix_p8_frais_scope",)),
    ):
        for index in indexes:
            op.drop_index(index, table_name=table)
    for table in tables:
        op.drop_table(table)
    for code, _ in _PERMISSIONS:
        bind.execute(sa.text("""DELETE FROM permissions p WHERE p.code=:code
          AND NOT EXISTS (SELECT 1 FROM roles_permissions rp WHERE rp.permission_id=p.id_permission)""").bindparams(code=code))

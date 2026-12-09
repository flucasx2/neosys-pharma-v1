"""Qualification historisée des frais P8; aucune écriture de coût ni de stock."""
from decimal import Decimal
from uuid import UUID, uuid4

from sqlalchemy import select

from neosys_pharma.application.import_frais_service import ImportFeeError
from neosys_pharma.domain.import_frais_qualification import (
    ErreurQualificationFrais, normaliser_reference_composante,
    valider_qualification,
)
from neosys_pharma.infrastructure.import_dossier_models import DossierImportModel
from neosys_pharma.infrastructure.import_frais_models import (
    FraisImportModel, JustificatifFraisImportModel,
    QualificationFraisImportModel, VersionFraisImportModel,
)


class ImportFeeQualificationService:
    def __init__(self, session):
        self.s = session

    def _dossier(self, org, site, dossier_id, *, lock=False, require_open=False):
        query = select(DossierImportModel).where(
            DossierImportModel.id_dossier == dossier_id,
            DossierImportModel.organisation_id == org,
            DossierImportModel.site_id == site,
        )
        if lock:
            query = query.with_for_update()
        dossier = self.s.scalar(query)
        if dossier is None:
            raise LookupError("Dossier d'importation introuvable dans ce site.")
        if require_open and dossier.statut not in {"BROUILLON", "OUVERT"}:
            raise ImportFeeError("DOSSIER_FERME", "Les qualifications ne peuvent être modifiées que dans un dossier ouvert.")
        return dossier

    def _root_version(self, org, site, dossier_id, fee_id, *, lock=False):
        query = select(FraisImportModel).where(
            FraisImportModel.id_frais == fee_id,
            FraisImportModel.organisation_id == org,
            FraisImportModel.site_id == site,
            FraisImportModel.dossier_id == dossier_id,
        )
        if lock:
            query = query.with_for_update()
        root = self.s.scalar(query)
        if root is None:
            raise LookupError("Frais introuvable dans ce dossier.")
        version_query = select(VersionFraisImportModel).where(
            VersionFraisImportModel.frais_id == fee_id,
            VersionFraisImportModel.organisation_id == org,
            VersionFraisImportModel.site_id == site,
            VersionFraisImportModel.dossier_id == dossier_id,
        ).order_by(VersionFraisImportModel.revision.desc()).limit(1)
        if lock:
            version_query = version_query.with_for_update()
        version = self.s.scalar(version_query)
        if version is None:
            raise RuntimeError("Version de frais absente.")
        return root, version

    @staticmethod
    def _payload(row):
        return {
            "id_qualification": row.id_qualification,
            "id_version_frais": row.id_version,
            "portee": row.portee,
            "reference_composante": row.reference_composante,
            "montant_composante": row.montant_composante,
            "devise": row.devise,
            "decision": row.decision,
            "traitement_fiscal": row.traitement_fiscal,
            "motif": row.motif,
            "provenance_document": row.provenance_document or {},
            "nature_decision": row.nature_decision,
            "revision": row.revision,
            "acteur_id": row.acteur_id,
            "cree_le": row.cree_le,
        }

    @staticmethod
    def _latest(rows):
        latest = {}
        for row in rows:
            current = latest.get(row.cle_portee)
            if current is None or row.revision > current.revision:
                latest[row.cle_portee] = row
        return latest

    def qualifier(self, *, organisation_id, site_id, dossier_id, frais_id,
                  acteur_id, revision_attendue, portee, reference_composante,
                  montant_composante, decision, traitement_fiscal, motif,
                  provenance_document, cle_idempotence):
        if not cle_idempotence or len(cle_idempotence) > 120:
            raise ImportFeeError("CLE_IDEMPOTENCE_REQUISE", "Une clé Idempotency-Key valide est obligatoire.")
        dossier = self._dossier(organisation_id, site_id, dossier_id, lock=True, require_open=True)
        root, version = self._root_version(organisation_id, site_id, dossier_id, frais_id, lock=True)
        ref = normaliser_reference_composante(reference_composante) if portee == "COMPOSANTE_FISCALE" else None
        key = "FRAIS" if portee == "FRAIS" else "TAX:" + (ref or "")
        reason = " ".join((motif or "").split())
        prior_request = self.s.scalar(select(QualificationFraisImportModel).where(
            QualificationFraisImportModel.organisation_id == organisation_id,
            QualificationFraisImportModel.cle_idempotence == cle_idempotence,
        ))
        if prior_request:
            same = (
                prior_request.site_id == site_id and prior_request.dossier_id == dossier_id
                and prior_request.frais_id == frais_id and prior_request.id_version == version.id_version
                and prior_request.cle_portee == key and prior_request.decision == decision
                and prior_request.traitement_fiscal == traitement_fiscal
                and prior_request.motif == reason
                and prior_request.montant_composante == (Decimal(str(montant_composante)) if montant_composante is not None else None)
                and (prior_request.provenance_document or {}) == (provenance_document or {})
            )
            if not same:
                raise ImportFeeError("IDEMPOTENCY_CONFLICT", "Cette clé a déjà servi à une autre qualification.")
            return self.detail(organisation_id=organisation_id, site_id=site_id,
                               dossier_id=dossier_id, frais_id=frais_id)

        rows = list(self.s.scalars(select(QualificationFraisImportModel).where(
            QualificationFraisImportModel.organisation_id == organisation_id,
            QualificationFraisImportModel.site_id == site_id,
            QualificationFraisImportModel.dossier_id == dossier_id,
            QualificationFraisImportModel.frais_id == frais_id,
            QualificationFraisImportModel.id_version == version.id_version,
        ).order_by(QualificationFraisImportModel.revision)))
        latest = self._latest(rows)
        current = latest.get(key)
        current_revision = current.revision if current else 0
        if revision_attendue != current_revision:
            raise ImportFeeError("REVISION_CONFLICT", "La qualification a changé; rechargez son historique avant de poursuivre.")
        if portee == "FRAIS" and any(k != "FRAIS" for k in latest):
            raise ImportFeeError("QUALIFICATION_SCOPE_CONFLICT", "Un frais déjà détaillé en composantes ne peut être qualifié une seconde fois comme un montant global.")
        if portee == "COMPOSANTE_FISCALE" and "FRAIS" in latest:
            raise ImportFeeError("QUALIFICATION_SCOPE_CONFLICT", "Un frais globalement qualifié ne peut aussi recevoir des composantes.")
        other_component_total = sum((Decimal(str(row.montant_composante)) for k, row in latest.items()
                                     if k != key and row.portee == "COMPOSANTE_FISCALE"), Decimal(0))
        evidence = self.s.scalar(select(JustificatifFraisImportModel.id_justificatif).where(
            JustificatifFraisImportModel.frais_id == frais_id,
            JustificatifFraisImportModel.id_version == version.id_version,
            JustificatifFraisImportModel.organisation_id == organisation_id,
            JustificatifFraisImportModel.site_id == site_id,
            JustificatifFraisImportModel.dossier_id == dossier_id,
        ).limit(1)) is not None
        try:
            normalized = valider_qualification(
                portee=portee, reference_composante=ref,
                montant_composante=montant_composante, devise=version.devise,
                decision=decision, traitement_fiscal=traitement_fiscal, motif=reason,
                provenance_document=provenance_document,
                montant_frais_source=version.montant,
                montant_composantes_courantes=other_component_total,
                statut_frais=version.statut, justificatif_present=evidence,
                reference_document_presente=bool(version.reference_document),
            )
        except ErreurQualificationFrais as exc:
            raise ImportFeeError("QUALIFICATION_INVALIDE", str(exc)) from exc
        if portee == "COMPOSANTE_FISCALE":
            used = other_component_total + normalized["montant_composante"]
            if used > Decimal(str(version.montant)):
                raise ImportFeeError("COMPOSANTES_DEPASSEMENT", "Le cumul des composantes dépasserait le frais source.")
        row = QualificationFraisImportModel(
            id_qualification=uuid4(), organisation_id=organisation_id,
            site_id=site_id, dossier_id=dossier_id, frais_id=frais_id,
            id_version=version.id_version, portee=normalized["portee"],
            cle_portee=key, reference_composante=normalized["reference_composante"],
            montant_composante=normalized["montant_composante"], devise=normalized["devise"],
            decision=normalized["decision"], traitement_fiscal=normalized["traitement_fiscal"],
            motif=normalized["motif"], provenance_document=normalized["provenance_document"],
            nature_decision="CORRECTION" if current else "DECISION",
            revision=current_revision + 1, cle_idempotence=cle_idempotence,
            acteur_id=acteur_id,
        )
        self.s.add(row)
        self.s.flush()
        return self.detail(organisation_id=organisation_id, site_id=site_id,
                           dossier_id=dossier_id, frais_id=frais_id)

    def detail(self, *, organisation_id, site_id, dossier_id, frais_id):
        root, version = self._root_version(organisation_id, site_id, dossier_id, frais_id)
        history = list(self.s.scalars(select(QualificationFraisImportModel).where(
            QualificationFraisImportModel.organisation_id == organisation_id,
            QualificationFraisImportModel.site_id == site_id,
            QualificationFraisImportModel.dossier_id == dossier_id,
            QualificationFraisImportModel.frais_id == frais_id,
        ).order_by(QualificationFraisImportModel.id_version,
                   QualificationFraisImportModel.cle_portee,
                   QualificationFraisImportModel.revision)))
        current_history = [row for row in history if row.id_version == version.id_version]
        latest = self._latest(current_history)
        amount = Decimal(str(version.montant))
        current_rows = [{"portee": row.portee, "montant_composante": row.montant_composante,
                         "decision": row.decision, "traitement_fiscal": row.traitement_fiscal}
                        for row in latest.values()]
        from neosys_pharma.domain.import_frais_qualification import repartition_qualifications
        allocation = repartition_qualifications(amount, current_rows)
        return {
            "frais_id": root.id_frais, "id_version_frais": version.id_version,
            "revision_frais": version.revision, "montant_source": amount,
            "devise": version.devise, "statut_frais": version.statut,
            "reference_document": version.reference_document,
            "decision_courante": [self._payload(row) for row in latest.values()],
            "historique": [self._payload(row) for row in history],
            "montant_incorporable": allocation["incorporable"],
            "montant_non_incorporable": allocation["non_incorporable"],
            "montant_a_determiner": allocation["a_determiner"],
            "bloquants": allocation["bloquants"],
        }

    def lister_dossier(self, *, organisation_id, site_id, dossier_id):
        dossier = self._dossier(organisation_id, site_id, dossier_id)
        roots = list(self.s.scalars(select(FraisImportModel).where(
            FraisImportModel.organisation_id == organisation_id,
            FraisImportModel.site_id == site_id,
            FraisImportModel.dossier_id == dossier_id,
        ).order_by(FraisImportModel.reference)))
        return {"dossier_id": dossier_id,
                "items": [self.detail(organisation_id=organisation_id, site_id=site_id,
                                       dossier_id=dossier_id, frais_id=root.id_frais)
                          for root in roots]}

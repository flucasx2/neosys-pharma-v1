"""Server-side P2 qualification, audit and commercial admissibility rules."""
from __future__ import annotations

import hashlib
import json
import re
from datetime import timezone
from unicodedata import normalize
from uuid import UUID, uuid4

from sqlalchemy import or_, select

from neosys_pharma.infrastructure.catalogue_models import (
    CategorieProduitModel, ClasseTherapeutiqueModel, CompositionProduitModel,
    ConditionnementModel, FormePharmaceutiqueModel, LaboratoireModel,
    ModeDelivranceModel, NatureMedicamentModel, ProduitModel,
    PrincipeActifModel, ReferenceProduitModel,
)
from neosys_pharma.infrastructure.catalogue_qualification_models import QualificationCatalogueAuditModel
from neosys_pharma.infrastructure.organisation_models import OrganisationModel
from neosys_pharma.infrastructure.securite_models import UtilisateurModel
from neosys_pharma.infrastructure.tarification_models import RegimeTVAModel
from neosys_pharma.domain.catalogue import OperationAdmissibilite


ETATS = {"A_QUALIFIER", "PRET_A_VALIDER", "QUALIFIE", "A_REQUALIFIER"}
POLITIQUES_ADMISSIBILITE = {
    OperationAdmissibilite.EXPLOITATION_COMMERCIALE_NORMALE: {
        "produit": "Le produit n'est pas qualifié pour l'exploitation commerciale normale.",
        "conditionnement": "Le conditionnement n'est pas qualifié pour l'exploitation commerciale normale.",
    },
    OperationAdmissibilite.COMMANDE_FOURNISSEUR_NORMALE: {
        "produit": "Le produit n'est pas qualifié pour une commande fournisseur normale.",
        "conditionnement": "Le conditionnement n'est pas qualifié pour une commande fournisseur normale.",
    },
    OperationAdmissibilite.RECEPTION_FOURNISSEUR: {
        "produit": "Le produit n'est pas qualifié pour une réception fournisseur.",
        "conditionnement": "Le conditionnement n'est pas qualifié pour une réception fournisseur.",
    },
}
_PLACEHOLDERS = {
    "A CLASSIFIER", "PRODUITS A CLASSIFIER", "CONDITIONNEMENT A PRECISER",
    "A PRECISER", "A DEFINIR", "A COMPLETER", "UNITE A PRECISER",
}


def _fold(value: str | None) -> str:
    if not value:
        return ""
    return " ".join(normalize("NFKD", value).encode("ascii", "ignore").decode("ascii").upper().replace("_", " ").split())


def _fingerprint(value) -> str:
    payload = json.dumps(value, ensure_ascii=False, sort_keys=True, default=str, separators=(",", ":"))
    return hashlib.sha256(payload.encode("utf-8")).hexdigest()


class CatalogueQualificationService:
    def __init__(self, session):
        self.session = session

    def _product(self, product_id: UUID, organisation_id: UUID, *, lock=False):
        query = select(ProduitModel).where(
            ProduitModel.id_produit == product_id,
            ProduitModel.organisation_id == organisation_id,
        )
        if lock:
            query = query.with_for_update().execution_options(populate_existing=True)
        row = self.session.scalar(query)
        if row is None:
            raise LookupError("Produit du catalogue introuvable.")
        return row

    def _pack(self, pack_id: UUID, organisation_id: UUID, *, lock=False):
        query = select(ConditionnementModel).where(
            ConditionnementModel.id_conditionnement == pack_id,
            ConditionnementModel.organisation_id == organisation_id,
        )
        if lock:
            query = query.with_for_update().execution_options(populate_existing=True)
        row = self.session.scalar(query)
        if row is None:
            raise LookupError("Conditionnement du catalogue introuvable.")
        return row

    def _nature_kind(self, nature):
        key = _fold(nature.code + " " + nature.nom)
        if "DISPOSITIF" in key or key.split() == ["DM"]:
            return "DISPOSITIF_MEDICAL"
        if "COSMET" in key:
            return "COSMETIQUE"
        if "MEDICAMENT" in key:
            return "MEDICAMENT"
        if "AUTRE" in key or "DIVERS" in key:
            return "AUTRE_ARTICLE"
        return None

    def _product_facts(self, product, organisation_id):
        category = self.session.scalar(select(CategorieProduitModel).where(
            CategorieProduitModel.id_categorie == product.categorie_id,
            CategorieProduitModel.organisation_id == organisation_id,
        ))
        # Include inherited inventory rules in the validated fingerprint. A
        # parent-category edit can change a product's effective rules without
        # changing the product's direct category row.
        ancestors = []
        cursor = category
        seen = set()
        while cursor is not None and cursor.id_categorie not in seen:
            seen.add(cursor.id_categorie)
            ancestors.append(cursor)
            cursor = self.session.scalar(select(CategorieProduitModel).where(
                CategorieProduitModel.id_categorie == cursor.parent_id,
                CategorieProduitModel.organisation_id == organisation_id,
            )) if cursor.parent_id else None
        effective_rules = {}
        for key in ("gestion_lot", "gestion_peremption", "fefo", "promotion_autorisee"):
            value = getattr(product, key)
            source = "PRODUIT" if value is not None else None
            for ancestor in ancestors:
                if value is None and getattr(ancestor, key) is not None:
                    value = getattr(ancestor, key)
                    source = str(ancestor.id_categorie)
                    break
            effective_rules[key] = {"valeur": value, "source": source}
        nature = self.session.scalar(select(NatureMedicamentModel).where(
            NatureMedicamentModel.id_nature == product.nature_id,
            NatureMedicamentModel.organisation_id == organisation_id,
        )) if product.nature_id else None
        form = self.session.scalar(select(FormePharmaceutiqueModel).where(
            FormePharmaceutiqueModel.id_forme == product.forme_id,
            FormePharmaceutiqueModel.organisation_id == organisation_id,
        )) if product.forme_id else None
        lab = self.session.scalar(select(LaboratoireModel).where(
            LaboratoireModel.id_laboratoire == product.laboratoire_id,
            LaboratoireModel.organisation_id == organisation_id,
        )) if product.laboratoire_id else None
        mode = self.session.scalar(select(ModeDelivranceModel).where(
            ModeDelivranceModel.id_mode == product.mode_delivrance_id,
            ModeDelivranceModel.organisation_id == organisation_id,
        )) if product.mode_delivrance_id else None
        regimes = list(self.session.scalars(select(RegimeTVAModel).where(
            RegimeTVAModel.organisation_id == organisation_id,
            RegimeTVAModel.code == product.regime_tva_code,
        ))) if product.regime_tva_code else []
        compositions = list(self.session.scalars(select(CompositionProduitModel).where(
            CompositionProduitModel.organisation_id == organisation_id,
            CompositionProduitModel.produit_id == product.id_produit,
            CompositionProduitModel.actif.is_(True),
        ).order_by(CompositionProduitModel.id_composition)))
        principles = {}
        for composition in compositions:
            principle = self.session.scalar(select(PrincipeActifModel).where(
                PrincipeActifModel.id_principe == composition.principe_id,
                PrincipeActifModel.organisation_id == organisation_id,
            ))
            principles[str(composition.id_composition)] = principle
        facts = {
            "id": str(product.id_produit), "nom": product.nom, "categorie_id": str(product.categorie_id),
            "categorie": None if category is None else [category.code, category.nom, category.actif, category.parent_id,
                category.gestion_lot, category.gestion_peremption, category.fefo, category.promotion_autorisee],
            "nature_id": str(product.nature_id) if product.nature_id else None,
            "nature": None if nature is None else [nature.code, nature.nom, nature.actif],
            "forme": None if form is None else [form.code, form.nom, form.actif],
            "laboratoire": None if lab is None else [lab.code, lab.nom, lab.actif],
            "mode": None if mode is None else [mode.code, mode.nom, mode.actif],
            "regime_tva_code": product.regime_tva_code,
            # The explicit regime identity participates in qualification; its
            # ordinary dated rate evolution is intentionally tariff-only.
            "regimes": sorted({r.code for r in regimes}),
            "caracteristiques_techniques": product.caracteristiques_techniques,
            "gestion_lot": product.gestion_lot, "gestion_peremption": product.gestion_peremption,
            "fefo": product.fefo, "promotion_autorisee": product.promotion_autorisee,
            "regles_effectives": effective_rules,
            "compositions": sorted([[c.principe_id, principles[str(c.id_composition)].code if principles[str(c.id_composition)] else None,
                principles[str(c.id_composition)].nom if principles[str(c.id_composition)] else None,
                principles[str(c.id_composition)].actif if principles[str(c.id_composition)] else None, c.dosage]
                for c in compositions], key=str),
        }
        return facts, category, nature, form, lab, mode, regimes, compositions, principles

    def _conditional(self, code, present, decisions, criteria, label):
        if present:
            criteria.append({"code": code, "libelle": label, "statut": "OK", "motif": "Information renseignée."})
            return
        decision = decisions.get(code)
        if not decision:
            criteria.append({"code": code, "libelle": label, "statut": "A_CONFIRMER", "motif": "Applicabilité inconnue; confirmation humaine requise."})
        elif decision.get("applicable") is True:
            criteria.append({"code": code, "libelle": label, "statut": "MANQUANT", "motif": "Critère applicable mais information absente."})
        elif decision.get("applicable") is False and str(decision.get("motif", "")).strip():
            criteria.append({"code": code, "libelle": label, "statut": "OK", "motif": "Non-applicabilité déclarée : " + str(decision["motif"]).strip()})
        else:
            criteria.append({"code": code, "libelle": label, "statut": "A_CONFIRMER", "motif": "Une justification est requise pour déclarer ce critère non applicable."})

    def _product_criteria(self, product, org, decisions=None):
        decisions = decisions or {}
        facts, category, nature, form, lab, mode, regimes, compositions, principles = self._product_facts(product, org)
        criteria = []
        def required(code, label, ok, message):
            criteria.append({"code": code, "libelle": label, "statut": "OK" if ok else "MANQUANT", "motif": "Conforme." if ok else message})
        required("designation", "Désignation", bool(str(product.nom or "").strip()), "Désignation absente.")
        reserved = category is None or not category.actif or any(
            marker in {_fold(category.code), _fold(category.nom)} or marker in _fold(category.nom)
            for marker in _PLACEHOLDERS
        )
        required("categorie_principale", "Catégorie principale définitive", not reserved,
                 "Catégorie principale absente, inactive ou réservée au classement.")
        required("regime_fiscal", "Traitement fiscal explicite", bool(product.regime_tva_code and regimes),
                 "Régime fiscal explicite et référencé requis; aucun taux/exonération n'est inféré.")
        nature_active = bool(nature and nature.actif)
        required("nature", "Nature déterminée", nature_active, "Nature active à déterminer.")
        kind = self._nature_kind(nature) if nature_active else None
        if nature_active and kind is None:
            criteria.append({"code": "nature_type", "libelle": "Critères de la nature", "statut": "MANQUANT", "motif": "Code de nature non reconnu par la matrice P2; nature à classifier explicitement."})
        if kind == "MEDICAMENT":
            required("laboratoire", "Laboratoire / fabricant", bool(lab and lab.actif), "Laboratoire/fabricant actif requis pour un médicament.")
            required("forme", "Forme pharmaceutique", bool(form and form.actif), "Forme pharmaceutique active requise.")
            required("composition", "Composition en principes actifs", bool(compositions) and all(principles[str(c.id_composition)] and principles[str(c.id_composition)].actif for c in compositions), "Au moins un principe actif explicite et actif est requis.")
            required("mode_delivrance", "Conditions de délivrance", bool(mode and mode.actif), "Mode/conditions de délivrance actif requis.")
            incomplete_dosage = bool(compositions) and any(not str(c.dosage or "").strip() for c in compositions)
            self._conditional("dosage", not incomplete_dosage, decisions, criteria, "Dosage (conditionnel)")
        elif kind == "DISPOSITIF_MEDICAL":
            required("laboratoire", "Fabricant", bool(lab and lab.actif), "Fabricant actif requis pour un dispositif médical.")
            self._conditional("mode_delivrance", bool(mode and mode.actif), decisions, criteria, "Conditions de délivrance (conditionnelles)")
            self._conditional("caracteristiques_techniques", bool(str(product.caracteristiques_techniques or "").strip()), decisions, criteria, "Caractéristiques techniques (conditionnelles)")
        elif kind == "AUTRE_ARTICLE":
            self._conditional("caracteristiques_techniques", bool(str(product.caracteristiques_techniques or "").strip()), decisions, criteria, "Caractéristiques techniques (conditionnelles)")
        elif kind == "COSMETIQUE":
            pass
        return criteria, facts, kind

    def _pack_facts(self, pack, org):
        references = list(self.session.scalars(select(ReferenceProduitModel).where(
            ReferenceProduitModel.organisation_id == org,
            ReferenceProduitModel.conditionnement_id == pack.id_conditionnement,
            ReferenceProduitModel.actif.is_(True),
        ).order_by(ReferenceProduitModel.type_reference, ReferenceProduitModel.valeur)))
        facts = {"id": str(pack.id_conditionnement), "produit_id": str(pack.produit_id),
                 "code": pack.code, "libelle": pack.libelle,
                 "references": [[r.type_reference, r.valeur] for r in references]}
        criteria = []
        code = _fold(pack.code)
        valid_code = bool(code) and not any(marker == code or marker in code for marker in _PLACEHOLDERS)
        criteria.append({"code": "code_interne", "libelle": "Code interne", "statut": "OK" if valid_code else "MANQUANT", "motif": "Conforme." if valid_code else "Code interne provisoire ou absent."})
        label = _fold(pack.libelle)
        valid_label = bool(label) and not any(marker == label or marker in label for marker in _PLACEHOLDERS)
        criteria.append({"code": "libelle_commercial", "libelle": "Libellé commercial / unité", "statut": "OK" if valid_label else "MANQUANT", "motif": "Conforme." if valid_label else "Libellé provisoire, ambigu ou absent."})
        valid_types = {"CIP7": re.compile(r"^\d{7}$"), "CIP13": re.compile(r"^\d{13}$"), "EAN": re.compile(r"^(?:\d{8}|\d{12}|\d{13})$"), "GTIN": re.compile(r"^(?:\d{8}|\d{12}|\d{13}|\d{14})$")}
        valid_reference = any(r.type_reference in valid_types and valid_types[r.type_reference].fullmatch(r.valeur) for r in references)
        criteria.append({"code": "reference_commerciale", "libelle": "Référence commerciale valide", "statut": "OK" if valid_reference else "MANQUANT", "motif": "Référence valide." if valid_reference else "Au moins une référence commerciale active et valide est requise; EAN n'est pas imposé."})
        return facts, criteria

    @staticmethod
    def _state(stored, approved_fingerprint, current_fingerprint, criteria):
        blockers = any(row["statut"] != "OK" for row in criteria)
        if stored == "QUALIFIE":
            return "QUALIFIE" if approved_fingerprint == current_fingerprint else "A_REQUALIFIER"
        if stored == "A_REQUALIFIER" and approved_fingerprint:
            return "A_REQUALIFIER"
        if not blockers:
            return "PRET_A_VALIDER"
        return "A_REQUALIFIER" if stored == "A_REQUALIFIER" else "A_QUALIFIER"

    def product_status(self, product_id, org, decisions=None):
        product = self._product(product_id, org)
        decisions = decisions if decisions is not None else (product.decisions_qualification or {})
        criteria, facts, kind = self._product_criteria(product, org, decisions)
        fingerprint = _fingerprint({"faits": facts, "applicabilite": decisions})
        return {"ressource": "PRODUIT", "identifiant": product_id, "etat": self._state(product.etat_qualification, product.empreinte_qualification, fingerprint, criteria),
                "version": product.version_qualification, "empreinte": fingerprint, "criteres": criteria, "nature_type": kind}

    def pack_status(self, pack_id, org, decisions=None):
        pack = self._pack(pack_id, org)
        facts, criteria = self._pack_facts(pack, org)
        fingerprint = _fingerprint(facts)
        return {"ressource": "CONDITIONNEMENT", "identifiant": pack_id, "etat": self._state(pack.etat_qualification, pack.empreinte_qualification, fingerprint, criteria),
                "version": pack.version_qualification, "empreinte": fingerprint, "criteres": criteria}

    def detail(self, product_id, org):
        product = self._product(product_id, org)
        product_status = self.product_status(product_id, org)
        packs = []
        for pack in self.session.scalars(select(ConditionnementModel).where(
            ConditionnementModel.organisation_id == org, ConditionnementModel.produit_id == product_id,
        ).order_by(ConditionnementModel.code, ConditionnementModel.id_conditionnement)):
            pack_status = self.pack_status(pack.id_conditionnement, org)
            eligibility = self.admissibility(product_id, pack.id_conditionnement, org)
            packs.append({**pack_status, "code": pack.code, "libelle": pack.libelle, "actif": pack.actif, "admissibilite": eligibility})
        return {"produit": product_status, "conditionnements": packs,
                "historique": self.historique(product_id, org)}

    def historique(self, product_id, org):
        """Return the complete, tenant-scoped history for a product and its packs."""
        product = self._product(product_id, org)
        packs = list(self.session.scalars(select(ConditionnementModel).where(
            ConditionnementModel.organisation_id == org,
            ConditionnementModel.produit_id == product_id,
        )))
        pack_by_id = {pack.id_conditionnement: pack for pack in packs}
        conditions = [QualificationCatalogueAuditModel.produit_id == product_id]
        if pack_by_id:
            conditions.append(QualificationCatalogueAuditModel.conditionnement_id.in_(pack_by_id))
        events = list(self.session.scalars(select(QualificationCatalogueAuditModel).where(
            QualificationCatalogueAuditModel.organisation_id == org,
            or_(*conditions),
        ).order_by(
            QualificationCatalogueAuditModel.horodate_serveur.desc(),
            QualificationCatalogueAuditModel.id_evenement,
        )))
        actor_ids = {event.acteur_id for event in events}
        actors = {}
        if actor_ids:
            actors = {
                actor.id_utilisateur: actor
                for actor in self.session.scalars(select(UtilisateurModel).where(
                    UtilisateurModel.organisation_id == org,
                    UtilisateurModel.id_utilisateur.in_(actor_ids),
                ))
            }
        references = {}
        if pack_by_id:
            for reference in self.session.scalars(select(ReferenceProduitModel).where(
                ReferenceProduitModel.organisation_id == org,
                ReferenceProduitModel.conditionnement_id.in_(pack_by_id),
            ).order_by(ReferenceProduitModel.type_reference, ReferenceProduitModel.valeur)):
                references.setdefault(reference.conditionnement_id, []).append(
                    f"{reference.type_reference} {reference.valeur}"
                )
        result = []
        for event in events:
            actor = actors.get(event.acteur_id)
            if event.ressource == "PRODUIT":
                resource_name = f"Produit — {product.nom}"
            else:
                pack = pack_by_id.get(event.conditionnement_id)
                resource_name = (
                    f"Conditionnement {pack.code} — {pack.libelle}"
                    if pack else "Conditionnement"
                )
                refs = references.get(event.conditionnement_id, [])
                if refs:
                    resource_name += " — " + ", ".join(refs)
            result.append({
                **self._event_dict(event),
                "ressource_nom": resource_name,
                "acteur_nom": actor.nom if actor else "Acteur indisponible",
                "acteur_identifiant": actor.identifiant if actor else None,
            })
        return result

    def admissibility(self, product_id, pack_id, org,
                      operation=OperationAdmissibilite.EXPLOITATION_COMMERCIALE_NORMALE, *, lock=False):
        try:
            operation = OperationAdmissibilite(operation)
        except (TypeError, ValueError) as exc:
            raise ValueError("Opération d'admissibilité inconnue.") from exc
        policy = POLITIQUES_ADMISSIBILITE[operation]
        if lock:
            # CatalogueService and both explicit qualification transitions take
            # this organization lock before touching qualification facts/states.
            # Consumers can serialize their final decision against those writes.
            self.session.scalar(select(OrganisationModel).where(
                OrganisationModel.id_organisation == org,
            ).with_for_update())
        product = self._product(product_id, org, lock=lock)
        pack = self._pack(pack_id, org, lock=lock)
        reasons = []
        product_status = self.product_status(product_id, org)
        pack_status = self.pack_status(pack_id, org)
        if pack.produit_id != product.id_produit:
            raise LookupError("Conditionnement du produit introuvable.")
        if not product.actif:
            reasons.append({"code": "PRODUIT_INACTIF", "message": "Le produit est inactif."})
        if product_status["etat"] != "QUALIFIE":
            reasons.append({"code": "PRODUIT_NON_QUALIFIE", "message": policy["produit"]})
        if not pack.actif:
            reasons.append({"code": "CONDITIONNEMENT_INACTIF", "message": "Le conditionnement est inactif."})
        if pack_status["etat"] != "QUALIFIE":
            reasons.append({"code": "CONDITIONNEMENT_NON_QUALIFIE", "message": policy["conditionnement"]})
        return {"operation": operation.value, "admissible": not reasons, "motifs": reasons,
                "produit_etat": product_status["etat"], "conditionnement_etat": pack_status["etat"]}

    def _audit(self, *, resource, org, product_id, pack_id, row, actor, previous, new, fingerprint, reasons, criteria):
        event = QualificationCatalogueAuditModel(
            id_evenement=uuid4(), organisation_id=org, ressource=resource,
            produit_id=product_id, conditionnement_id=pack_id,
            version_ressource=row.version_qualification, empreinte=fingerprint,
            acteur_id=actor, etat_precedent=previous, nouvel_etat=new,
            motifs=reasons, criteres=criteria,
        )
        self.session.add(event)
        self.session.flush()
        return event

    def valider_produit(self, product_id, org, actor, fingerprint, decisions=None):
        self.session.scalar(select(OrganisationModel).where(OrganisationModel.id_organisation == org).with_for_update())
        product = self._product(product_id, org, lock=True)
        saved_decisions = dict(product.decisions_qualification or {})
        criteria_now, facts, _kind = self._product_criteria(product, org, saved_decisions)
        current = _fingerprint({"faits": facts, "applicabilite": saved_decisions})
        if current != fingerprint:
            raise ValueError("Version périmée : le produit a changé depuis son examen. Rechargez les critères.")
        final_decisions = {**saved_decisions, **(decisions or {})}
        criteria, facts, _kind = self._product_criteria(product, org, final_decisions)
        blockers = [x for x in criteria if x["statut"] != "OK"]
        if blockers:
            raise IncompleteQualification({"ressource": "PRODUIT", "criteres": criteria})
        approved = _fingerprint({"faits": facts, "applicabilite": final_decisions})
        if (product.etat_qualification == "QUALIFIE"
                and product.empreinte_qualification == approved
                and saved_decisions == final_decisions):
            # Concurrent retries serialize on the organization/product locks.
            # Return the existing approval instead of manufacturing a second
            # version and duplicate audit event for the same logical action.
            return self.product_status(product_id, org)
        previous = self._state(product.etat_qualification, product.empreinte_qualification, current, criteria_now)
        product.decisions_qualification = final_decisions
        product.etat_qualification = "QUALIFIE"
        product.version_qualification += 1
        product.empreinte_qualification = approved
        self._audit(resource="PRODUIT", org=org, product_id=product_id, pack_id=None, row=product, actor=actor,
                    previous=previous, new="QUALIFIE", fingerprint=approved, reasons=[], criteria={"criteres": criteria, "applicabilite": final_decisions})
        return self.product_status(product_id, org)

    def valider_conditionnement(self, pack_id, org, actor, fingerprint):
        self.session.scalar(select(OrganisationModel).where(OrganisationModel.id_organisation == org).with_for_update())
        pack = self._pack(pack_id, org, lock=True)
        facts, criteria = self._pack_facts(pack, org)
        current = _fingerprint(facts)
        if current != fingerprint:
            raise ValueError("Version périmée : le conditionnement a changé depuis son examen. Rechargez les critères.")
        blockers = [x for x in criteria if x["statut"] != "OK"]
        if blockers:
            raise IncompleteQualification({"ressource": "CONDITIONNEMENT", "criteres": criteria})
        if (pack.etat_qualification == "QUALIFIE"
                and pack.empreinte_qualification == current):
            return self.pack_status(pack_id, org)
        previous = self._state(pack.etat_qualification, pack.empreinte_qualification, current, criteria)
        pack.etat_qualification = "QUALIFIE"
        pack.version_qualification += 1
        pack.empreinte_qualification = current
        self._audit(resource="CONDITIONNEMENT", org=org, product_id=None, pack_id=pack_id, row=pack, actor=actor,
                    previous=previous, new="QUALIFIE", fingerprint=current, reasons=[], criteria={"criteres": criteria})
        return self.pack_status(pack_id, org)

    def invalider_produit(self, product_id, org, actor, reasons):
        product = self._product(product_id, org, lock=True)
        if product.etat_qualification != "QUALIFIE":
            return False
        decisions = product.decisions_qualification or {}
        criteria, facts, _kind = self._product_criteria(product, org, decisions)
        fingerprint = _fingerprint({"faits": facts, "applicabilite": decisions})
        if fingerprint == product.empreinte_qualification:
            return False
        previous = "QUALIFIE"
        product.etat_qualification = "A_REQUALIFIER"
        product.version_qualification += 1
        self._audit(resource="PRODUIT", org=org, product_id=product_id, pack_id=None, row=product, actor=actor,
                    previous=previous, new="A_REQUALIFIER", fingerprint=fingerprint,
                    reasons=reasons, criteria={"criteres": criteria})
        return True

    def invalider_conditionnement(self, pack_id, org, actor, reasons):
        pack = self._pack(pack_id, org, lock=True)
        if pack.etat_qualification != "QUALIFIE":
            return False
        facts, criteria = self._pack_facts(pack, org)
        fingerprint = _fingerprint(facts)
        if fingerprint == pack.empreinte_qualification:
            return False
        pack.etat_qualification = "A_REQUALIFIER"
        pack.version_qualification += 1
        self._audit(resource="CONDITIONNEMENT", org=org, product_id=None, pack_id=pack_id, row=pack, actor=actor,
                    previous="QUALIFIE", new="A_REQUALIFIER", fingerprint=fingerprint,
                    reasons=reasons, criteria={"criteres": criteria})
        return True

    @staticmethod
    def _event_dict(event):
        timestamp = event.horodate_serveur
        if timestamp.tzinfo is None:
            # SQLite drops timezone metadata for DateTime(timezone=True); audit
            # timestamps are persisted in UTC and must remain explicit in API.
            timestamp = timestamp.replace(tzinfo=timezone.utc)
        else:
            timestamp = timestamp.astimezone(timezone.utc)
        return {"id_evenement": event.id_evenement, "ressource": event.ressource,
                "identifiant": event.produit_id or event.conditionnement_id,
                "version_ressource": event.version_ressource, "empreinte": event.empreinte,
                "acteur_id": event.acteur_id, "horodate_serveur": timestamp,
                "etat_precedent": event.etat_precedent, "nouvel_etat": event.nouvel_etat,
                "motifs": event.motifs, "criteres": event.criteres}


class IncompleteQualification(ValueError):
    def __init__(self, detail):
        self.detail = detail
        super().__init__("La qualification est incomplète; consultez les critères manquants.")

"""P9 package composition use cases with immutable snapshots and activation audit."""
from datetime import datetime, timezone
from hashlib import sha256
import json
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from neosys_pharma.infrastructure.catalogue_models import ProduitModel, ConditionnementModel
from neosys_pharma.infrastructure.organisation_models import OrganisationModel
from neosys_pharma.infrastructure.package_models import (
    PackageCompositionModel as Composition,
    PackageCompositionVersionModel as Version,
    PackageCompositionLineModel as Line,
    PackageCompositionActivationEventModel as ActivationEvent,
)
from neosys_pharma.infrastructure.securite_models import UtilisateurModel


class PackageCompositionService:
    def __init__(self, session):
        self.s = session

    @staticmethod
    def _utc_iso(value):
        if value.tzinfo is None:
            value = value.replace(tzinfo=timezone.utc)
        return value.astimezone(timezone.utc).isoformat()

    def _product(self, org, ident):
        product = self.s.scalar(select(ProduitModel).where(
            ProduitModel.id_produit == ident,
            ProduitModel.organisation_id == org,
            ProduitModel.actif.is_(True),
        ))
        if not product:
            raise LookupError("Produit actif introuvable dans cette organisation.")
        return product

    def _snapshot(self, debut, fin, lignes):
        data = {
            "debut": debut.isoformat(),
            "fin": fin.isoformat() if fin else None,
            "lignes": sorted([
                {"produit_id": str(line["produit_id"]),
                 "conditionnement_id": str(line["conditionnement_id"]),
                 "quantite": line["quantite"]}
                for line in lignes
            ], key=lambda line: (line["produit_id"], line["conditionnement_id"])),
        }
        digest = sha256(json.dumps(data, sort_keys=True, separators=(",", ":")).encode()).hexdigest()
        return data, digest

    def _check_lines(self, org, package_product, lignes):
        if not lignes:
            return
        keys = set()
        graph = {}
        compositions = self.s.scalars(select(Composition).where(Composition.organisation_id == org)).all()
        for composition in compositions:
            active_number = composition.version_active or composition.version_courante
            edges = self.s.scalars(
                select(Line)
                .join(Version, Version.id_version == Line.version_id)
                .where(
                    Version.composition_id == composition.id_composition,
                    Version.numero_version == active_number,
                    Line.organisation_id == org,
                )
            ).all()
            graph[composition.produit_id] = {edge.produit_id for edge in edges}
        graph[package_product] = set()
        for item in lignes:
            product_id = item["produit_id"]
            self._product(org, product_id)
            if product_id == package_product:
                raise ValueError("Un paquetage ne peut pas se contenir lui-même.")
            key = (product_id, item["conditionnement_id"])
            if key in keys:
                raise ValueError("Un même produit et conditionnement ne peuvent apparaître deux fois.")
            keys.add(key)
            quantity = item["quantite"]
            if isinstance(quantity, bool) or not isinstance(quantity, int) or quantity <= 0:
                raise ValueError("La quantité doit être un entier strictement positif.")
            conditionnement = self.s.scalar(select(ConditionnementModel).where(
                ConditionnementModel.id_conditionnement == item["conditionnement_id"],
                ConditionnementModel.produit_id == product_id,
                ConditionnementModel.organisation_id == org,
                ConditionnementModel.actif.is_(True),
            ))
            if not conditionnement:
                raise LookupError("Conditionnement actif introuvable pour ce produit dans cette organisation.")
            graph[package_product].add(product_id)

        def visit(node, seen, stack):
            if node in stack:
                return True
            if node in seen:
                return False
            seen.add(node)
            stack.add(node)
            for child in graph.get(node, ()):
                if visit(child, seen, stack):
                    return True
            stack.remove(node)
            return False

        if visit(package_product, set(), set()):
            raise ValueError("Cette composition crée une dépendance circulaire entre paquetages.")

    def _write_version(self, composition, org, user, debut, fin, lignes, number):
        self._check_lines(org, composition.produit_id, lignes)
        snapshot, digest = self._snapshot(debut, fin, lignes)
        version_id = uuid4()
        self.s.add(Version(
            id_version=version_id, composition_id=composition.id_composition,
            organisation_id=org, numero_version=number, debut=debut, fin=fin,
            auteur_id=user, cree_le=datetime.now(timezone.utc), empreinte=digest,
            instantane=snapshot,
        ))
        self.s.flush()
        for item in lignes:
            self.s.add(Line(
                id_ligne=uuid4(), version_id=version_id, organisation_id=org,
                produit_id=item["produit_id"], conditionnement_id=item["conditionnement_id"],
                quantite=item["quantite"],
            ))
        composition.version_courante = number
        return version_id

    def creer(self, org, user, produit_id, debut, fin, lignes):
        try:
            self.s.scalar(select(OrganisationModel).where(
                OrganisationModel.id_organisation == org
            ).with_for_update())
            product = self._product(org, produit_id)
            if product.est_paquetage:
                raise ValueError("Ce produit possède déjà une composition de paquetage.")
            if fin and fin < debut:
                raise ValueError("La fin de période doit être postérieure ou égale au début.")
            if not self.s.scalar(select(ConditionnementModel.id_conditionnement).where(
                ConditionnementModel.produit_id == produit_id,
                ConditionnementModel.organisation_id == org,
                ConditionnementModel.actif.is_(True),
            ).limit(1)):
                raise ValueError("Le produit paquetage doit posséder un conditionnement P2 actif.")
            composition = Composition(
                id_composition=uuid4(), organisation_id=org, produit_id=produit_id,
                version_courante=1, version_active=None, cree_par=user,
                cree_le=datetime.now(timezone.utc),
            )
            self.s.add(composition)
            self.s.flush()
            product.est_paquetage = True
            self._write_version(composition, org, user, debut, fin, lignes, 1)
            self.s.commit()
            return self.detail(org, composition.id_composition)
        except Exception:
            self.s.rollback()
            raise

    def nouvelle_version(self, org, user, ident, debut, fin, lignes):
        try:
            self.s.scalar(select(OrganisationModel).where(
                OrganisationModel.id_organisation == org
            ).with_for_update())
            composition = self.s.scalar(select(Composition).where(
                Composition.id_composition == ident,
                Composition.organisation_id == org,
            ).with_for_update())
            if not composition:
                raise LookupError("Composition de paquetage introuvable.")
            if fin and fin < debut:
                raise ValueError("La fin de période doit être postérieure ou égale au début.")
            self._write_version(
                composition, org, user, debut, fin, lignes,
                composition.version_courante + 1,
            )
            self.s.commit()
            return self.detail(org, ident)
        except Exception:
            self.s.rollback()
            raise

    def activer(self, org, ident, user):
        """Switch current version and append its activation event in one transaction."""
        try:
            self.s.scalar(select(OrganisationModel).where(
                OrganisationModel.id_organisation == org
            ).with_for_update())
            composition = self.s.scalar(select(Composition).where(
                Composition.id_composition == ident,
                Composition.organisation_id == org,
            ).with_for_update())
            if not composition:
                raise LookupError("Composition de paquetage introuvable.")
            if composition.version_active == composition.version_courante:
                # The row lock established that a concurrent or repeated request
                # already activated this exact current version. End the transaction
                # before returning its canonical persisted state.
                self.s.commit()
                return self.detail(org, ident)
            version = self.s.scalar(select(Version).where(
                Version.composition_id == ident,
                Version.organisation_id == org,
                Version.numero_version == composition.version_courante,
            ))
            if not version or not self.s.scalar(select(Line.id_ligne).where(
                Line.version_id == version.id_version
            ).limit(1)):
                raise ValueError("Une composition ne peut pas être vide lors de son activation.")
            previous = None
            if composition.version_active is not None:
                previous = self.s.scalar(select(Version).where(
                    Version.composition_id == ident,
                    Version.organisation_id == org,
                    Version.numero_version == composition.version_active,
                ))
                if previous is None:
                    raise ValueError("La version active précédente est incohérente.")
            now = datetime.now(timezone.utc)
            event_row = ActivationEvent(
                id_evenement=uuid4(), organisation_id=org,
                composition_id=composition.id_composition,
                version_id=version.id_version,
                version_remplacee_id=previous.id_version if previous else None,
                auteur_id=user, type_evenement="ACTIVATION",
                activee_le=now, enregistre_le=now,
            )
            composition.version_active = composition.version_courante
            self.s.add(event_row)
            self.s.commit()
            return self.detail(org, ident)
        except Exception:
            self.s.rollback()
            raise

    def _version_view(self, version, active_number, baseline, activated, replaced, authors, numbers):
        activation_event = activated.get(version.id_version)
        replacement_event = replaced.get(version.id_version)
        tracking_since = baseline.enregistre_le if baseline else None
        was_current_at_cutover = bool(baseline and baseline.version_id == version.id_version)
        existed_at_cutover = bool(tracking_since and version.cree_le <= tracking_since)

        if version.numero_version == active_number:
            status = "ACTIVE"
        elif activation_event or replacement_event or was_current_at_cutover:
            status = "REMPLACEE"
        elif existed_at_cutover:
            status = "HISTORIQUE_INCONNU"
        else:
            status = "PREPARATION"

        activation = None
        if activation_event:
            activation = {
                "activee_le": self._utc_iso(activation_event.activee_le),
                "auteur": authors.get(activation_event.auteur_id, "Utilisateur inconnu"),
                "version_remplacee": numbers.get(activation_event.version_remplacee_id),
            }
        replacement = None
        if replacement_event:
            replacement = {
                "remplacee_le": self._utc_iso(replacement_event.activee_le),
                "auteur": authors.get(replacement_event.auteur_id, "Utilisateur inconnu"),
                "remplacee_par": numbers.get(replacement_event.version_id),
            }
        activation_unknown = bool(
            status in {"ACTIVE", "REMPLACEE", "HISTORIQUE_INCONNU"}
            and existed_at_cutover and not activation_event
        )

        lines = self.s.scalars(select(Line).where(
            Line.version_id == version.id_version,
            Line.organisation_id == version.organisation_id,
        )).all()
        rendered_lines = []
        for line in lines:
            product = self._product(version.organisation_id, line.produit_id)
            conditionnement = self.s.scalar(select(ConditionnementModel).where(
                ConditionnementModel.id_conditionnement == line.conditionnement_id,
                ConditionnementModel.produit_id == line.produit_id,
                ConditionnementModel.organisation_id == line.organisation_id,
            ))
            rendered_lines.append({
                "produit": product.nom,
                "conditionnement": conditionnement.libelle,
                "quantite": line.quantite,
            })
        return {
            "numero": version.numero_version,
            "statut": status,
            "debut": version.debut.isoformat(),
            "fin": version.fin.isoformat() if version.fin else None,
            "cree_le": version.cree_le.isoformat(),
            "empreinte": version.empreinte,
            "lignes": rendered_lines,
            "activation": activation,
            "remplacement": replacement,
            "activation_historique_inconnue": activation_unknown,
            "suivi_depuis": self._utc_iso(tracking_since) if tracking_since else None,
        }

    def detail(self, org, ident):
        composition = self.s.scalar(select(Composition).where(
            Composition.id_composition == ident,
            Composition.organisation_id == org,
        ))
        if not composition:
            raise LookupError("Composition de paquetage introuvable.")
        versions = self.s.scalars(select(Version).where(
            Version.composition_id == ident,
            Version.organisation_id == org,
        ).order_by(Version.numero_version.desc())).all()
        events = self.s.scalars(select(ActivationEvent).where(
            ActivationEvent.composition_id == ident,
            ActivationEvent.organisation_id == org,
        ).order_by(ActivationEvent.enregistre_le)).all()
        baseline = next((row for row in events if row.type_evenement == "BASELINE"), None)
        activated = {row.version_id: row for row in events if row.type_evenement == "ACTIVATION"}
        replaced = {row.version_remplacee_id: row for row in events
                    if row.type_evenement == "ACTIVATION" and row.version_remplacee_id is not None}
        author_ids = {row.auteur_id for row in events if row.auteur_id is not None}
        authors = {}
        if author_ids:
            authors = {row.id_utilisateur: row.identifiant for row in self.s.scalars(
                select(UtilisateurModel).where(UtilisateurModel.id_utilisateur.in_(author_ids))
            ).all()}
        numbers = {row.id_version: row.numero_version for row in versions}
        product = self._product(org, composition.produit_id)
        return {
            "id": str(composition.id_composition),
            "produit_id": str(composition.produit_id),
            "produit": product.nom,
            "est_paquetage": True,
            "versions": [self._version_view(
                version, composition.version_active, baseline, activated, replaced, authors, numbers
            ) for version in versions],
        }

    def liste(self, org):
        rows = self.s.scalars(select(Composition).where(
            Composition.organisation_id == org
        ).order_by(Composition.cree_le.desc())).all()
        return [self.detail(org, composition.id_composition) for composition in rows]

    def candidats(self, org):
        rows = self.s.execute(select(
            ProduitModel.id_produit, ProduitModel.nom, ProduitModel.est_paquetage,
            ConditionnementModel.id_conditionnement, ConditionnementModel.libelle,
        ).join(
            ConditionnementModel,
            (ConditionnementModel.produit_id == ProduitModel.id_produit)
            & (ConditionnementModel.organisation_id == ProduitModel.organisation_id),
        ).where(
            ProduitModel.organisation_id == org,
            ConditionnementModel.organisation_id == org,
            ProduitModel.actif.is_(True),
            ConditionnementModel.actif.is_(True),
        ).order_by(ProduitModel.nom, ConditionnementModel.libelle)).all()
        values = {}
        for product_id, name, is_package, condition_id, condition_name in rows:
            value = values.setdefault(str(product_id), {
                "id": str(product_id), "nom": name,
                "est_paquetage": bool(is_package), "conditionnements": [],
            })
            value["conditionnements"].append({"id": str(condition_id), "libelle": condition_name})
        return list(values.values())

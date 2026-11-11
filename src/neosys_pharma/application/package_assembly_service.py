"""Atomic P9 package assembly using existing P3 FEFO and movement controls."""
from datetime import datetime, timezone
from uuid import UUID

from sqlalchemy import select

from neosys_pharma.application.stock_service import StockService
from neosys_pharma.infrastructure.catalogue_models import ConditionnementModel, ProduitModel
from neosys_pharma.infrastructure.package_models import (
    PackageCompositionModel as Composition,
    PackageCompositionVersionModel as Version,
    PackageCompositionLineModel as Line,
)
from neosys_pharma.infrastructure.stock_models import LotModel, StockEmplacementModel


class PackageAssemblyService:
    def __init__(self, stock: StockService):
        self.stock = stock
        self.s = stock.s

    def assembler(self, data):
        composition = self.s.scalar(select(Composition).where(
            Composition.organisation_id == self.stock.org,
            Composition.id_composition == data["composition_id"],
        ))
        if composition is None or composition.version_active is None:
            raise LookupError("Aucune composition active n’est disponible pour ce paquetage.")
        version = self.s.scalar(select(Version).where(
            Version.organisation_id == self.stock.org,
            Version.composition_id == composition.id_composition,
            Version.numero_version == composition.version_active,
        ))
        if version is None or not version.debut <= self.stock.jour or (version.fin and self.stock.jour > version.fin):
            raise ValueError("La composition active n’est pas applicable à la date du jour.")
        package = self.s.scalar(select(ProduitModel).where(
            ProduitModel.organisation_id == self.stock.org,
            ProduitModel.id_produit == composition.produit_id,
            ProduitModel.actif.is_(True), ProduitModel.est_paquetage.is_(True),
        ))
        if package is None:
            raise ValueError("Le produit de la composition n’est plus un paquetage actif.")
        output_pack = self.s.scalar(select(ConditionnementModel).where(
            ConditionnementModel.organisation_id == self.stock.org,
            ConditionnementModel.id_conditionnement == data["conditionnement_id"],
            ConditionnementModel.produit_id == package.id_produit,
            ConditionnementModel.actif.is_(True),
        ))
        if output_pack is None:
            raise ValueError("Conditionnement de sortie incompatible avec le paquetage.")
        components = self.s.scalars(select(Line).where(
            Line.organisation_id == self.stock.org,
            Line.version_id == version.id_version,
        ).order_by(Line.produit_id, Line.conditionnement_id)).all()
        if not components:
            raise ValueError("Une composition vide ne peut pas être assemblée.")
        component_rules = {
            component.conditionnement_id: self.stock.conditionnement(component.conditionnement_id)[1]
            for component in components
        }
        requires_finished_expiry = any(
            rules["gestion_peremption"] for rules in component_rules.values()
        )
        if requires_finished_expiry and not data.get("peremption"):
            raise ValueError(
                "La péremption du paquetage fini est obligatoire car un composant est soumis à péremption."
            )
        location = self.stock.emplacement(data["emplacement_id"], "stock.gerer")
        output_rules = self.stock.conditionnement(output_pack.id_conditionnement)[1]
        if output_rules["gestion_peremption"] and not data.get("peremption"):
            raise ValueError("Date de péremption du paquetage obligatoire selon le catalogue.")
        if data.get("peremption") and data["peremption"] < self.stock.jour:
            raise ValueError("La date de péremption du paquetage doit être future ou égale au jour courant.")
        lot_number = data["numero_lot"].strip()
        lot_key = "LOT:" + lot_number
        if self.s.scalar(select(LotModel.id).where(
            LotModel.organisation_id == self.stock.org,
            LotModel.conditionnement_id == output_pack.id_conditionnement,
            LotModel.cle == lot_key,
        )):
            raise ValueError("Ce numéro de lot existe déjà pour le conditionnement fini.")

        origin = f"Assemblage P9 {data['cle']}"
        consumed = []
        source_expiries = []
        for component in components:
            quantity = component.quantite * data["quantite_paquetages"]
            result = self.stock.sortie({
                "conditionnement_id": component.conditionnement_id,
                "emplacement_id": location.id_emplacement,
                "quantite": quantity,
                "origine": origin,
                "justification": data["justification"],
            }, "ASSEMBLAGE_P9")
            allocations = []
            for allocation in result["allocations"]:
                balance = self.stock.obtenir(StockEmplacementModel, allocation["stock_id"])
                source_lot = self.stock.obtenir(LotModel, balance.lot_id)
                expiry = source_lot.peremption
                if component_rules[component.conditionnement_id]["gestion_peremption"] and expiry is None:
                    raise ValueError(
                        "Un lot source alloué à un composant soumis à péremption n’a pas de date de péremption."
                    )
                if expiry is not None:
                    source_expiries.append({
                        "date": expiry,
                        "lot_id": str(source_lot.id),
                        "lot": source_lot.numero,
                        "quantite": allocation["quantite"],
                    })
                allocations.append({
                    **allocation,
                    "lot_id": str(source_lot.id),
                    "lot": source_lot.numero,
                    "peremption": expiry.isoformat() if expiry else None,
                })
            consumed.append({
                "produit_id": str(component.produit_id),
                "conditionnement_id": str(component.conditionnement_id),
                "quantite_par_paquet": component.quantite,
                "quantite_consommee": quantity,
                "allocations": allocations,
            })

        limiting_source = min(source_expiries, key=lambda item: item["date"]) if source_expiries else None
        expiry_limit = limiting_source["date"] if limiting_source else None
        if expiry_limit is not None and data.get("peremption") and data["peremption"] > expiry_limit:
            lot_label = limiting_source["lot"] or "sans numéro"
            raise ValueError(
                "La péremption du paquetage fini dépasse celle du lot composant alloué expirant en premier "
                f"({lot_label}, id {limiting_source['lot_id']}, {expiry_limit.isoformat()})."
            )

        output_lot = self.stock.creer_lot({
            "conditionnement_id": output_pack.id_conditionnement,
            "numero": lot_number,
            "peremption": data.get("peremption"),
        })
        lot = self.stock.obtenir(LotModel, output_lot["id"])
        balance = self.stock.balance(lot, location)
        movement = self.stock.mouvement(
            balance, data["quantite_paquetages"], 0, "ASSEMBLAGE_P9",
            origin, data["justification"],
        )
        return {
            "operation": "ASSEMBLAGE_P9", "composition_id": str(composition.id_composition),
            "version_id": str(version.id_version), "version": version.numero_version,
            "empreinte_composition": version.empreinte,
            "produit_paquetage_id": str(package.id_produit),
            "conditionnement_paquetage_id": str(output_pack.id_conditionnement),
            "lot_paquetage_id": str(lot.id), "numero_lot": lot.numero,
            "peremption": lot.peremption.isoformat() if lot.peremption else None,
            "peremption_limite_composants": expiry_limit.isoformat() if expiry_limit else None,
            "lot_source_limite_peremption": ({
                "lot_id": limiting_source["lot_id"],
                "lot": limiting_source["lot"],
                "peremption": expiry_limit.isoformat(),
                "quantite_allouee": limiting_source["quantite"],
            } if limiting_source else None),
            "peremption_limite_raison": (
                "Minimum des dates de péremption des lots sources alloués FEFO."
                if expiry_limit else
                "Aucun lot source alloué ne porte de péremption; aucune date n’est imposée par RG-P9-024."
            ),
            "emplacement_id": str(location.id_emplacement),
            "quantite_paquetages": data["quantite_paquetages"],
            "auteur_id": str(self.stock.user), "effectue_le": datetime.now(timezone.utc).isoformat(),
            "justification": data["justification"], "composants": consumed,
            "mouvement_paquetage_id": str(movement.id),
        }

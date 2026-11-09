"""Promotion administration and previews, kept outside P4/P5 sale services."""
from dataclasses import asdict
from datetime import date, datetime, timezone
from decimal import Decimal
from hashlib import sha256
import json
from uuid import UUID, uuid4, uuid5

from sqlalchemy import String, or_, select
from sqlalchemy.exc import IntegrityError

from neosys_pharma.application.catalogue_service import CatalogueService
from neosys_pharma.application.tarification_service import TarificationService
from neosys_pharma.domain.promotions import Promotion, money, periods_overlap, reduction
from neosys_pharma.infrastructure.catalogue_models import CategorieProduitModel, ConditionnementModel, ProduitModel
from neosys_pharma.infrastructure.catalogue_repository import SqlAlchemyCatalogueRepository
from neosys_pharma.infrastructure.organisation_models import OrganisationModel, SiteModel
from neosys_pharma.infrastructure.promotion_models import PromotionEventModel, PromotionLineModel, PromotionModel, PromotionSiteModel, PromotionVersionModel


def now():
    return datetime.now(timezone.utc)


def sid(value):
    return str(value) if value is not None else None


class PromotionsService:
    def __init__(self, session):
        self.session = session
        self.catalogue_repo = SqlAlchemyCatalogueRepository(session)
        self.tarification = TarificationService(CatalogueService(self.catalogue_repo))

    def _lock(self, org):
        row = self.session.scalar(select(OrganisationModel).where(OrganisationModel.id_organisation == org).with_for_update())
        if row is None:
            raise LookupError("Organisation introuvable.")

    def _promotion(self, org, promotion_id):
        row = self.session.scalar(select(PromotionModel).where(PromotionModel.organisation_id == org, PromotionModel.id_promotion == promotion_id))
        if row is None:
            raise LookupError("Promotion introuvable dans cette organisation.")
        return row

    def _sites(self, org, ids):
        ids = list(ids)
        if len(ids) != len(set(ids)):
            raise ValueError("Un même site a été choisi plusieurs fois.")
        if not ids:
            raise ValueError("Choisissez au moins un site pour cette promotion.")
        rows = self.session.scalars(select(SiteModel).where(SiteModel.organisation_id == org, SiteModel.id_site.in_(ids))).all()
        found = {row.id_site: row for row in rows}
        if len(found) != len(ids):
            raise ValueError("Un site sélectionné est absent de cette organisation.")
        if any(not row.actif for row in rows):
            raise ValueError("Une promotion ne peut pas cibler un site inactif.")
        return ids

    def _line_values(self, org, values):
        if not values:
            raise ValueError("Sélectionnez au moins un produit ou conditionnement.")
        result = []
        seen = set()
        for item in values:
            product_id = item["produit_id"]
            pack_id = item.get("conditionnement_id")
            key = (product_id, pack_id)
            if key in seen:
                raise ValueError("Un même produit ou conditionnement est répété.")
            seen.add(key)
            product = self.session.scalar(select(ProduitModel).where(ProduitModel.organisation_id == org, ProduitModel.id_produit == product_id))
            if product is None:
                raise ValueError("Produit absent de cette organisation.")
            if pack_id is not None:
                pack = self.session.scalar(select(ConditionnementModel).where(ConditionnementModel.organisation_id == org, ConditionnementModel.id_conditionnement == pack_id, ConditionnementModel.produit_id == product_id))
                if pack is None:
                    raise ValueError("Conditionnement incompatible avec le produit ou l’organisation.")
                if not pack.actif:
                    raise ValueError("Un conditionnement inactif ne peut pas être sélectionné.")
            if not product.actif:
                raise ValueError("Un produit inactif ne peut pas être sélectionné.")
            category = self.session.scalar(select(CategorieProduitModel).where(CategorieProduitModel.organisation_id == org, CategorieProduitModel.id_categorie == product.categorie_id))
            allowed = product.promotion_autorisee if product.promotion_autorisee is not None else bool(category and category.promotion_autorisee)
            if not allowed:
                raise ValueError(f"{product.nom} n’autorise pas les promotions dans le catalogue.")
            result.append({"produit_id": product_id, "conditionnement_id": pack_id})
        return result

    def _scope(self, promotion):
        sites = list(self.session.scalars(select(PromotionSiteModel.site_id).where(PromotionSiteModel.organisation_id == promotion.organisation_id, PromotionSiteModel.promotion_id == promotion.id_promotion).order_by(PromotionSiteModel.site_id)))
        lines = self.session.scalars(select(PromotionLineModel).where(PromotionLineModel.organisation_id == promotion.organisation_id, PromotionLineModel.promotion_id == promotion.id_promotion).order_by(PromotionLineModel.produit_id, PromotionLineModel.conditionnement_id)).all()
        return sites, [{"produit_id": line.produit_id, "conditionnement_id": line.conditionnement_id} for line in lines]

    def _snapshot(self, promotion):
        sites, lines = self._scope(promotion)
        return {
            "id_promotion": sid(promotion.id_promotion), "organisation_id": sid(promotion.organisation_id),
            "version": promotion.version, "code": promotion.code, "nom": promotion.nom,
            "type_avantage": promotion.type_avantage, "taux": str(promotion.taux),
            "debut": promotion.debut.isoformat(), "fin": promotion.fin.isoformat() if promotion.fin else None,
            "active": promotion.active, "sites_ids": sorted(sid(x) for x in sites),
            "description": promotion.description,
            "lignes": [{"produit_id": sid(x["produit_id"]), "conditionnement_id": sid(x["conditionnement_id"])} for x in lines],
        }

    def _append_version(self, promotion, author):
        snapshot = self._snapshot(promotion)
        encoded = json.dumps(snapshot, sort_keys=True, ensure_ascii=False, separators=(",", ":"))
        version = PromotionVersionModel(id=uuid4(), organisation_id=promotion.organisation_id,
            promotion_id=promotion.id_promotion, version=promotion.version, snapshot=snapshot,
            snapshot_hash=sha256(encoded.encode("utf-8")).hexdigest(), auteur_id=author, cree_le=now())
        self.session.add(version)
        # SessionLocal disables autoflush: persist before the audit event references it.
        self.session.flush()
        return version

    def _append_draft_event(self, promotion, version, author, *, imported=False, key=None):
        from neosys_pharma.application.promotion_lifecycle_service import _json_hash, NAMESPACE
        kind = "IMPORT_BROUILLON" if imported else "BROUILLON"
        details = {"snapshot_hash": version.snapshot_hash, "version": version.version}
        event_key = key or uuid5(NAMESPACE, f"draft:{version.id}")
        fingerprint = _json_hash({"promotion": str(promotion.id_promotion), "version": str(version.id),
                                  "type": kind, "donnees": details})
        self.session.add(PromotionEventModel(
            id=uuid4(), organisation_id=promotion.organisation_id, promotion_id=promotion.id_promotion,
            version_id=version.id, type_evenement=kind, effective_le=None, enregistre_le=now(),
            auteur_id=author, motif=None, donnees=details, cle_idempotence=event_key, empreinte=fingerprint,
        ))

    def _overlap(self, first, second):
        if not periods_overlap(first.debut, first.fin, second.debut, second.fin):
            return False
        first_sites, first_lines = self._scope(first)
        second_sites, second_lines = self._scope(second)
        if not set(first_sites).intersection(second_sites):
            return False
        return any(a["produit_id"] == b["produit_id"] and
                   (a["conditionnement_id"] is None or b["conditionnement_id"] is None or a["conditionnement_id"] == b["conditionnement_id"])
                   for a in first_lines for b in second_lines)

    def _check_conflicts(self, promotion, exclude_id=None):
        rows = self.session.scalars(select(PromotionModel).where(
            PromotionModel.organisation_id == promotion.organisation_id,
            PromotionModel.active.is_(True),
            PromotionModel.id_promotion != (exclude_id or promotion.id_promotion),
        )).all()
        for other in rows:
            if self._overlap(promotion, other):
                raise ValueError(f"Période ou produit en conflit avec la promotion {other.code}. Ajustez la configuration avant activation.")

    def _replace_scope(self, promotion, site_ids, line_values):
        self.session.query(PromotionSiteModel).filter_by(organisation_id=promotion.organisation_id, promotion_id=promotion.id_promotion).delete(synchronize_session=False)
        self.session.query(PromotionLineModel).filter_by(organisation_id=promotion.organisation_id, promotion_id=promotion.id_promotion).delete(synchronize_session=False)
        for site_id in site_ids:
            self.session.add(PromotionSiteModel(id=uuid4(), organisation_id=promotion.organisation_id, promotion_id=promotion.id_promotion, site_id=site_id))
        for line in line_values:
            self.session.add(PromotionLineModel(id=uuid4(), organisation_id=promotion.organisation_id, promotion_id=promotion.id_promotion, **line))

    def _serialize(self, promotion, include_history=False):
        sites, lines = self._scope(promotion)
        site_rows = self.session.scalars(select(SiteModel).where(SiteModel.organisation_id == promotion.organisation_id, SiteModel.id_site.in_(sites))).all() if sites else []
        products = {x.id_produit: x for x in self.session.scalars(select(ProduitModel).where(ProduitModel.organisation_id == promotion.organisation_id, ProduitModel.id_produit.in_({l["produit_id"] for l in lines}))).all()} if lines else {}
        packs = {x.id_conditionnement: x for x in self.session.scalars(select(ConditionnementModel).where(ConditionnementModel.organisation_id == promotion.organisation_id, ConditionnementModel.id_conditionnement.in_({l["conditionnement_id"] for l in lines if l["conditionnement_id"]}))).all()} if any(l["conditionnement_id"] for l in lines) else {}
        result = {
            "id_promotion": sid(promotion.id_promotion), "organisation_id": sid(promotion.organisation_id),
            "code": promotion.code, "nom": promotion.nom, "type_avantage": promotion.type_avantage,
            "taux": str(promotion.taux), "debut": promotion.debut.isoformat(), "fin": promotion.fin.isoformat() if promotion.fin else None,
            "active": promotion.active, "version": promotion.version,
            "description": promotion.description,
            "sites": [{"id_site": sid(x.id_site), "code": x.code, "nom": x.nom} for x in sorted(site_rows, key=lambda x: (x.code, str(x.id_site)))],
            "lignes": [{"produit_id": sid(line["produit_id"]), "produit": products[line["produit_id"]].nom,
                        "conditionnement_id": sid(line["conditionnement_id"]),
                        "conditionnement": packs[line["conditionnement_id"]].libelle if line["conditionnement_id"] else "Tous les conditionnements"} for line in lines],
        }
        if include_history:
            history = self.session.scalars(select(PromotionVersionModel).where(PromotionVersionModel.organisation_id == promotion.organisation_id, PromotionVersionModel.promotion_id == promotion.id_promotion).order_by(PromotionVersionModel.version.desc())).all()
            from neosys_pharma.application.promotion_lifecycle_service import PromotionLifecycleService
            lifecycle = PromotionLifecycleService(self.session)
            result["versions"] = [{"id": sid(x.id), "version": x.version, "statut": lifecycle._version_state(promotion.organisation_id, x)[0],
                                    "evenements": [{"type": event.type_evenement, "effective_le": event.effective_le.isoformat() if event.effective_le else None,
                                                   "enregistre_le": event.enregistre_le.isoformat(), "auteur_id": sid(event.auteur_id), "motif": event.motif,
                                                   "donnees": event.donnees} for event in lifecycle._events(promotion.organisation_id, x.id)],
                                    "snapshot": x.snapshot, "snapshot_hash": x.snapshot_hash, "cree_le": x.cree_le.isoformat(), "auteur_id": sid(x.auteur_id)} for x in history]
            result["statut"] = result["versions"][0]["statut"] if result["versions"] else "BROUILLON"
            result["active"] = result["statut"] == "APPLICABLE"
        return result

    def lister(self, org, site, *, query="", status=None, date_from=None, date_to=None, page=1, page_size=25):
        stmt = select(PromotionModel).join(PromotionSiteModel, PromotionSiteModel.promotion_id == PromotionModel.id_promotion).where(
            PromotionModel.organisation_id == org, PromotionSiteModel.organisation_id == org, PromotionSiteModel.site_id == site)
        if query:
            term = f"%{query.strip()}%"
            stmt = stmt.where(or_(PromotionModel.code.ilike(term), PromotionModel.nom.ilike(term)))
        if date_from: stmt = stmt.where(PromotionModel.fin.is_(None) | (PromotionModel.fin >= date_from))
        if date_to: stmt = stmt.where(PromotionModel.debut <= date_to)
        rows = self.session.scalars(stmt.distinct().order_by(PromotionModel.code, PromotionModel.id_promotion)).all()
        items = [self._serialize(row, include_history=True) for row in rows]
        if status == "active":
            items = [item for item in items if item["active"]]
        elif status == "inactive":
            items = [item for item in items if not item["active"]]
        total = len(items)
        offset = (page - 1) * page_size
        return {"items": items[offset:offset + page_size], "total": total, "page": page, "page_size": page_size}

    def consulter(self, org, promotion_id):
        return self._serialize(self._promotion(org, promotion_id), include_history=True)

    def creer(self, org, author, values):
        try:
            self._lock(org)
            if values.get("active"):
                raise ValueError("Une promotion est créée en brouillon et doit être validée explicitement.")
            promotion = Promotion(organisation_id=org, code=values["code"], nom=values["nom"],
                debut=values["debut"], fin=values.get("fin"), taux=values["taux"], active=values.get("active", False))
            sites = self._sites(org, values["sites_ids"])
            lines = self._line_values(org, values["lignes"])
            timestamp = now()
            row = PromotionModel(id_promotion=promotion.id_promotion, organisation_id=org, code=promotion.code,
                nom=promotion.nom, type_avantage="POURCENTAGE", taux=promotion.taux, debut=promotion.debut,
                fin=promotion.fin, active=False, version=1, description=(values.get("description") or None), cree_par=author, cree_le=timestamp,
                modifie_par=author, modifie_le=timestamp)
            self.session.add(row)
            self.session.flush()
            self._replace_scope(row, sites, lines)
            self.session.flush()
            if promotion.active: self._check_conflicts(promotion)
            version = self._append_version(row, author)
            self._append_draft_event(row, version, author)
            self.session.commit()
            return self._serialize(row, include_history=True)
        except IntegrityError as exc:
            self.session.rollback()
            raise ValueError("Code ou cible déjà utilisé dans cette organisation.") from exc
        except Exception:
            self.session.rollback()
            raise

    def modifier(self, org, author, promotion_id, expected_version, values):
        try:
            self._lock(org)
            row = self._promotion(org, promotion_id)
            if row.version != expected_version:
                raise RuntimeError("Cette promotion a été modifiée depuis son affichage. Rechargez avant de continuer.")
            if values.get("active") is not None and values.get("active") != row.active:
                raise ValueError("Le statut ne se modifie pas dans le formulaire ; validez, annulez ou arrêtez une version via son action dédiée.")
            if values["code"] != row.code:
                raise ValueError("Le code d’une promotion est immuable ; créez une autre promotion pour changer son identifiant.")
            sites = self._sites(org, values["sites_ids"])
            lines = self._line_values(org, values["lignes"])
            updated = Promotion(organisation_id=org, code=row.code, nom=values["nom"], debut=values["debut"], fin=values.get("fin"), taux=values["taux"], active=False, id_promotion=row.id_promotion, version=row.version + 1)
            old_sites, old_lines = self._scope(row)
            line_key=lambda item:(str(item["produit_id"]),str(item["conditionnement_id"]) if item.get("conditionnement_id") else "")
            commercial_changed = (updated.taux != row.taux or updated.debut != row.debut or updated.fin != row.fin
                                  or set(sites) != set(old_sites)
                                  or sorted(map(line_key,lines)) != sorted(map(line_key,old_lines)))
            old_editorial = {"nom": row.nom, "description": row.description}
            new_editorial = {"nom": updated.nom, "description": values.get("description") or None}
            if commercial_changed:
                row.taux, row.debut, row.fin = updated.taux, updated.debut, updated.fin
                row.active = False
                row.version = updated.version
                self._replace_scope(row, sites, lines)
                self.session.flush()
                version = self._append_version(row, author)
                self._append_draft_event(row, version, author)
            if old_editorial != new_editorial:
                row.nom, row.description = new_editorial["nom"], new_editorial["description"]
                current = self.session.scalar(select(PromotionVersionModel).where(
                    PromotionVersionModel.organisation_id == org, PromotionVersionModel.promotion_id == row.id_promotion,
                    PromotionVersionModel.version == row.version,
                ))
                details = {"avant": old_editorial, "apres": new_editorial}
                from neosys_pharma.application.promotion_lifecycle_service import _json_hash, NAMESPACE
                self.session.add(PromotionEventModel(
                    id=uuid4(), organisation_id=org, promotion_id=row.id_promotion,
                    version_id=current.id if current else None, type_evenement="CHANGEMENT_EDITORIAL",
                    effective_le=now(), enregistre_le=now(), auteur_id=author,
                    motif="Modification du libellé/de la description uniquement.", donnees=details,
                    cle_idempotence=uuid5(NAMESPACE, f"editorial:{row.id_promotion}:{row.version}:{row.modifie_le.isoformat()}"),
                    empreinte=_json_hash(details),
                ))
            row.modifie_par, row.modifie_le = author, now()
            self.session.commit()
            return self._serialize(row, include_history=True)
        except IntegrityError as exc:
            self.session.rollback()
            raise ValueError("Code ou cible déjà utilisé dans cette organisation.") from exc
        except Exception:
            self.session.rollback()
            raise

    def produits(self, org, query="", page=1, page_size=25):
        stmt = select(ProduitModel, CategorieProduitModel).join(CategorieProduitModel,
            (CategorieProduitModel.id_categorie == ProduitModel.categorie_id) & (CategorieProduitModel.organisation_id == org)).where(ProduitModel.organisation_id == org, ProduitModel.actif.is_(True))
        if query: stmt = stmt.where(or_(ProduitModel.nom.ilike(f"%{query.strip()}%"), ProduitModel.id_produit.cast(String).ilike(f"%{query.strip()}%")))
        rows = self.session.execute(stmt.order_by(ProduitModel.nom, ProduitModel.id_produit).offset((page-1)*page_size).limit(page_size)).all()
        items = []
        for product, category in rows:
            allowed = product.promotion_autorisee if product.promotion_autorisee is not None else category.promotion_autorisee
            packs = self.session.scalars(select(ConditionnementModel).where(ConditionnementModel.organisation_id == org, ConditionnementModel.produit_id == product.id_produit, ConditionnementModel.actif.is_(True)).order_by(ConditionnementModel.code)).all()
            items.append({"id_produit": sid(product.id_produit), "nom": product.nom, "promotion_autorisee": bool(allowed),
                "conditionnements": [{"id_conditionnement": sid(pack.id_conditionnement), "code": pack.code, "libelle": pack.libelle} for pack in packs]})
        return {"items": items, "page": page, "page_size": page_size}

    def previsualiser(self, org, site_id, promotion_id, product_id, pack_id, quantity, day):
        if quantity < 1 or quantity > 1_000_000:
            raise ValueError("La quantité doit être comprise entre 1 et 1 000 000.")
        site = self.session.scalar(select(SiteModel).where(SiteModel.id_site == site_id, SiteModel.organisation_id == org, SiteModel.actif.is_(True)))
        if site is None:
            raise LookupError("Site actif introuvable dans cette organisation.")
        pack = self.session.scalar(select(ConditionnementModel).where(ConditionnementModel.id_conditionnement == pack_id, ConditionnementModel.organisation_id == org, ConditionnementModel.produit_id == product_id, ConditionnementModel.actif.is_(True)))
        product = self.session.scalar(select(ProduitModel).where(ProduitModel.id_produit == product_id, ProduitModel.organisation_id == org, ProduitModel.actif.is_(True)))
        if pack is None or product is None:
            raise ValueError("Produit ou conditionnement absent, inactif ou hors organisation.")
        price = self.tarification.resoudre(org, site_id, pack_id, day)
        if not price.get("disponible"):
            raise ValueError(price.get("motif", "Aucun tarif catalogue applicable."))
        base = Decimal(price["montant_ht"])
        base_tax = Decimal(price["taux_tva"])
        promotion = self._promotion(org, promotion_id) if promotion_id else None
        applicable = False
        reason = "Aucune promotion sélectionnée; le tarif normal est conservé."
        promo_result = None
        if promotion:
            from neosys_pharma.application.promotion_lifecycle_service import PromotionLifecycleService
            lifecycle=PromotionLifecycleService(self.session);instant=datetime.now(timezone.utc)
            live=[]
            for version in lifecycle._candidate_rows(org):
                state,accepted=lifecycle._version_state(org,version,instant)
                if state!="APPLICABLE" or accepted is None:continue
                binding=accepted.donnees
                if (str(site_id) in binding.get("sites_ids",[]) and
                    any(target.get("produit_id")==str(product_id) and
                        (target.get("conditionnement_id") is None or target.get("conditionnement_id")==str(pack_id))
                        for target in binding.get("lignes",[]))):
                    live.append((version,binding,accepted))
            if len(live)>1:
                raise ValueError("Plusieurs versions validées sont applicables à cette ligne; prévisualisation bloquée.")
            if live and live[0][0].promotion_id==promotion.id_promotion:
                selected_version,binding,selected_event=live[0]
                selected_state="APPLICABLE"
            else:
                selected_version=self.session.scalar(select(PromotionVersionModel).where(
                    PromotionVersionModel.organisation_id==org,
                    PromotionVersionModel.promotion_id==promotion.id_promotion,
                    PromotionVersionModel.version==promotion.version,
                ))
                selected_state,selected_event=lifecycle._version_state(org,selected_version,instant) if selected_version else ("BROUILLON",None)
                binding=None
            if live and live[0][0].promotion_id!=promotion.id_promotion:
                raise ValueError("Une autre promotion est applicable. Le choix est bloqué sans sélection métier explicite.")
            draft_simulation=selected_state=="BROUILLON" and selected_version is not None
            if binding is not None or draft_simulation:
                snapshot=selected_version.snapshot if draft_simulation else selected_event.donnees
                targets=snapshot.get("lignes",[])
                sites=snapshot.get("sites_ids",[])
                target=(str(site_id) in sites and any(item.get("produit_id")==str(product_id) and
                    (item.get("conditionnement_id") is None or item.get("conditionnement_id")==str(pack_id)) for item in targets))
                if target:
                    category=self.session.scalar(select(CategorieProduitModel).where(
                        CategorieProduitModel.id_categorie==product.categorie_id,
                        CategorieProduitModel.organisation_id==org))
                    allowed=product.promotion_autorisee if product.promotion_autorisee is not None else bool(category and category.promotion_autorisee)
                    if not allowed:raise ValueError("Le catalogue interdit les promotions sur ce produit.")
                    rate=Decimal(binding["taux"] if binding is not None else snapshot["taux"])
                    applicable=True
                    reason=("Promotion validée actuellement applicable; aperçu seul, aucune vente modifiée."
                            if binding is not None else "Simulation d’un brouillon; aucune vente n’est modifiée.")
                    promo_result={"id_promotion":sid(promotion.id_promotion),
                        "version":selected_version.version,"version_id":sid(selected_version.id),
                        "code":selected_version.snapshot["code"],"nom":selected_version.snapshot["nom"],
                        "taux":str(rate),"active":binding is not None,
                        "snapshot_hash":selected_version.snapshot_hash}
                else:
                    reason="Cette version ne cible pas le site, le produit ou le conditionnement; le tarif normal est conservé."
            elif selected_state=="PROGRAMMEE":
                reason="Cette version n’est pas encore applicable à l’instant serveur; le tarif normal est conservé."
            else:
                reason="Aucune version validée applicable; le tarif normal est conservé."
        discount_unit = reduction(base, Decimal(promo_result["taux"])) if applicable and promo_result else Decimal("0.00")
        net_unit = base - discount_unit
        base_total = money(base * quantity)
        discount_total = money(discount_unit * quantity)
        net_total = base_total - discount_total
        vat_total = money(net_total * base_tax / Decimal("100"))
        return {
            "site_id": sid(site_id), "conditionnement_id": sid(pack_id), "produit_id": sid(product_id),
            "jour": day.isoformat(), "quantite": quantity,
            "prix_unitaire_catalogue_ht": str(base), "prix_catalogue_ht": str(base_total),
            "promotion_applicable": applicable, "motif": reason, "promotion": promo_result,
            "taux_reduction": str(promo_result["taux"] if applicable and promo_result else Decimal("0")),
            "montant_reduction_unitaire_ht": str(discount_unit), "montant_reduction_ht": str(discount_total),
            "prix_unitaire_net_ht": str(net_unit), "prix_net_ht": str(net_total),
            "taux_tva": str(base_tax), "montant_tva": str(vat_total), "montant_ttc": str(net_total + vat_total),
            "devise": price["devise"], "tarif_id": sid(price["tarif_id"]),
        }

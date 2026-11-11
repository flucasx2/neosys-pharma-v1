"""Prévisualisation sans écriture et confirmation atomique de lots de promotions."""
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
import json
from uuid import UUID, uuid4

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from neosys_pharma.application.promotions_service import PromotionsService, sid
from neosys_pharma.domain.promotion_import import lire_import
from neosys_pharma.domain.promotions import Promotion, periods_overlap
from neosys_pharma.infrastructure.catalogue_models import (
    CategorieProduitModel, ConditionnementModel, ProduitModel, ReferenceProduitModel,
)
from neosys_pharma.infrastructure.organisation_models import SiteModel
from neosys_pharma.infrastructure.promotion_models import (
    ImportPromotionLineModel, ImportPromotionModel, PromotionLineModel,
    PromotionModel, PromotionPolicyVersionModel, PromotionSiteModel,
)


def _now():
    return datetime.now(timezone.utc)


class PromotionImportService:
    STATUSES = ("VALIDEE", "REJETEE", "AMBIGUE")

    def __init__(self, session):
        self.session = session
        self.promotions = PromotionsService(session)

    @staticmethod
    def _safe_filename(name, format_fichier):
        if (not isinstance(name, str) or not name.strip() or len(name.strip()) > 200
                or any(ord(char) < 32 for char in name) or "/" in name or "\\" in name):
            raise ValueError("Nom de fichier invalide.")
        expected = ".csv" if format_fichier == "CSV" else ".xlsx" if format_fichier == "XLSX" else None
        if expected is None or not name.lower().endswith(expected):
            raise ValueError("L’extension du fichier doit correspondre au format CSV ou XLSX choisi.")
        return name.strip()

    def _sites(self, org, site_ids):
        if not site_ids or len(site_ids) > 100 or len(site_ids) != len(set(site_ids)):
            raise ValueError("Sélectionnez entre 1 et 100 sites autorisés, sans répétition.")
        rows = self.session.scalars(select(SiteModel).where(
            SiteModel.organisation_id == org, SiteModel.id_site.in_(site_ids), SiteModel.actif.is_(True))).all()
        if len(rows) != len(site_ids):
            raise LookupError("Un site sélectionné est absent, inactif ou hors organisation.")
        return rows

    def _designation(self, org, data):
        matches = self.session.execute(
            select(ReferenceProduitModel, ConditionnementModel, ProduitModel)
            .join(ConditionnementModel, (ConditionnementModel.id_conditionnement == ReferenceProduitModel.conditionnement_id)
                  & (ConditionnementModel.organisation_id == org))
            .join(ProduitModel, (ProduitModel.id_produit == ConditionnementModel.produit_id)
                  & (ProduitModel.organisation_id == org))
            .where(ReferenceProduitModel.organisation_id == org,
                   ReferenceProduitModel.type_reference == data["product_reference_type"],
                   ReferenceProduitModel.valeur == data["product_reference"],
                   ReferenceProduitModel.actif.is_(True))
        ).all()
        if not matches:
            return None, None, "REJETEE", "Produit inconnu : vérifiez le type et la référence dans le catalogue de cette organisation."
        if len(matches) != 1:
            return None, None, "AMBIGUE", "Cette référence désigne plusieurs conditionnements ; une référence unique est requise."
        _, pack, product = matches[0]
        if pack.code != data["conditionnement_code"]:
            return product, pack, "REJETEE", "Le code de conditionnement ne correspond pas à la référence produit."
        if not pack.actif or not product.actif:
            return product, pack, "REJETEE", "Produit ou conditionnement inactif dans le catalogue."
        category = self.session.scalar(select(CategorieProduitModel).where(
            CategorieProduitModel.organisation_id == org,
            CategorieProduitModel.id_categorie == product.categorie_id))
        allowed = product.promotion_autorisee if product.promotion_autorisee is not None else bool(category and category.promotion_autorisee)
        if not allowed:
            return product, pack, "REJETEE", "Ce produit n’autorise pas les promotions dans le catalogue."
        return product, pack, "VALIDEE", ""

    def _active_overlap(self, org, sites, campaign, rows):
        start = date.fromisoformat(campaign["debut"])
        end = date.fromisoformat(campaign["fin"]) if campaign["fin"] else None
        candidate_targets = {(row["_produit_id"], row["_conditionnement_id"]) for row in rows
                             if row["_statut"] == "VALIDEE"}
        if not candidate_targets:
            return None
        candidates = self.session.scalars(select(PromotionModel).where(
            PromotionModel.organisation_id == org, PromotionModel.active.is_(True),
            PromotionModel.debut <= (end or date.max),
            (PromotionModel.fin.is_(None) | (PromotionModel.fin >= start)))).all()
        target_site_ids = set(sites)
        for active in candidates:
            if active.code == campaign["promotion_code"]:
                continue
            active_sites = set(self.session.scalars(select(PromotionSiteModel.site_id).where(
                PromotionSiteModel.organisation_id == org,
                PromotionSiteModel.promotion_id == active.id_promotion)))
            if not active_sites.intersection(target_site_ids) or not periods_overlap(start, end, active.debut, active.fin):
                continue
            active_lines = self.session.scalars(select(PromotionLineModel).where(
                PromotionLineModel.organisation_id == org,
                PromotionLineModel.promotion_id == active.id_promotion)).all()
            for product_id, pack_id in candidate_targets:
                if any(line.produit_id == product_id and
                       (line.conditionnement_id is None or pack_id is None or line.conditionnement_id == pack_id)
                       for line in active_lines):
                    return active.code

        # New lifecycle versions intentionally keep the legacy ``active`` flag
        # false. Include approved scheduled/applicable snapshots in the same
        # conservative import preview check; validation remains the final,
        # transactionally serialized conflict gate.
        from neosys_pharma.application.promotion_lifecycle_service import PromotionLifecycleService
        lifecycle = PromotionLifecycleService(self.session)
        candidate_start = datetime.combine(start, time.min, timezone.utc)
        candidate_end = (datetime.combine(end + timedelta(days=1), time.min, timezone.utc)
                         if end else None)
        target_lines = [{"produit_id": str(product_id), "conditionnement_id": str(pack_id) if pack_id else None}
                        for product_id, pack_id in candidate_targets]
        for version in lifecycle._candidate_rows(org):
            state, accepted = lifecycle._version_state(org, version)
            if accepted is None or state not in {"PROGRAMMEE", "APPLICABLE"}:
                continue
            other = self.session.get(PromotionModel, version.promotion_id)
            if other is None or other.code == campaign["promotion_code"]:
                continue
            binding = accepted.donnees
            if not target_site_ids.intersection(UUID(site_id) for site_id in binding.get("sites_ids", [])):
                continue
            other_start = datetime.fromisoformat(binding["debut_utc"])
            other_end = (datetime.fromisoformat(binding["fin_utc"])
                         if binding.get("fin_utc") else None)
            stop = next((event for event in reversed(lifecycle._events(org, version.id))
                         if event.type_evenement == "ARRETEE"), None)
            if stop and stop.effective_le:
                stop_at = stop.effective_le.replace(tzinfo=timezone.utc) if stop.effective_le.tzinfo is None else stop.effective_le
                other_end = min(other_end, stop_at) if other_end else stop_at
            time_overlap = ((candidate_end is None or other_start < candidate_end)
                            and (other_end is None or candidate_start < other_end))
            if not time_overlap:
                continue
            if any(a["produit_id"] == b["produit_id"] and
                   (not a.get("conditionnement_id") or not b.get("conditionnement_id")
                    or a["conditionnement_id"] == b.get("conditionnement_id"))
                   for a in target_lines for b in binding.get("lignes", [])):
                return other.code
        return None

    def analyser(self, org, site_ids, data):
        filename = self._safe_filename(data["nom_fichier"], data["format"])
        self._sites(org, site_ids)
        policy = self.session.scalar(select(PromotionPolicyVersionModel).where(
            PromotionPolicyVersionModel.organisation_id == org
        ).order_by(PromotionPolicyVersionModel.revision.desc()).limit(1))
        digest, parsed = lire_import(data["contenu_base64"], data["format"], data.get("feuille"))
        lines = []
        groups = {}
        for parsed_row in parsed:
            values = parsed_row["donnees"]
            code = values.get("promotion_code", "").upper()
            campaign = {
                "promotion_code": code,
                "promotion_name": values.get("promotion_name", ""),
                "debut": values.get("debut"), "fin": values.get("fin"),
                "taux": values.get("taux", ""),
            }
            errors = list(parsed_row["erreurs"])
            line = {
                "numero": parsed_row["numero"], "reference_produit": values.get("product_reference", ""),
                "designation": "Produit non trouvé", "promotion": code or "(sans code)",
                "periode": f"{campaign['debut'] or '?'} au {campaign['fin'] or 'sans fin'}",
                "taux": values.get("taux", ""), "statut": "REJETEE" if errors else "VALIDEE",
                "motif": "; ".join(errors), "_data": values, "_campaign": campaign,
                "_produit_id": None, "_conditionnement_id": None, "_statut": "REJETEE" if errors else "VALIDEE",
            }
            if code:
                groups.setdefault(code, []).append(line)
            if not errors:
                product, pack, status, reason = self._designation(org, values)
                if product:
                    line["designation"] = product.nom
                if status != "VALIDEE":
                    line["_statut"] = status
                    line["motif"] = "; ".join(filter(None, (line["motif"], reason)))
                if product and pack:
                    line["_produit_id"], line["_conditionnement_id"] = product.id_produit, pack.id_conditionnement
            lines.append(line)

        # Each promotion code has exactly one definition in a file. Conflicting definitions
        # are ambiguous; this importer never chooses which one should win.
        for code, campaign_rows in groups.items():
            definitions = {tuple(row["_campaign"].get(key) for key in ("promotion_name", "debut", "fin", "taux"))
                           for row in campaign_rows}
            if len(definitions) > 1:
                for row in campaign_rows:
                    row["_statut"] = "AMBIGUE"
                    row["motif"] = "; ".join(filter(None, (row["motif"], "Code promotion associé à plusieurs noms, périodes ou taux dans le fichier.")))
            existing = self.session.scalar(select(PromotionModel.id_promotion).where(
                PromotionModel.organisation_id == org, PromotionModel.code == code))
            if existing:
                for row in campaign_rows:
                    row["_statut"] = "REJETEE"
                    row["motif"] = "; ".join(filter(None, (row["motif"], "Ce code de promotion existe déjà ; aucune version ne sera remplacée.")))

            # Imports create drafts, but a configured organization ceiling still
            # constrains which drafts may enter the system. With no policy yet,
            # drafts remain importable; the lifecycle service blocks validation.
            if policy is not None:
                try:
                    rate = Decimal(str(campaign_rows[0]["_campaign"]["taux"]))
                except Exception:
                    rate = None
                if rate is not None and rate.is_finite() and rate > policy.plafond_taux:
                    for row in campaign_rows:
                        row["_statut"] = "REJETEE"
                        row["motif"] = "; ".join(filter(None, (row["motif"],
                            f"Taux supérieur au plafond promotionnel courant ({policy.plafond_taux} %).")))

            targets = {}
            for row in campaign_rows:
                if row["_produit_id"] is None:
                    continue
                key = (row["_produit_id"], row["_conditionnement_id"])
                targets.setdefault(key, []).append(row)
            for duplicate_rows in targets.values():
                if len(duplicate_rows) > 1:
                    for row in duplicate_rows:
                        row["_statut"] = "REJETEE"
                        row["motif"] = "; ".join(filter(None, (row["motif"], "Produit répété pour cette promotion dans le fichier.")))

            candidate_rows = [row for row in campaign_rows if row["_statut"] == "VALIDEE"]
            if candidate_rows:
                conflict = self._active_overlap(org, site_ids, campaign_rows[0]["_campaign"], candidate_rows)
                if conflict:
                    for row in campaign_rows:
                        row["_statut"] = "REJETEE"
                        row["motif"] = "; ".join(filter(None, (row["motif"], f"Chevauchement avec la promotion active {conflict}.")))

        prior = self.session.scalar(select(ImportPromotionModel.id_import).where(
            ImportPromotionModel.organisation_id == org,
            ImportPromotionModel.empreinte_fichier == digest))
        if prior:
            for row in lines:
                row["_statut"] = "REJETEE"
                row["motif"] = "; ".join(filter(None, (row["motif"], "Ce fichier a déjà été importé ; aucune seconde importation n’est possible.")))

        counts = {status: sum(row["_statut"] == status for row in lines) for status in self.STATUSES}
        confirmation = sha256(json.dumps({"fichier": digest, "format": data["format"],
            "nom": filename, "sites": sorted(str(site_id) for site_id in site_ids)},
            sort_keys=True, separators=(",", ":")).encode("utf-8")).hexdigest()
        for row in lines:
            row["statut"] = row["_statut"]
        public_lines = [{key: row[key] for key in ("numero", "reference_produit", "designation", "promotion", "periode", "taux", "statut")}
                        | {"motif": row["motif"] or None} for row in lines]
        return {
            "empreinte": digest, "empreinte_confirmation": confirmation,
            "total": len(lines), "compteurs": counts,
            "lignes": public_lines, "confirmation_possible": counts["REJETEE"] == 0 and counts["AMBIGUE"] == 0,
            "_lines": lines, "_filename": filename,
        }

    def confirmer(self, org, author, site_ids, data):
        self.promotions._lock(org)
        if not data["confirmer"]:
            raise ValueError("Cochez la confirmation explicite pour lancer l’import.")
        result = self.analyser(org, site_ids, data)
        if result["empreinte_confirmation"] != data["empreinte_attendue"]:
            raise RuntimeError("Le fichier ou le périmètre a changé depuis la prévisualisation. Recommencez l’aperçu.")
        if not result["confirmation_possible"]:
            raise ValueError("Import refusé : corrigez toutes les lignes rejetées ou ambiguës dans le fichier.")

        created = {}
        grouped = {}
        for line in result["_lines"]:
            grouped.setdefault(line["_campaign"]["promotion_code"], []).append(line)
        try:
            scoped_site_ids = self.promotions._sites(org, site_ids)
            for code, campaign_rows in grouped.items():
                campaign = campaign_rows[0]["_campaign"]
                line_values = self.promotions._line_values(org, [
                    {"produit_id": row["_produit_id"], "conditionnement_id": row["_conditionnement_id"]}
                    for row in campaign_rows])
                promotion = Promotion(organisation_id=org, code=code, nom=campaign["promotion_name"],
                    debut=date.fromisoformat(campaign["debut"]),
                    fin=date.fromisoformat(campaign["fin"]) if campaign["fin"] else None,
                    taux=Decimal(campaign["taux"]), active=False)
                timestamp = _now()
                row = PromotionModel(id_promotion=promotion.id_promotion, organisation_id=org,
                    code=promotion.code, nom=promotion.nom, type_avantage="POURCENTAGE", taux=promotion.taux,
                    debut=promotion.debut, fin=promotion.fin, active=False, version=1,
                    cree_par=author, cree_le=timestamp, modifie_par=author, modifie_le=timestamp)
                self.session.add(row); self.session.flush()
                self.promotions._replace_scope(row, scoped_site_ids, line_values)
                self.session.flush()
                version = self.promotions._append_version(row, author)
                self.session.flush()
                self.promotions._append_draft_event(row, version, author, imported=True)
                self.session.flush()
                created[code] = row.id_promotion

            batch = ImportPromotionModel(id_import=uuid4(), organisation_id=org,
                nom_fichier=result["_filename"], format=data["format"], empreinte_fichier=result["empreinte"],
                auteur_id=author, cree_le=_now(), total_lignes=result["total"],
                compteurs={"VALIDEE": result["total"], "REJETEE": 0, "AMBIGUE": 0},
                sites_ids=[str(site_id) for site_id in sorted(site_ids, key=str)])
            self.session.add(batch); self.session.flush()
            for line in result["_lines"]:
                self.session.add(ImportPromotionLineModel(id_ligne=uuid4(), organisation_id=org,
                    import_id=batch.id_import, numero_ligne=line["numero"],
                    promotion_id=created[line["_campaign"]["promotion_code"]],
                    produit_id=line["_produit_id"], conditionnement_id=line["_conditionnement_id"],
                    donnees_source=line["_data"], statut="VALIDEE", motifs=[]))
            self.session.commit()
            return {"reference": "IMPORT-PROMOTIONS", "nom_fichier": batch.nom_fichier,
                    "cree_le": batch.cree_le.isoformat(), "total": batch.total_lignes,
                    "compteurs": batch.compteurs, "promotions_creees": len(created),
                    "empreinte": batch.empreinte_fichier}
        except IntegrityError as exc:
            self.session.rollback()
            raise RuntimeError("Conflit lors de la confirmation : le lot ou un code vient d’être importé. Rechargez le rapport.") from exc
        except Exception:
            self.session.rollback()
            raise

    def lister(self, org, site_id, page=1, page_size=25):
        rows = self.session.scalars(select(ImportPromotionModel).where(
            ImportPromotionModel.organisation_id == org).order_by(
                ImportPromotionModel.cree_le.desc(), ImportPromotionModel.id_import.desc())).all()
        visible = [row for row in rows if str(site_id) in row.sites_ids]
        start = (page - 1) * page_size
        return {"items": [self._summary(row) for row in visible[start:start + page_size]],
                "total": len(visible), "page": page, "page_size": page_size}

    def _summary(self, row):
        site_rows = self.session.scalars(select(SiteModel).where(
            SiteModel.organisation_id == row.organisation_id,
            SiteModel.id_site.in_([UUID(value) for value in row.sites_ids]))).all()
        return {"id_import": sid(row.id_import), "nom_fichier": row.nom_fichier, "format": row.format,
                "cree_le": row.cree_le.isoformat(), "total": row.total_lignes,
                "compteurs": row.compteurs,
                "sites": [f"{site.code} · {site.nom}" for site in sorted(site_rows, key=lambda item: (item.code, item.nom))]}

    def consulter(self, org, site_id, import_id):
        batch = self.session.scalar(select(ImportPromotionModel).where(
            ImportPromotionModel.organisation_id == org, ImportPromotionModel.id_import == import_id))
        if batch is None or str(site_id) not in batch.sites_ids:
            raise LookupError("Rapport d’import introuvable pour ce site.")
        details = self.session.execute(
            select(ImportPromotionLineModel, PromotionModel, ProduitModel, ConditionnementModel)
            .join(PromotionModel, (PromotionModel.id_promotion == ImportPromotionLineModel.promotion_id)
                  & (PromotionModel.organisation_id == org))
            .join(ProduitModel, (ProduitModel.id_produit == ImportPromotionLineModel.produit_id)
                  & (ProduitModel.organisation_id == org))
            .join(ConditionnementModel, (ConditionnementModel.id_conditionnement == ImportPromotionLineModel.conditionnement_id)
                  & (ConditionnementModel.organisation_id == org))
            .where(ImportPromotionLineModel.import_id == batch.id_import,
                   ImportPromotionLineModel.organisation_id == org)
            .order_by(ImportPromotionLineModel.numero_ligne)).all()
        lines = []
        for line, promotion, product, pack in details:
            lines.append({"numero": line.numero_ligne,
                "reference_produit": line.donnees_source.get("product_reference", ""),
                "designation": product.nom, "promotion": promotion.code,
                "periode": f"{promotion.debut.isoformat()} au {promotion.fin.isoformat() if promotion.fin else 'sans fin'}",
                "taux": str(promotion.taux), "conditionnement": pack.libelle,
                "statut": line.statut, "motif": "; ".join(line.motifs) or None})
        return self._summary(batch) | {"lignes": lines}

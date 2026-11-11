"""Versioned P9 promotion approval, policy, and append-only lifecycle."""
from datetime import date, datetime, time, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
import json
from uuid import UUID, uuid4, uuid5
from zoneinfo import ZoneInfo, ZoneInfoNotFoundError

from sqlalchemy import select
from sqlalchemy.exc import IntegrityError

from neosys_pharma.infrastructure.organisation_models import OrganisationModel
from neosys_pharma.infrastructure.promotion_models import (
    PromotionEventModel, PromotionModel, PromotionPolicyVersionModel,
    PromotionSiteModel, PromotionLineModel, PromotionVersionModel,
)

UTC = timezone.utc
NAMESPACE = UUID("48d451e3-8f1b-46cf-a725-b0c3f2c5190a")


def _utc(value):
    if value is None:
        return None
    return value.replace(tzinfo=UTC) if value.tzinfo is None else value.astimezone(UTC)


def _json_hash(value):
    encoded = json.dumps(value, sort_keys=True, ensure_ascii=False, separators=(",", ":"), default=str)
    return sha256(encoded.encode("utf-8")).hexdigest()


def _local_to_utc(value, zone_name, label, optional=False):
    if value in (None, "") and optional:
        return None
    try:
        local = datetime.fromisoformat(str(value))
        zone = ZoneInfo(zone_name)
    except (ValueError, TypeError, ZoneInfoNotFoundError) as exc:
        raise ValueError(f"{label} ou zone horaire invalide.") from exc
    if local.tzinfo is not None:
        raise ValueError(f"{label} doit être une heure locale sans décalage ; la zone sélectionnée fournit le décalage.")
    first = local.replace(tzinfo=zone, fold=0)
    second = local.replace(tzinfo=zone, fold=1)
    roundtrip = first.astimezone(UTC).astimezone(zone).replace(tzinfo=None)
    if roundtrip != local:
        raise ValueError(f"{label} est une heure locale inexistante dans {zone_name}.")
    if first.utcoffset() != second.utcoffset():
        raise ValueError(f"{label} est ambiguë dans {zone_name} ; choisissez une heure non ambiguë.")
    return first.astimezone(UTC)


class PromotionLifecycleService:
    def __init__(self, session):
        self.s = session

    def _lock(self, org):
        row = self.s.scalar(select(OrganisationModel).where(
            OrganisationModel.id_organisation == org
        ).with_for_update())
        if row is None:
            raise LookupError("Organisation introuvable.")

    def _promotion(self, org, promo_id):
        row = self.s.scalar(select(PromotionModel).where(
            PromotionModel.organisation_id == org,
            PromotionModel.id_promotion == promo_id,
        ))
        if row is None:
            raise LookupError("Promotion introuvable dans cette organisation.")
        return row

    def _version(self, org, promo_id, number):
        row = self.s.scalar(select(PromotionVersionModel).where(
            PromotionVersionModel.organisation_id == org,
            PromotionVersionModel.promotion_id == promo_id,
            PromotionVersionModel.version == number,
        ))
        if row is None:
            raise LookupError("Version de promotion introuvable.")
        return row

    def _events(self, org, version_id):
        return self.s.scalars(select(PromotionEventModel).where(
            PromotionEventModel.organisation_id == org,
            PromotionEventModel.version_id == version_id,
        ).order_by(PromotionEventModel.enregistre_le, PromotionEventModel.id)).all()

    def _append_event(self, org, promo_id, version_id, kind, author, key, details, *, effective=None, reason=None):
        if not isinstance(key, UUID):
            key = UUID(str(key))
        previous = self.s.scalar(select(PromotionEventModel).where(
            PromotionEventModel.organisation_id == org,
            PromotionEventModel.cle_idempotence == key,
        ))
        fingerprint = _json_hash({"promotion": str(promo_id), "version": str(version_id) if version_id else None,
                                  "type": kind, "effective": effective.isoformat() if effective else None,
                                  "motif": reason, "donnees": details})
        if previous:
            if previous.empreinte != fingerprint:
                raise RuntimeError("Clé d’idempotence déjà utilisée pour un autre événement.")
            return previous
        event = PromotionEventModel(
            id=uuid4(), organisation_id=org, promotion_id=promo_id, version_id=version_id,
            type_evenement=kind, effective_le=effective, enregistre_le=datetime.now(UTC),
            auteur_id=author, motif=reason, donnees=details,
            cle_idempotence=key, empreinte=fingerprint,
        )
        self.s.add(event)
        self.s.flush()
        return event

    def politique(self, org):
        row = self.s.scalar(select(PromotionPolicyVersionModel).where(
            PromotionPolicyVersionModel.organisation_id == org
        ).order_by(PromotionPolicyVersionModel.revision.desc()).limit(1))
        if row is None:
            return {"configure": False, "revision": None, "plafond_taux": None, "auteur_id": None, "effective_le": None}
        return {"configure": True, "revision": row.revision, "plafond_taux": str(row.plafond_taux),
                "auteur_id": str(row.auteur_id), "effective_le": row.effective_le.isoformat()}

    def configurer_plafond(self, org, author, value, key):
        ceiling = Decimal(str(value))
        if not ceiling.is_finite() or ceiling < 0 or ceiling > 100 or ceiling != ceiling.quantize(Decimal(".0001")):
            raise ValueError("Le plafond doit être compris entre 0 et 100 %, avec au plus quatre décimales.")
        data = {"plafond_taux": str(ceiling)}
        fingerprint = _json_hash(data)
        key = UUID(str(key))
        try:
            self._lock(org)
            existing = self.s.scalar(select(PromotionPolicyVersionModel).where(
                PromotionPolicyVersionModel.organisation_id == org,
                PromotionPolicyVersionModel.cle_idempotence == key,
            ))
            if existing:
                if existing.empreinte != fingerprint:
                    raise RuntimeError("Clé d’idempotence déjà utilisée pour un autre plafond.")
                self.s.commit()
                return self.politique(org)
            latest = self.s.scalar(select(PromotionPolicyVersionModel).where(
                PromotionPolicyVersionModel.organisation_id == org
            ).order_by(PromotionPolicyVersionModel.revision.desc()).limit(1))
            if latest and latest.plafond_taux == ceiling:
                self.s.commit()
                return self.politique(org)
            now = datetime.now(UTC)
            self.s.add(PromotionPolicyVersionModel(
                id=uuid4(), organisation_id=org, revision=(latest.revision + 1 if latest else 1),
                plafond_taux=ceiling, auteur_id=author, effective_le=now, cree_le=now,
                cle_idempotence=key, empreinte=fingerprint,
            ))
            self.s.commit()
            return self.politique(org)
        except Exception:
            self.s.rollback()
            raise

    def _version_state(self, org, version, now=None):
        now = now or datetime.now(UTC)
        events = self._events(org, version.id)
        validations = [event for event in events if event.type_evenement == "VALIDEE"]
        if validations:
            accepted = validations[-1]
            later = [event for event in events if event.enregistre_le >= accepted.enregistre_le]
            if any(event.type_evenement == "ANNULEE" for event in later):
                return "ANNULEE", accepted
            stops = [event for event in later if event.type_evenement == "ARRETEE"]
            if stops and (stops[-1].effective_le is None or _utc(stops[-1].effective_le) <= _utc(now)):
                return "ARRETEE", accepted
            start = accepted.donnees["debut_utc"]
            end = accepted.donnees.get("fin_utc")
            start_dt = datetime.fromisoformat(start)
            end_dt = datetime.fromisoformat(end) if end else None
            if now < start_dt:
                return "PROGRAMMEE", accepted
            if end_dt is not None and now >= end_dt:
                return "EXPIREE", accepted
            return "APPLICABLE", accepted
        baseline = next((event for event in events if event.type_evenement == "BASELINE"), None)
        if baseline:
            return ("HISTORIQUE_ACTIF_INCONNU" if baseline.donnees.get("active_au_cadrage") else "HISTORIQUE_INACTIF_INCONNU"), baseline
        return "BROUILLON", None

    def _candidate_rows(self, org):
        return self.s.scalars(select(PromotionVersionModel).where(
            PromotionVersionModel.organisation_id == org
        ).order_by(PromotionVersionModel.cree_le, PromotionVersionModel.version)).all()

    @staticmethod
    def _targets(snapshot):
        return snapshot.get("sites_ids", []), snapshot.get("lignes", [])

    @staticmethod
    def _targets_overlap(left, right):
        left_sites, left_lines = PromotionLifecycleService._targets(left)
        right_sites, right_lines = PromotionLifecycleService._targets(right)
        if not set(left_sites).intersection(right_sites):
            return False
        return any(
            a.get("produit_id") == b.get("produit_id")
            and (not a.get("conditionnement_id") or not b.get("conditionnement_id")
                 or a.get("conditionnement_id") == b.get("conditionnement_id"))
            for a in left_lines for b in right_lines
        )

    def _conflict(self, org, candidate, candidate_start, candidate_end):
        for other in self._candidate_rows(org):
            if other.id == candidate.id:
                continue
            state, accepted = self._version_state(org, other)
            if accepted is not None and state in {"PROGRAMMEE", "APPLICABLE"}:
                other_start = datetime.fromisoformat(accepted.donnees["debut_utc"])
                other_end = datetime.fromisoformat(accepted.donnees["fin_utc"]) if accepted.donnees.get("fin_utc") else None
                stop = next((e for e in reversed(self._events(org, other.id)) if e.type_evenement == "ARRETEE"), None)
                if stop and stop.effective_le:
                    stop_at = _utc(stop.effective_le)
                    other_end = min(other_end, stop_at) if other_end else stop_at
            elif state == "HISTORIQUE_ACTIF_INCONNU":
                # A legacy active flag has no trustworthy activation instant. Use its
                # inclusive calendar dates as a conservative UTC interval; if a bound
                # is missing, treat that side as open rather than assuming safety.
                start_value = other.snapshot.get("debut")
                end_value = other.snapshot.get("fin")
                other_start = (datetime.combine(date.fromisoformat(start_value), time.min, UTC)
                               if start_value else datetime.min.replace(tzinfo=UTC))
                other_end = (datetime.combine(date.fromisoformat(end_value) + timedelta(days=1), time.min, UTC)
                             if end_value else None)
            else:
                continue
            if (candidate_end is None or other_start < candidate_end) and (other_end is None or candidate_start < other_end):
                if self._targets_overlap(candidate.snapshot, other.snapshot):
                    return other
        return None

    def valider(self, org, author, promotion_id, expected_version, values):
        try:
            self._lock(org)
            version = self._version(org, promotion_id, expected_version)
            zone_name = values["zone_reference"]
            immediate = bool(values.get("effet_immediat"))
            start = datetime.now(UTC) if immediate else _local_to_utc(values["debut_local"], zone_name, "Le début")
            end = _local_to_utc(values.get("fin_local"), zone_name, "La fin", optional=True)
            key = UUID(str(values["cle_idempotence"]))
            replay = self.s.scalar(select(PromotionEventModel).where(
                PromotionEventModel.organisation_id == org,
                PromotionEventModel.cle_idempotence == key,
            ))
            if replay:
                binding = replay.donnees or {}
                if (replay.type_evenement != "VALIDEE" or replay.promotion_id != promotion_id
                        or replay.version_id != version.id
                        or (not immediate and binding.get("debut_utc") != start.isoformat())
                        or bool(binding.get("effet_immediat")) != immediate
                        or binding.get("fin_utc") != (end.isoformat() if end else None)
                        or binding.get("zone_reference") != zone_name):
                    raise RuntimeError("Clé d’idempotence déjà utilisée pour une autre validation.")
                self.s.commit()
                state, _ = self._version_state(org, version)
                return {"promotion_id": str(promotion_id), "version": version.version, "version_id": str(version.id),
                        "statut": state, "debut_utc": binding["debut_utc"], "fin_utc": binding.get("fin_utc"),
                        "zone_reference": zone_name, "plafond_revision": binding["plafond_revision"]}
            promotion = self._promotion(org, promotion_id)
            if promotion.version != expected_version:
                raise RuntimeError("La promotion a changé depuis son affichage. Rechargez avant validation.")
            existing = self.s.scalar(select(PromotionEventModel).where(
                PromotionEventModel.organisation_id == org,
                PromotionEventModel.version_id == version.id,
                PromotionEventModel.type_evenement == "VALIDEE",
            ))
            if existing:
                raise RuntimeError("Cette version est déjà validée ; créez une nouvelle version pour modifier ses paramètres.")
            policy = self.s.scalar(select(PromotionPolicyVersionModel).where(
                PromotionPolicyVersionModel.organisation_id == org
            ).order_by(PromotionPolicyVersionModel.revision.desc()).limit(1))
            if policy is None:
                raise ValueError("Configurez explicitement le plafond promotionnel de l’organisation avant validation.")
            if promotion.taux > policy.plafond_taux:
                raise ValueError(f"Le taux {promotion.taux} % dépasse le plafond courant de {policy.plafond_taux} %.")
            now = datetime.now(UTC)
            if not immediate and start < now:
                raise ValueError("Une promotion ne peut pas être validée rétroactivement.")
            if end is not None and end <= start:
                raise ValueError("La fin doit être strictement postérieure au début (borne exclusive).")
            conflict = self._conflict(org, version, start, end)
            if conflict:
                raise ValueError(f"Une version de la promotion {conflict.promotion_id} chevauche déjà cette portée et cet intervalle.")
            snapshot_binding = {"version_id": str(version.id), "snapshot_hash": version.snapshot_hash,
                                "debut_utc": start.isoformat(), "fin_utc": end.isoformat() if end else None,
                                "zone_reference": zone_name, "effet_immediat": immediate, "plafond_revision": policy.revision,
                                "taux": str(promotion.taux), "sites_ids": version.snapshot.get("sites_ids", []),
                                "lignes": version.snapshot.get("lignes", [])}
            self._append_event(org, promotion_id, version.id, "VALIDEE", author,
                               values["cle_idempotence"], snapshot_binding, effective=start)
            self.s.commit()
            state, _ = self._version_state(org, version)
            return {"promotion_id": str(promotion_id), "version": version.version, "version_id": str(version.id),
                    "statut": state, "debut_utc": start.isoformat(), "fin_utc": end.isoformat() if end else None,
                    "zone_reference": zone_name, "plafond_revision": policy.revision}
        except IntegrityError as exc:
            self.s.rollback()
            raise RuntimeError("Conflit concurrent de validation. Rechargez la promotion et réessayez.") from exc
        except Exception:
            self.s.rollback()
            raise

    def annuler(self, org, author, promotion_id, version_id, reason, key):
        try:
            self._lock(org)
            version = self.s.scalar(select(PromotionVersionModel).where(
                PromotionVersionModel.organisation_id == org,
                PromotionVersionModel.promotion_id == promotion_id,
                PromotionVersionModel.id == version_id,
            ))
            if not version:
                raise LookupError("Version de promotion introuvable.")
            reason = str(reason or "").strip()
            if not reason:
                raise ValueError("Motif d’annulation obligatoire.")
            replay = self.s.scalar(select(PromotionEventModel).where(
                PromotionEventModel.organisation_id == org,
                PromotionEventModel.cle_idempotence == UUID(str(key)),
            ))
            if replay:
                if replay.type_evenement != "ANNULEE" or replay.promotion_id != promotion_id or replay.version_id != version.id or replay.motif != reason:
                    raise RuntimeError("Clé d’idempotence déjà utilisée pour une autre annulation.")
                self.s.commit()
                return {"promotion_id": str(promotion_id), "version": version.version, "statut": "ANNULEE"}
            state, accepted = self._version_state(org, version)
            now = datetime.now(UTC)
            if state != "PROGRAMMEE" or not accepted or now >= datetime.fromisoformat(accepted.donnees["debut_utc"]):
                raise ValueError("Seule une version future avant sa prise d’effet peut être annulée.")
            self._append_event(org, promotion_id, version.id, "ANNULEE", author, key,
                               {"motif": reason}, effective=now, reason=reason)
            self.s.commit()
            return {"promotion_id": str(promotion_id), "version": version.version, "statut": "ANNULEE"}
        except Exception:
            self.s.rollback()
            raise

    def arreter(self, org, author, promotion_id, version_id, reason, key):
        try:
            self._lock(org)
            version = self.s.scalar(select(PromotionVersionModel).where(
                PromotionVersionModel.organisation_id == org,
                PromotionVersionModel.promotion_id == promotion_id,
                PromotionVersionModel.id == version_id,
            ))
            if not version:
                raise LookupError("Version de promotion introuvable.")
            reason = str(reason or "").strip()
            if not reason:
                raise ValueError("Motif d’arrêt obligatoire.")
            replay = self.s.scalar(select(PromotionEventModel).where(
                PromotionEventModel.organisation_id == org,
                PromotionEventModel.cle_idempotence == UUID(str(key)),
            ))
            if replay:
                if replay.type_evenement != "ARRETEE" or replay.promotion_id != promotion_id or replay.version_id != version.id or replay.motif != reason:
                    raise RuntimeError("Clé d’idempotence déjà utilisée pour un autre arrêt.")
                self.s.commit()
                return {"promotion_id": str(promotion_id), "version": version.version, "statut": "ARRETEE",
                        "arret_effectif_utc": replay.effective_le.isoformat() if replay.effective_le else None}
            state, _ = self._version_state(org, version)
            if state != "APPLICABLE":
                raise ValueError("Seule une version actuellement applicable peut être arrêtée.")
            now = datetime.now(UTC)
            self._append_event(org, promotion_id, version.id, "ARRETEE", author, key,
                               {"motif": reason}, effective=now, reason=reason)
            self.s.commit()
            return {"promotion_id": str(promotion_id), "version": version.version, "statut": "ARRETEE", "arret_effectif_utc": now.isoformat()}
        except Exception:
            self.s.rollback()
            raise

    def reprendre(self, org, author, promotion_id, expected_version, reason, key):
        """Create a fresh draft after a stopped version; never reactivate it implicitly."""
        try:
            self._lock(org)
            promotion=self._promotion(org,promotion_id)
            reason=str(reason or "").strip()
            if not reason:raise ValueError("Motif de reprise obligatoire.")
            key=UUID(str(key))
            replay=self.s.scalar(select(PromotionEventModel).where(
                PromotionEventModel.organisation_id==org,
                PromotionEventModel.cle_idempotence==key,
            ))
            if replay:
                if replay.type_evenement!="REPRISE" or replay.promotion_id!=promotion_id or replay.motif!=reason:
                    raise RuntimeError("Clé d’idempotence déjà utilisée pour une autre reprise.")
                result=replay.donnees
                if result.get("version_precedente")!=expected_version:
                    raise RuntimeError("Clé d’idempotence déjà utilisée pour une autre reprise.")
                self.s.commit()
                return {"promotion_id":str(promotion_id),"version":result["nouvelle_version"],
                        "version_id":result["nouvelle_version_id"],"statut":"BROUILLON",
                        "version_precedente":result["version_precedente"]}
            if promotion.version!=expected_version:
                raise RuntimeError("La promotion a changé depuis son affichage. Rechargez avant reprise.")
            previous=self._version(org,promotion_id,expected_version)
            state,_=self._version_state(org,previous)
            if state!="ARRETEE":
                raise ValueError("Seule une version arrêtée peut être reprise; créez une nouvelle version après examen.")
            from neosys_pharma.application.promotions_service import PromotionsService
            service=PromotionsService(self.s)
            promotion.version+=1;promotion.active=False
            promotion.modifie_par=author;promotion.modifie_le=datetime.now(UTC)
            version=service._append_version(promotion,author)
            service._append_draft_event(promotion,version,author)
            details={"version_precedente":previous.version,"version_precedente_id":str(previous.id),
                     "nouvelle_version":version.version,"nouvelle_version_id":str(version.id)}
            self._append_event(org,promotion_id,version.id,"REPRISE",author,key,details,reason=reason)
            self.s.commit()
            return {"promotion_id":str(promotion_id),"version":version.version,
                    "version_id":str(version.id),"statut":"BROUILLON",
                    "version_precedente":previous.version}
        except IntegrityError as exc:
            self.s.rollback()
            raise RuntimeError("Conflit concurrent lors de la reprise. Rechargez la promotion.") from exc
        except Exception:
            self.s.rollback()
            raise

    def activer_versions_echues(self, org):
        """Persist a due activation once when it is first observed by an API/P4 request."""
        try:
            self._lock(org)
            now = datetime.now(UTC)
            for version in self._candidate_rows(org):
                state, accepted = self._version_state(org, version, now)
                if state != "APPLICABLE" or not accepted:
                    continue
                if any(e.type_evenement == "ACTIVEE" for e in self._events(org, version.id)):
                    continue
                start = datetime.fromisoformat(accepted.donnees["debut_utc"])
                key = uuid5(NAMESPACE, f"activation:{version.id}")
                self._append_event(org, version.promotion_id, version.id, "ACTIVEE", None, key,
                                   {"effective_utc": start.isoformat(), "observe_utc": now.isoformat()}, effective=start)
            self.s.commit()
        except Exception:
            self.s.rollback()
            raise

    def depassements(self, org):
        policy = self.s.scalar(select(PromotionPolicyVersionModel).where(
            PromotionPolicyVersionModel.organisation_id == org
        ).order_by(PromotionPolicyVersionModel.revision.desc()).limit(1))
        if policy is None:
            return {"configure": False, "items": []}
        items = []
        for version in self._candidate_rows(org):
            state, _ = self._version_state(org, version)
            rate = Decimal(str(version.snapshot.get("taux", "0")))
            if state in {"PROGRAMMEE", "APPLICABLE", "EXPIREE", "ARRETEE"} and rate > policy.plafond_taux:
                items.append({"promotion_id": str(version.promotion_id), "version": version.version,
                              "version_id": str(version.id), "taux": str(rate), "plafond_courant": str(policy.plafond_taux),
                              "statut": state, "snapshot_hash": version.snapshot_hash})
        return {"configure": True, "revision": policy.revision, "items": items}

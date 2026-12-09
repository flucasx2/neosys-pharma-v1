"""Use cases P1 : règles pures déléguées au domaine, transaction DB coordonnée."""
from datetime import date, datetime, timedelta, timezone
from decimal import Decimal
from hashlib import sha256
import json
from uuid import UUID, uuid4, uuid5
from urllib.error import URLError
from urllib.request import Request, urlopen
from zoneinfo import ZoneInfo

from sqlalchemy import bindparam, inspect, select, text, Uuid
from sqlalchemy.orm import Session

from neosys_pharma.domain.monnaie import (
    DEVISES_INITIALES, ErreurMonetaire, FinaliteConversion, Montant, NatureTaux,
    TauxChange, convertir, decimal_exact, normaliser_devise,
)
from neosys_pharma.infrastructure.monnaie_models import (
    DeviseModel, OrganisationMonnaieModel, SnapshotConversionModel, TauxChangeModel,
)

RATE_IDEMPOTENCY_NAMESPACE = UUID("d898315a-46be-4d0f-9a66-5bc8fcb52db7")
TIMEZONE_METIER = ZoneInfo("Africa/Libreville")
LEGACY_XAF_MONETARY_TABLES = (
    "catalogue_conseils_tarifs", "caisse_allocations_reglements_groupes", "caisse_confirmations",
    "caisse_encaissements", "caisse_encaissements_groupes", "caisse_encaissements_groupes_ventes",
    "caisse_mouvements", "caisse_mouvements_groupes", "caisse_reglements", "caisse_reglements_groupes",
    "finance_mouvements", "finance_remboursements", "finance_transferts", "fidelite_baremes",
    "p6_commandes_fournisseur", "p6_lignes_commande_fournisseur", "proforma_demandes_remise",
    "tarification_categories", "tarification_produits", "tarification_references", "tarification_sites",
    "tarifs_fournisseur", "tiers_payant_calculs_etapes", "tiers_payant_calculs_lignes",
    "tiers_payant_calculs_parts", "tiers_payant_calculs_vente", "tiers_payant_compensations_creances",
    "tiers_payant_creances", "tiers_payant_documents_emis", "tiers_payant_lignes_documents_emis",
    "tiers_payant_realisations", "tiers_payant_regroupements_documents", "vente_demandes_remise",
    "vente_lignes_retour", "vente_plafonds_remise", "vente_retours",
)


def _provider_idempotency(organisation_id: UUID, source: str, cible: str, provider: str,
                          date_valeur: date, jour_acquisition: date) -> UUID:
    key = f"{organisation_id}:{source}:{cible}:{provider}:{date_valeur}:{jour_acquisition}"
    return uuid5(RATE_IDEMPOTENCY_NAMESPACE, key)


class FournisseurTaux:
    """Port d'acquisition: les tests substituent un faux fournisseur."""
    code = ""

    def recuperer(self, source: str, cible: str, timeout: float = 4.0) -> tuple[Decimal, date]:
        raise NotImplementedError


class FrankfurterIndicatif(FournisseurTaux):
    code = "FRANKFURTER_BLEND_INDICATIF"

    def recuperer(self, source: str, cible: str, timeout: float = 4.0) -> tuple[Decimal, date]:
        source, cible = normaliser_devise(source), normaliser_devise(cible)
        request = Request(f"https://api.frankfurter.dev/v2/rate/{source}/{cible}", headers={"Accept": "application/json", "User-Agent": "NeoSysPharma/1.0"})
        try:
            with urlopen(request, timeout=timeout) as response:
                import json as json_module
                payload = json_module.loads(response.read(32_768))
            return decimal_exact(str(payload["rate"])), date.fromisoformat(payload["date"])
        except (URLError, TimeoutError, KeyError, ValueError, TypeError) as exc:
            raise ErreurMonetaire("Fournisseur indicatif indisponible ou réponse invalide; les taux en cache restent conservés.") from exc

    def recuperer_tous(self, source: str, cibles: list[str], timeout: float = 6.0) -> list[tuple[str, Decimal, date]]:
        source = normaliser_devise(source)
        targets = sorted({normaliser_devise(c) for c in cibles if normaliser_devise(c) != source})
        if not targets:
            return []
        from urllib.parse import urlencode
        query = urlencode({"base": source, "quotes": ",".join(targets)})
        request = Request(f"https://api.frankfurter.dev/v2/rates?{query}", headers={"Accept": "application/json", "User-Agent": "NeoSysPharma/1.0"})
        try:
            with urlopen(request, timeout=timeout) as response:
                payload = json.loads(response.read(65_536))
            result = [(normaliser_devise(row["quote"]), decimal_exact(str(row["rate"])), date.fromisoformat(row["date"])) for row in payload]
            if {target for target, _, _ in result} != set(targets):
                raise ValueError("provider omitted requested quote")
            return result
        except (URLError, TimeoutError, KeyError, ValueError, TypeError) as exc:
            raise ErreurMonetaire("Fournisseur indicatif indisponible ou réponse incomplète; le cache est conservé.") from exc


class MonnaieService:
    def __init__(self, session: Session, fournisseur: FournisseurTaux | None = None):
        self.session = session
        # Network access is opt-in and is never constructed by a monetary use case.
        self.fournisseur = fournisseur

    def _has_legacy_xaf_activity(self, organisation_id: UUID) -> bool:
        """Recognize persisted monetary records from modules that still store XAF."""
        # Inspect through the current session connection. Opening an Engine
        # connection here can roll back an in-flight SQLite transaction when
        # the pool reuses its single in-memory connection.
        inspector = inspect(self.session.connection())
        existing = set(inspector.get_table_names())
        for name in LEGACY_XAF_MONETARY_TABLES:
            if name not in existing:
                continue
            columns = {column["name"] for column in inspector.get_columns(name)}
            if "organisation_id" not in columns:
                continue
            statement = text(f'SELECT 1 FROM "{name}" WHERE "organisation_id" = :org LIMIT 1')
            statement = statement.bindparams(bindparam("org", type_=Uuid(as_uuid=True)))
            if self.session.execute(statement, {"org": organisation_id}).first():
                return True
        return False

    @staticmethod
    def cataloguer_devises(session: Session) -> list[dict]:
        return [dict(code=row.code, code_numerique=row.code_numerique, nom=row.nom, unites_mineures=row.unites_mineures)
                for row in session.scalars(select(DeviseModel).where(DeviseModel.active.is_(True)).order_by(DeviseModel.code))]

    def configuration(self, organisation_id: UUID) -> OrganisationMonnaieModel | None:
        return self.session.get(OrganisationMonnaieModel, organisation_id)

    def configurer(self, organisation_id: UUID, pays: str, devise: str, validite_heures: int = 72) -> OrganisationMonnaieModel:
        pays = pays.strip().upper()
        devise = normaliser_devise(devise)
        if isinstance(validite_heures, bool) or not 1 <= validite_heures <= 168:
            raise ErreurMonetaire("La validité du taux indicatif doit être comprise entre 1 et 168 heures.")
        if len(pays) != 2 or not pays.isascii() or not pays.isalpha():
            raise ErreurMonetaire("Le pays doit être un code ISO 3166-1 alpha-2.")
        row = self.session.scalar(select(OrganisationMonnaieModel).where(OrganisationMonnaieModel.organisation_id == organisation_id).with_for_update())
        historique_xaf = self._has_legacy_xaf_activity(organisation_id)
        now = datetime.now(timezone.utc)
        if historique_xaf:
            if devise != "XAF":
                raise ErreurMonetaire("Des opérations monétaires historiques en XAF imposent la devise de référence XAF.")
            if row is not None and row.verrouillee_le is not None:
                if row.devise_reference != "XAF":
                    raise ErreurMonetaire("La configuration verrouillée est incompatible avec des opérations historiques en XAF; revue humaine requise.")
                if row.pays_iso != pays:
                    raise ErreurMonetaire("La configuration monétaire est verrouillée après la première opération.")
            if row is None:
                row = OrganisationMonnaieModel(organisation_id=organisation_id, pays_iso=pays, devise_reference="XAF",
                    validite_taux_indicatif_heures=validite_heures, verrouillee_le=now, modifiee_le=now)
                self.session.add(row)
            else:
                row.pays_iso, row.devise_reference = pays, "XAF"
                row.validite_taux_indicatif_heures = validite_heures
                row.verrouillee_le = row.verrouillee_le or now
                row.modifiee_le = now
            self.session.flush()
            return row
        if row is None:
            row = OrganisationMonnaieModel(organisation_id=organisation_id, pays_iso=pays, devise_reference=devise,
                                            validite_taux_indicatif_heures=validite_heures,
                                            verrouillee_le=None, modifiee_le=now)
            self.session.add(row)
        elif row.verrouillee_le is not None and (row.pays_iso != pays or row.devise_reference != devise):
            raise ErreurMonetaire("La configuration monétaire est verrouillée après la première opération.")
        else:
            row.pays_iso, row.devise_reference = pays, devise
            row.validite_taux_indicatif_heures = validite_heures
            row.modifiee_le = now
        self.session.flush()
        return row

    def taux(self, organisation_id: UUID) -> list[TauxChangeModel]:
        return list(self.session.scalars(select(TauxChangeModel).where(TauxChangeModel.organisation_id == organisation_id)
                                         .order_by(TauxChangeModel.date_valeur.desc(), TauxChangeModel.acquis_le.desc())))

    def saisir_taux_manuel(self, organisation_id: UUID, auteur_id: UUID, source: str, cible: str,
                           valeur: Decimal | str, date_valeur: date, valide_jusqua: datetime,
                           justification: str, cle: UUID) -> TauxChangeModel:
        source, cible = normaliser_devise(source), normaliser_devise(cible)
        if date_valeur > datetime.now(TIMEZONE_METIER).date():
            raise ErreurMonetaire("La date de valeur du taux manuel ne peut pas être future.")
        config = self.session.scalar(select(OrganisationMonnaieModel).where(
            OrganisationMonnaieModel.organisation_id == organisation_id).with_for_update())
        if config is None:
            raise ErreurMonetaire("La devise de référence doit être configurée avant la saisie d'un taux.")
        value = decimal_exact(valeur)
        fingerprint = sha256(json.dumps([source, cible, str(value), date_valeur.isoformat(),
            valide_jusqua.isoformat(), justification.strip(), str(auteur_id)], separators=(",", ":")).encode()).hexdigest()
        existing = self.session.scalar(select(TauxChangeModel).where(
            TauxChangeModel.organisation_id == organisation_id,
            TauxChangeModel.cle_idempotence == cle))
        if existing:
            if existing.empreinte != fingerprint:
                raise ErreurMonetaire("Clé d'idempotence déjà utilisée avec un contenu différent.")
            return existing
        now = datetime.now(timezone.utc)
        taux = TauxChange(source, cible, value, "SAISIE_MANUELLE:" + justification[:80],
                          date_valeur, now, NatureTaux.BANCAIRE_REEL, valide_jusqua, justification)
        row = TauxChangeModel(id=uuid4(), organisation_id=organisation_id, devise_source=source, devise_cible=cible,
                              taux=taux.valeur, source=taux.source, date_valeur=date_valeur, acquis_le=now,
                              valide_jusqua=valide_jusqua, nature=taux.nature.value, auteur_id=auteur_id,
                              justification=justification.strip(), cle_idempotence=cle,
                              empreinte=fingerprint)
        if not row.justification:
            raise ErreurMonetaire("Une justification est obligatoire pour un taux manuel.")
        self.session.add(row)
        self.session.flush()
        return row

    def enregistrer_taux_indicatif(self, organisation_id: UUID, source: str, cible: str,
                                   valeur: Decimal | str, date_valeur: date,
                                   fournisseur: str, acquis_le: datetime | None = None) -> TauxChangeModel:
        """Persist a provider result; acquisition must happen before this transaction."""
        source, cible = normaliser_devise(source), normaliser_devise(cible)
        config = self.session.scalar(select(OrganisationMonnaieModel).where(
            OrganisationMonnaieModel.organisation_id == organisation_id).with_for_update())
        if config is None:
            raise ErreurMonetaire("La configuration monétaire doit être créée avant l'acquisition d'un taux.")
        now = (acquis_le or datetime.now(timezone.utc)).astimezone(timezone.utc)
        candidate = TauxChange(source, cible, decimal_exact(valeur), fournisseur, date_valeur, now,
                               NatureTaux.INDICATIF,
                               now + timedelta(hours=config.validite_taux_indicatif_heures))
        key = _provider_idempotency(organisation_id, source, cible, candidate.source, date_valeur, now.date())
        fingerprint = sha256(json.dumps([source, cible, str(candidate.valeur), date_valeur.isoformat()], separators=(",", ":")).encode()).hexdigest()
        existing = self.session.scalar(select(TauxChangeModel).where(
            TauxChangeModel.organisation_id == organisation_id,
            TauxChangeModel.cle_idempotence == key,
        ))
        if existing:
            return existing
        row = TauxChangeModel(id=uuid4(), organisation_id=organisation_id,
                              devise_source=candidate.devise_source, devise_cible=candidate.devise_cible,
                              taux=candidate.valeur, source=candidate.source, date_valeur=candidate.date_valeur,
                              acquis_le=now, valide_jusqua=candidate.valide_jusqua,
                              nature=candidate.nature.value, auteur_id=None, justification=None,
                              cle_idempotence=key, empreinte=fingerprint)
        self.session.add(row)
        self.session.flush()
        return row

    def enregistrer_paires_indicatives(self, organisation_id: UUID,
                                       donnees: list[tuple[str, str, Decimal, date]],
                                       fournisseur: str,
                                       acquis_le: datetime | None = None) -> int:
        """Persist acquired indicative pairs without performing network I/O."""
        config = self.session.scalar(select(OrganisationMonnaieModel).where(
            OrganisationMonnaieModel.organisation_id == organisation_id).with_for_update())
        if config is None:
            return 0
        now = (acquis_le or datetime.now(timezone.utc)).astimezone(timezone.utc)
        created = 0
        for source, target, value, value_date in donnees:
            candidate = TauxChange(source, target, value, fournisseur, value_date, now,
                                   NatureTaux.INDICATIF,
                                   now + timedelta(hours=config.validite_taux_indicatif_heures))
            key = _provider_idempotency(organisation_id, source, target, candidate.source, value_date, now.date())
            fingerprint = sha256(json.dumps([source, target, str(candidate.valeur), value_date.isoformat()], separators=(",", ":")).encode()).hexdigest()
            existing = self.session.scalar(select(TauxChangeModel.id).where(
                TauxChangeModel.organisation_id == organisation_id,
                TauxChangeModel.cle_idempotence == key))
            if existing:
                continue
            self.session.add(TauxChangeModel(id=uuid4(), organisation_id=organisation_id,
                devise_source=source, devise_cible=target, taux=candidate.valeur,
                source=candidate.source, date_valeur=value_date, acquis_le=now,
                valide_jusqua=candidate.valide_jusqua, nature=candidate.nature.value,
                auteur_id=None, justification=None, cle_idempotence=key, empreinte=fingerprint))
            created += 1
        self.session.flush()
        return created

    def convertir(self, organisation_id: UUID, auteur_id: UUID, montant: Decimal | str | int,
                  source: str, cible: str, finalite: FinaliteConversion, cle: UUID) -> SnapshotConversionModel:
        value = decimal_exact(montant)
        source, cible = normaliser_devise(source), normaliser_devise(cible)
        fingerprint = sha256(json.dumps([str(value), source, cible, finalite.value, str(auteur_id)], separators=(",", ":")).encode()).hexdigest()
        now = datetime.now(timezone.utc)
        operation_date = now.date()
        required = NatureTaux.INDICATIF if finalite == FinaliteConversion.ESTIMATION else NatureTaux.BANCAIRE_REEL
        config = self.session.scalar(select(OrganisationMonnaieModel).where(
            OrganisationMonnaieModel.organisation_id == organisation_id).with_for_update())
        if config is None:
            raise ErreurMonetaire("La devise de référence doit être configurée explicitement.")
        if self._has_legacy_xaf_activity(organisation_id) and config.devise_reference != "XAF":
            raise ErreurMonetaire("La conversion est bloquée : l'organisation contient des opérations historiques en XAF.")
        # The organization row serializes identical idempotency keys. Re-read
        # after acquiring it so a concurrent winner is returned, not duplicated.
        existing = self.session.scalar(select(SnapshotConversionModel).where(
            SnapshotConversionModel.organisation_id == organisation_id,
            SnapshotConversionModel.cle_idempotence == cle))
        if existing:
            if existing.empreinte != fingerprint:
                raise ErreurMonetaire("Clé d'idempotence déjà utilisée avec un contenu différent.")
            return existing
        rate_row = None
        if source != cible:
            rate_row = self.session.scalar(select(TauxChangeModel).where(
                TauxChangeModel.organisation_id == organisation_id,
                TauxChangeModel.devise_source == source, TauxChangeModel.devise_cible == cible,
                TauxChangeModel.nature == required.value, TauxChangeModel.date_valeur <= operation_date,
                TauxChangeModel.valide_jusqua >= now).order_by(TauxChangeModel.date_valeur.desc(), TauxChangeModel.acquis_le.desc()).limit(1))
        domain_rate = None if rate_row is None else TauxChange(
            rate_row.devise_source, rate_row.devise_cible, rate_row.taux, rate_row.source,
            rate_row.date_valeur, rate_row.acquis_le, NatureTaux(rate_row.nature), rate_row.valide_jusqua,
            rate_row.justification)
        if (domain_rate is not None and required == NatureTaux.INDICATIF
                and domain_rate.acquis_le + timedelta(hours=config.validite_taux_indicatif_heures) < now):
            rate_row, domain_rate = None, None
        snapshot = convertir(Montant(value, source), cible, domain_rate, now, operation_date, required)
        if config.verrouillee_le is None:
            config.verrouillee_le = now
        row = SnapshotConversionModel(id=uuid4(), organisation_id=organisation_id, auteur_id=auteur_id,
            cle_idempotence=cle, empreinte=fingerprint, devise_source=source, devise_cible=cible,
            montant_original=snapshot.montant_original.valeur, taux=snapshot.taux,
            montant_converti=snapshot.montant_converti.valeur, residu_arrondi=snapshot.residu_arrondi,
            version_arrondi=snapshot.version_arrondi, taux_id=rate_row.id if rate_row else None,
            nature=snapshot.nature.value, finalite=finalite.value, source_taux=snapshot.source_taux, date_valeur=snapshot.date_valeur,
            acquis_le=snapshot.acquis_le, cree_le=now)
        self.session.add(row)
        self.session.flush()
        return row

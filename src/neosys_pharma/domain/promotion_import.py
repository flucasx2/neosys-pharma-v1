"""Lecture stricte des fichiers d'import promotionnel P9."""
import base64
import csv
from datetime import date, datetime
from decimal import Decimal, InvalidOperation
import hashlib
import io
import zipfile
from uuid import UUID

from defusedxml.common import DefusedXmlException
from xml.etree.ElementTree import ParseError

from neosys_pharma.domain.promotions import Promotion

HEADERS = (
    "code_promotion", "nom_promotion", "type_reference", "reference_produit",
    "code_conditionnement", "date_debut", "date_fin", "taux_reduction",
)
FIELDS = dict(zip(HEADERS, (
    "promotion_code", "promotion_name", "product_reference_type", "product_reference",
    "conditionnement_code", "debut", "fin", "taux",
)))
REFERENCE_TYPES = {"CIP7", "CIP13", "EAN", "GTIN", "HISTORIQUE"}
MAX_BYTES = 4_000_000
MAX_ROWS = 5_000


def _text(value, field, limit):
    if not isinstance(value, str) or not value.strip() or len(value.strip()) > limit or any(ord(char) < 32 for char in value):
        raise ValueError(f"{field} : texte non vide requis (identifiants et zéros initiaux conservés en texte).")
    return value.strip()


def _date(value, field, *, optional=False):
    if value in (None, ""):
        if optional:
            return None
        raise ValueError(f"{field} : date AAAA-MM-JJ requise.")
    try:
        if isinstance(value, datetime):
            return value.date()
        if isinstance(value, date):
            return value
        if not isinstance(value, str):
            raise ValueError
        return date.fromisoformat(value.strip())
    except (ValueError, TypeError):
        raise ValueError(f"{field} : date AAAA-MM-JJ invalide.") from None


def _rows_csv(raw):
    try:
        content = raw.decode("utf-8-sig")
    except UnicodeDecodeError as exc:
        raise ValueError("Le CSV doit être encodé en UTF-8.") from exc
    first_line = content.partition("\n")[0]
    delimiter = ";" if first_line.count(";") >= first_line.count(",") else ","
    return csv.reader(io.StringIO(content, newline=""), delimiter=delimiter, strict=True)


def _rows_xlsx(raw, sheet_name):
    try:
        with zipfile.ZipFile(io.BytesIO(raw)) as archive:
            entries = archive.infolist()
            if len(entries) > 2_000 or sum(entry.file_size for entry in entries) > 32_000_000 or any(entry.flag_bits & 1 for entry in entries):
                raise ValueError("Classeur trop volumineux ou chiffré.")
        from openpyxl import load_workbook
        workbook = load_workbook(io.BytesIO(raw), read_only=True, data_only=False, keep_links=False)
    except (zipfile.BadZipFile, KeyError, OSError, ParseError, DefusedXmlException) as exc:
        raise ValueError("Classeur XLSX invalide.") from exc

    def iterate():
        try:
            if sheet_name:
                if sheet_name not in workbook.sheetnames:
                    raise ValueError("Feuille Excel introuvable.")
                sheet = workbook[sheet_name]
            elif len(workbook.sheetnames) == 1:
                sheet = workbook.active
            else:
                raise ValueError("Choisissez explicitement la feuille Excel à importer.")
            sheet.reset_dimensions()
            for row in sheet.iter_rows(max_col=len(HEADERS)):
                if any(cell.data_type == "f" for cell in row):
                    raise ValueError("Les formules Excel sont interdites ; utilisez des valeurs vérifiées.")
                yield [cell.value for cell in row]
        finally:
            workbook.close()
    return iterate()


def lire_import(contenu_base64, format_fichier, feuille=None):
    try:
        raw = base64.b64decode(contenu_base64, validate=True)
    except (ValueError, TypeError) as exc:
        raise ValueError("Le contenu du fichier est invalide.") from exc
    if not raw or len(raw) > MAX_BYTES:
        raise ValueError("Fichier vide ou supérieur à 4 Mo.")
    if format_fichier == "CSV":
        values = _rows_csv(raw)
    elif format_fichier == "XLSX":
        values = _rows_xlsx(raw, feuille)
    else:
        raise ValueError("Format CSV ou XLSX requis.")
    try:
        header = next(values, None)
        if header is None:
            raise ValueError("Le fichier doit contenir une ligne d'en-tête.")
        while header and header[-1] is None:
            header.pop()
        if (len(header) != len(HEADERS) or len(set(header)) != len(header)
                or set(header) != set(HEADERS)):
            raise ValueError("En-têtes requis : " + ", ".join(HEADERS) + ". Téléchargez le modèle P9.")
        results = []
        for number, cells in enumerate(values, 2):
            if all(value is None or value == "" for value in cells):
                continue
            if len(results) >= MAX_ROWS:
                raise ValueError("Au plus 5 000 lignes par fichier ; scindez le lot.")
            errors = []
            if len(cells) != len(HEADERS):
                errors.append("Le nombre de champs ne correspond pas à l'en-tête.")
            raw_row = {FIELDS[key]: value for key, value in zip(HEADERS, cells)}
            data = {}
            for field, limit in (("promotion_code", 80), ("promotion_name", 200),
                                 ("product_reference_type", 20), ("product_reference", 200),
                                 ("conditionnement_code", 80)):
                try:
                    value = _text(raw_row.get(field), field, limit)
                    if field == "product_reference_type":
                        value = value.upper()
                        if value not in REFERENCE_TYPES:
                            raise ValueError("Type de référence inconnu ; choisissez CIP7, CIP13, EAN, GTIN ou HISTORIQUE.")
                    data[field] = value
                except ValueError as exc:
                    errors.append(str(exc))
                    data[field] = ""
            try:
                data["debut"] = _date(raw_row.get("debut"), "Début").isoformat()
            except ValueError as exc:
                errors.append(str(exc)); data["debut"] = None
            try:
                end = _date(raw_row.get("fin"), "Fin", optional=True)
                data["fin"] = end.isoformat() if end else None
            except ValueError as exc:
                errors.append(str(exc)); data["fin"] = None
            try:
                rate_text = str(raw_row.get("taux", "")).strip().replace(",", ".")
                if not rate_text:
                    raise InvalidOperation
                rate = Decimal(rate_text)
                if not rate.is_finite():
                    raise InvalidOperation
                data["taux"] = str(rate)
                Promotion(organisation_id=UUID(int=0), code=data["promotion_code"],
                          nom=data["promotion_name"], debut=date.fromisoformat(data["debut"]) if data["debut"] else date.min,
                          fin=date.fromisoformat(data["fin"]) if data["fin"] else None, taux=rate)
            except (ValueError, InvalidOperation, TypeError) as exc:
                message = str(exc) or "Taux invalide : valeur numérique finie entre 0 et 100, quatre décimales au plus."
                errors.append(message); data["taux"] = str(raw_row.get("taux", ""))
            results.append({"numero": number, "donnees": data, "erreurs": errors})
        if not results:
            raise ValueError("Le fichier ne contient aucune ligne de promotion.")
        return hashlib.sha256(raw).hexdigest(), results
    except (csv.Error, ParseError, DefusedXmlException, zipfile.BadZipFile) as exc:
        raise ValueError("La structure du fichier est invalide.") from exc
    finally:
        close = getattr(values, "close", None)
        if close:
            close()

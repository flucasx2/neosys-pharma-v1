"""Receipt-side accounting for accepted L10 supplier allocations."""
from __future__ import annotations

from datetime import datetime, timezone

from sqlalchemy import select

from neosys_pharma.infrastructure.approvisionnement_models import AllocationBesoinModel


class L10AllocationError(ValueError):
    def __init__(self, code: str, message: str):
        super().__init__(message)
        self.code = code


def enregistrer_reception_l10(session, organisation_id, p6_line, reception_line) -> None:
    """Record accepted P7 command quantities on their L10 allocation.

    The caller owns the transaction. This function deliberately never commits:
    its row lock and counters therefore commit or roll back with P3 movements.
    Legacy P6 lines without L10 provenance are unchanged.
    """
    decision_line_id = getattr(p6_line, "source_decision_line_id", None)
    if decision_line_id is None:
        return
    allocation = session.scalar(select(AllocationBesoinModel).where(
        AllocationBesoinModel.organisation_id == organisation_id,
        AllocationBesoinModel.decision_line_id == decision_line_id,
    ).with_for_update())
    if allocation is None:
        raise L10AllocationError("ALLOCATION_L10_INTROUVABLE", "L'allocation de la décision fournisseur est introuvable.")
    paid = allocation.quantite_payante_recue + reception_line.acceptee_payante
    free = allocation.quantite_gratuite_recue + reception_line.acceptee_gratuite
    if (paid + allocation.quantite_payante_liberee > allocation.quantite_payante_allouee or
            free + allocation.quantite_gratuite_liberee > allocation.quantite_gratuite_allouee):
        raise L10AllocationError("ALLOCATION_L10_DEPASSEE", "La réception dépasse les quantités réservées par la décision fournisseur.")
    allocation.quantite_payante_recue = paid
    allocation.quantite_gratuite_recue = free
    if (paid + allocation.quantite_payante_liberee == allocation.quantite_payante_allouee and
            free + allocation.quantite_gratuite_liberee == allocation.quantite_gratuite_allouee):
        allocation.statut = "CLOTUREE"
    else:
        allocation.statut = "TRANSMISE"
    allocation.revision += 1
    allocation.modifie_le = datetime.now(timezone.utc)

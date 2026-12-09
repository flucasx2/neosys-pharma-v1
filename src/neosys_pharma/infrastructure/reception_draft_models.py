"""Draft-only lot allocations; materialized as P3 stock movements at confirmation."""
from uuid import UUID, uuid4

from sqlalchemy import BigInteger, CheckConstraint, Date, ForeignKey, ForeignKeyConstraint, JSON, String, Uuid, Index
from sqlalchemy.orm import Mapped, mapped_column

from neosys_pharma.infrastructure.database import Base


class LotBrouillonReceptionModel(Base):
    __tablename__ = "p7_lots_brouillon_reception"
    __table_args__ = (
        ForeignKeyConstraint(["ligne_reception_id", "organisation_id", "bon_id"],
                             ["p7_lignes_bon_reception.id_ligne_reception", "p7_lignes_bon_reception.organisation_id", "p7_lignes_bon_reception.bon_id"], name="fk_p7_lot_brouillon_ligne_bon"),
        ForeignKeyConstraint(["bon_id", "organisation_id", "site_id"],
                             ["p7_bons_reception.id_bon", "p7_bons_reception.organisation_id", "p7_bons_reception.site_id"], name="fk_p7_lot_brouillon_bon_site"),
        ForeignKeyConstraint(["emplacement_id", "site_id"], ["emplacements.id_emplacement", "emplacements.site_id"], name="fk_p7_lot_brouillon_emplacement_site"),
        ForeignKeyConstraint(["conditionnement_id", "organisation_id"], ["catalogue_conditionnements.id_conditionnement", "catalogue_conditionnements.organisation_id"], name="fk_p7_lot_brouillon_pack_org"),
        CheckConstraint("quantite_stock > 0", name="ck_p7_lot_brouillon_qte_positive"),
        CheckConstraint("facteur_numerateur > 0 AND facteur_denominateur > 0", name="ck_p7_lot_brouillon_facteur_positif"),
        CheckConstraint("(quantite_payante_commande IS NULL AND quantite_gratuite_commande IS NULL AND quantite_payante_stock IS NULL AND quantite_gratuite_stock IS NULL) OR (quantite_payante_commande IS NOT NULL AND quantite_gratuite_commande IS NOT NULL AND quantite_payante_stock IS NOT NULL AND quantite_gratuite_stock IS NOT NULL AND quantite_payante_commande >= 0 AND quantite_gratuite_commande >= 0 AND quantite_payante_stock >= 0 AND quantite_gratuite_stock >= 0 AND quantite_payante_commande + quantite_gratuite_commande > 0 AND quantite_payante_stock + quantite_gratuite_stock = quantite_stock AND CAST(quantite_payante_stock AS NUMERIC) * facteur_denominateur = CAST(quantite_payante_commande AS NUMERIC) * facteur_numerateur AND CAST(quantite_gratuite_stock AS NUMERIC) * facteur_denominateur = CAST(quantite_gratuite_commande AS NUMERIC) * facteur_numerateur)", name="ck_p7_lot_brouillon_ventilation"),
        Index("ix_p7_lot_brouillon_bon_ligne", "organisation_id", "bon_id", "ligne_reception_id"),
    )
    id_allocation: Mapped[UUID] = mapped_column(Uuid, primary_key=True, default=uuid4)
    organisation_id: Mapped[UUID] = mapped_column(ForeignKey("organisations.id_organisation"), nullable=False, index=True)
    ligne_reception_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    bon_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    site_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    conditionnement_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    emplacement_id: Mapped[UUID] = mapped_column(Uuid, nullable=False, index=True)
    numero: Mapped[str | None] = mapped_column(String(100))
    quantite_stock: Mapped[int] = mapped_column(BigInteger, nullable=False)
    quantite_payante_commande: Mapped[int | None] = mapped_column(BigInteger)
    quantite_gratuite_commande: Mapped[int | None] = mapped_column(BigInteger)
    quantite_payante_stock: Mapped[int | None] = mapped_column(BigInteger)
    quantite_gratuite_stock: Mapped[int | None] = mapped_column(BigInteger)
    unite_stock: Mapped[str] = mapped_column(String(40), nullable=False)
    facteur_numerateur: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1, server_default="1")
    facteur_denominateur: Mapped[int] = mapped_column(BigInteger, nullable=False, default=1, server_default="1")
    peremption: Mapped[object | None] = mapped_column(Date)
    provenance: Mapped[dict] = mapped_column(JSON, nullable=False, default=dict, server_default="{}")

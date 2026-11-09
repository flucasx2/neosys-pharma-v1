# NeoSys Pharma — Manuel opérateur P9 (V1)

**Statut :** guide pour revue technique; recette humaine non exécutée.
**Révision :** 7 novembre 2026.

## Promotions

1. Vérifier que les produits et conditionnements existent, sont actifs et autorisent les promotions dans P2.
2. Créer la promotion avec un code unique, un libellé, un taux, les sites et les cibles produit-conditionnement. La création enregistre un brouillon.
3. Pour un fichier, télécharger le modèle CSV ou XLSX, le remplir, charger le fichier, contrôler chaque ligne, puis cocher la confirmation explicite. Un import confirmé crée des brouillons et un rapport traçable; il ne les active pas.
4. Un administrateur habilité configure le plafond de l’organisation avant validation. Une importation au-dessus du plafond courant est refusée. Une baisse de plafond n’annule pas les promotions déjà validées; consulter la liste des dépassements.
5. Choisir une zone horaire de référence. Pour une campagne programmée, saisir le début et éventuellement la fin locale. La fin est exclusive. Une heure locale ambiguë/inexistante est refusée. Pour un effet immédiat, utiliser l’action dédiée et confirmer le moment serveur affiché.
6. Valider explicitement la version. Une modification commerciale après validation doit être préparée en nouvelle version. Une correction du nom ou de la description seule est historisée comme éditoriale.
7. Une version programmée peut être annulée avant son début. Une version applicable peut être arrêtée avec un motif. Une version arrêtée ne se rouvre pas; « reprendre » crée un nouveau brouillon à examiner puis valider.
8. La prévisualisation n’altère pas une vente. À la confirmation P4, l’applicabilité et le tarif P2 sont réévalués et le résultat est figé dans la ligne de vente.

## Paquetages et assemblage

1. En P2, créer le paquetage comme produit distinct avec son prix, ses taxes, son conditionnement et ses règles de lot/péremption. Le prix n’est pas calculé depuis les composants.
2. Définir une composition versionnée et l’activer. Une version précédente reste consultable.
3. L’opérateur ayant les droits d’assemblage et de mouvement P3 sélectionne la composition active, l’emplacement, la quantité, le numéro de lot fini et, si requise, la péremption. Les composants sont prélevés via P3/FEFO.
4. En cas de stock insuffisant ou de conflit, l’opération complète échoue sans lot fini ni consommation partielle. Une clé rejouée à l’identique retourne le résultat enregistré.
5. La vente utilise le prix P2 du paquetage et réserve/consomme son stock fini. Aucun assemblage implicite ne se produit à la caisse.

## Limites et cas à escalader

- La valorisation comptable du stock fini n’est pas définie; l’assemblage n’enregistre aucun coût.
- Le dépaquetage et l’admission sanitaire en stock vendable ne sont pas disponibles dans ce périmètre. Isoler les produits retournés dans le contrôle/quarantaine P3 existant.
- Les ventes couvertes P5 ne reçoivent pas de promotion tant que l’assiette et les parts ne sont pas arbitrées. Ne pas contourner ce blocage par une remise P4.
- Un conflit de campagne, un plafond dépassé, un tarif changé ou une réservation invalide doit être corrigé puis réévalué; ne pas modifier directement un snapshot confirmé.

## Traçabilité

Consulter la version et ses événements dans l’historique promotionnel; conserver le rapport d’import; conserver le résultat et la clé d’idempotence d’assemblage. Pour un incident, relever l’organisation, le site, la version/lot, l’horodatage et le motif, sans modifier les événements ou mouvements historiques.

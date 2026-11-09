# NeoSys Pharma V1 — Fiche de recette humaine P9-COMPLETE-002

**Statut :** préparée, non exécutée. La campagne ne peut commencer qu’après acceptation distincte du dossier technique.
**Environnement attendu :** recette isolée, identité organisation/site explicitement attestée, produits et comptes fictifs; aucun compte ni donnée de production.
**Référence :** règles P9 validées, A-P9-01 à 08 avec leurs réserves et `docs/NEOSYS_PHARMA_UML_V2.3_P9.md`.

Pour chaque scénario, le responsable recette inscrit les résultats observés, anomalies et références de preuve. Ne pas remplacer les champs « à relever » par un résultat supposé.

## 1. Promotion immédiate ou programmée

- **Jeu :** produit `REC-P9-01`, conditionnement `BOITE`, site `SITE-A`, prix fictif XAF, promotion 10 %, zone `Africa/Libreville`; plafond explicitement fixé à 15 %.
- **Étapes :** créer le brouillon; tenter valider sans plafond dans un jeu séparé; configurer 15 %; programmer dans le futur; vérifier avant l’heure; puis valider une campagne immédiate distincte.
- **Attendu :** sans plafond, refus sans événement de validation; campagne future `PROGRAMMEE` puis applicable à l’heure; campagne immédiate donne une heure UTC serveur; bord de fin exclusif; le tarif P2 reste inchangé.
- **Observé / anomalies / preuves :** à relever pendant recette.

## 2. Conflits de promotions

- **Jeu :** deux promotions 10 % couvrant même organisation, `SITE-A`, produit/conditionnement et période; variante sur `SITE-B` seulement.
- **Étapes :** programmer la première; valider la seconde avec portée chevauchante; recommencer avec portée de site disjointe.
- **Attendu :** conflit refusé ou sérialisé avec une seule version gagnante; sites disjoints acceptés; aucune ligne ne cumule deux promotions.
- **Observé / anomalies / preuves :** à relever.

## 3. Versions, annulation, arrêt et reprise

- **Jeu :** campagne future `REC-P9-03`, versions commerciales 1 et 2.
- **Étapes :** annuler avant début; tenter annulation après début; arrêter une version en cours; demander reprise; ouvrir l’historique.
- **Attendu :** annulation tardive refusée; arrêt avec auteur, instant et motif; reprise crée une nouvelle version brouillon et ne réactive jamais la précédente; répétition idempotente sans doublon.
- **Observé / anomalies / preuves :** à relever.

## 4. Plafond et baisse du plafond

- **Jeu :** plafond initial 20 %, campagne validée 15 %, nouvelle campagne 10 %.
- **Étapes :** baisser à 12 %; consulter dépassements; tenter nouvelle validation à 15 %.
- **Attendu :** la version validée reste applicable/consultable et apparaît en dépassement; la nouvelle version à 15 % est refusée; nouvelle version à 10 % admissible.
- **Observé / anomalies / preuves :** à relever.

## 5. Imports CSV/XLSX

- **Jeu :** fichier avec deux lignes valides, doublon, référence inconnue et campagne au-dessus du plafond; versions CSV et XLSX.
- **Étapes :** télécharger les modèles; prévisualiser; corriger; confirmer une empreinte courante; modifier le fichier après aperçu et retenter; réimporter le fichier confirmé.
- **Attendu :** aperçu sans écriture; lots invalides/ambiguës ou au-dessus plafond bloqués entièrement; empreinte périmée refusée; import correct atomique, traçable et en brouillon; réimport refusé.
- **Observé / anomalies / preuves :** à relever.

## 6. Assemblage FEFO

- **Jeu :** composition active de 2 composants par paquetage; lots source à péremption J+10 et J+30; stock suffisant puis insuffisant.
- **Étapes :** assembler 2 unités; consulter allocations, mouvements et lot fini; rejouer la clé; tenter 3 unités si stock insuffisant.
- **Attendu :** prélèvement FEFO; provenance de version/empreinte conservée; une opération rejouée ne double pas les mouvements; échec laisse zéro consommation/lot fini; aucun coût arbitraire enregistré.
- **Observé / anomalies / preuves :** à relever.

## 7. Dépaquetage et pertes — **bloqué par arbitrage sanitaire**

- **Jeu :** paquet complet scellé, paquet ouvert, paquet endommagé, lots composants et quantité de perte fictifs.
- **Étapes :** ne pas effectuer de remise en vente ni de dépaquetage en recette technique. Après décision sanitaire distincte, le responsable définira les critères et jouera les quantités réellement admissibles et perdues.
- **Attendu avant arbitrage :** aucune restitution au stock vendable; le blocage et la quarantaine sont documentés. Après approbation future, vérifier admissibles + pertes = quantités sorties.
- **Observé / anomalies / preuves :** à relever; l’exécution fonctionnelle est interdite jusque-là.

## 8. Vente d’un paquetage constitué

- **Jeu :** produit paquetage P2 avec tarif dédié et lot fini issu de l’assemblage du scénario 6; composants sources résiduels identifiables.
- **Étapes :** ajouter à une vente puis valider; tenter vente sans stock fini; tenter lot fini sans provenance si une donnée de contrôle peut être créée sans contournement.
- **Attendu :** débit du seul lot fini; aucun débit composant additionnel; tarif/taxes P2 conservés; absence de stock ou provenance refusée; aucun assemblage à la caisse.
- **Observé / anomalies / preuves :** à relever.

## 9. Promotion appliquée à la caisse

- **Jeu :** vente `SANS_TIERS`, produit éligible, prix et TVA connus, campagne applicable à la confirmation.
- **Étapes :** préparer la vente avant le début, attendre ou activer la campagne selon le cas, puis confirmer; consulter ligne et journal P4.
- **Attendu :** applicabilité réévaluée à l’instant transactionnel; identifiant/version/hash/taux/tarif/montants conservés; total financier cohérent; la vente confirmée reste identique après fin/arrêt ultérieur.
- **Observé / anomalies / preuves :** à relever.

## 10. Non-cumul et confirmation transactionnelle

- **Jeu :** vente simple avec promotion applicable et demande de remise manuelle; deuxième vente sans promotion.
- **Étapes :** tenter remise après activation promotion; tenter ajout de promotion après approbation remise; lancer deux confirmations/arrêt concurrents dans l’environnement automatisé seulement.
- **Attendu :** un seul avantage; refus serveur des deux ordres de cumul sans écriture additionnelle; concurrence déterministe et rollback complet; ventes sans promotion gardent le comportement P4 normal.
- **Observé / anomalies / preuves :** à relever.

## 11. Retours et annulations

- **Jeu :** vente confirmée sous promotion, puis campagne arrêtée/expirée; articles ordinaires et paquetage complet/ouvert retourné.
- **Étapes :** enregistrer le retour financier selon P4; examiner disposition stock séparément; vérifier la quarantaine.
- **Attendu :** montant dérivé du snapshot original, sans nouveau calcul de promotion; aucun paquetage retourné n’entre automatiquement au vendable; les dispositions nécessitant admission sanitaire restent bloquées.
- **Observé / anomalies / preuves :** à relever.

## 12. Permissions et traçabilité

- **Jeu :** gestionnaire promotion, administrateur plafond, opérateur assemblage, utilisateur sans droits, second site et organisation.
- **Étapes :** tenter chaque action autorisée/interdite; vérifier l’historique et l’isolement; rejouer les clés d’idempotence.
- **Attendu :** absence d’attribution implicite des nouveaux droits; refus serveur hors portée; événements immuables avec auteur/UTC/motif quand requis; pas de doublon après rejeu.
- **Observé / anomalies / preuves :** à relever.

## Registre de recette

| Scénario | Responsable / date | Résultat | Anomalies | Preuves (références non sensibles) | Décision |
|---|---|---|---|---|---|
| 1–12 | À compléter après autorisation | Non exécuté | — | — | En attente |

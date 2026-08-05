# SPEC — Application web de suivi des appels d'offres et offres d'emploi (FSRDC)

> Ce document est le cahier des charges de référence. Il est destiné à être placé
> à la racine du dépôt et lu par l'agent de développement avant toute écriture de code.
> Toute décision qui s'en écarte doit être justifiée et consignée dans `DECISIONS.md`.

---

## 1. Contexte et raison d'être

Le Fonds Social de la République Démocratique du Congo (FSRDC) publie régulièrement
des appels d'offres, des offres d'emploi et des avis à manifestation d'intérêt (AMI),
rattachés à ses différents projets (PAGDC, PADCV, PRECAPE, AXIS, et d'autres à venir).

Chaque dossier suit un cycle : publication, expiration, évaluation, transmission au
bailleur (Banque Africaine de Développement) pour avis de non-objection, puis validation.

Aujourd'hui, ce suivi repose sur un classeur Excel avec macros VBA développé en interne.
Ce prototype fonctionne et a validé le besoin, mais il atteint ses limites :

- pas de travail simultané à plusieurs (Excel n'autorise pas la co-édition d'un fichier à macros) ;
- aucune alerte n'est possible tant que le fichier n'est pas ouvert manuellement ;
- le contrôle d'accès par mot de passe VBA est contournable et ne protège rien réellement ;
- pas d'historique fiable de qui a modifié quoi ;
- pas de pièces jointes ni de lien avec les documents du dossier.

**L'objectif de l'application est de ne perdre aucun dossier de vue, de ne jamais
découvrir une échéance après coup, et de rester en permanence à jour sur les délais.**
La traçabilité produite doit être présentable à la hiérarchie et aux bailleurs.

## 2. Objectifs mesurables

L'application est réussie si :

1. Aucun dossier n'atteint l'état « à évaluer » ou « à relancer » sans qu'une personne
   nommément responsable ait été notifiée **sans avoir eu à ouvrir l'application**.
2. Plusieurs utilisateurs peuvent consulter et saisir simultanément sans conflit.
3. Un utilisateur ne voit et ne modifie que les projets qui lui sont attribués, sans
   contournement possible côté client.
4. Toute modification d'un dossier est horodatée et attribuée à son auteur.
5. Un responsable peut produire, en moins d'une minute, un état daté des dossiers en
   retard, par projet, exportable.

## 3. Utilisateurs et rôles

| Rôle | Portée | Droits |
|---|---|---|
| `ADMIN` | Tous les projets | Tout, plus la gestion des comptes, des rôles, des projets et des paramètres. Un seul titulaire prévu (le Chargé du Numérique). |
| `COORDINATION` | Tous les projets | Lecture et écriture sur tous les dossiers. Pas de gestion des comptes. Profil de l'Assistant passation des marchés. |
| `PROJET` | 1 à N projets attribués | Lecture et écriture limitées à ses projets. Ne voit pas les autres. |
| `LECTEUR` | 1 à N projets attribués | Lecture seule et export. Pour la hiérarchie ou l'audit. |

Contraintes :

- Un utilisateur `PROJET` ou `LECTEUR` peut être rattaché à **plusieurs projets**
  (c'est une relation N-N, pas un champ texte).
- Le filtrage par projet doit être appliqué **côté serveur**, dans les requêtes.
  Il ne doit jamais être un simple masquage d'interface.
- Toute route et toute action serveur vérifie le rôle et la portée projet.

## 4. Modèle de données

Entités minimales. Les noms sont indicatifs, la structure ne l'est pas.

**Projet** : code (sigle unique, ex. `PAGDC`), libellé complet, bailleur, actif (booléen),
délais spécifiques optionnels (voir §6), date de création.

**Dossier** : projet (FK), type (`APPEL_OFFRES`, `OFFRE_EMPLOI`, `AMI`, `CONSULTATION`, `AUTRE`),
intitulé, référence (unique par projet), date de publication, date d'expiration,
date de fin d'évaluation, date d'envoi au bailleur, date de réaction du bailleur,
issue (`VALIDE`, `OBSERVATIONS`, `REJETE`, null), responsable assigné (FK utilisateur, nullable),
observations, statut calculé (voir §5), horodatages de création et de modification, auteur.

**Utilisateur** : nom complet, e-mail (identifiant de connexion), mot de passe haché,
rôle, actif, dernière connexion, préférences de notification.

**UtilisateurProjet** : table de liaison utilisateur ↔ projet.

**PieceJointe** : dossier (FK), nom de fichier, chemin de stockage, taille, type MIME,
auteur du dépôt, date. Types autorisés : PDF, DOCX, XLSX, images. Taille maximale configurable.

**EvenementDossier** (journal d'audit) : dossier (FK), utilisateur (FK), type d'événement,
valeurs avant/après (JSON), horodatage. Écrit automatiquement à chaque changement.

**Relance** : dossier (FK), date, canal (e-mail, courrier, réunion), auteur, commentaire.
Permet de tracer les relances effectivement faites auprès du bailleur, ce que l'Excel ne fait pas.

**Parametre** : clé, valeur, portée (globale ou par projet). Pour les délais et réglages.

## 5. Cycle de vie et statuts

Le statut n'est **pas** un champ saisi : il est dérivé des dates et de la date du jour.
L'implémenter comme fonction pure, testée unitairement, réutilisée partout
(liste, tableau de bord, notifications, exports).

Ordre d'évaluation, du plus prioritaire au moins prioritaire :

1. `date_reaction_bailleur` renseignée → **VALIDÉ** (ou l'issue enregistrée).
2. `date_envoi_bailleur` renseignée :
   - si `aujourd'hui - date_envoi >= delai_relance_bailleur` → **À RELANCER** (alerte)
   - sinon → **EN ATTENTE BAILLEUR**
3. `date_fin_evaluation` renseignée → **À TRANSMETTRE AU BAILLEUR**
4. `date_expiration` absente → **À COMPLÉTER**
5. `aujourd'hui >= date_expiration + delai_avant_evaluation` → **À ÉVALUER** (alerte)
6. `aujourd'hui > date_expiration` → **EXPIRÉ, DÉLAI EN COURS**
7. `date_expiration - aujourd'hui <= preavis_expiration` → **EXPIRE BIENTÔT**
8. Sinon → **EN COURS DE PUBLICATION**

Les deux statuts marqués « alerte » déclenchent les notifications.

Codes couleur à conserver (continuité avec l'outil actuel) : rouge = à relancer,
orange = à évaluer, jaune = expire bientôt, bleu = en attente bailleur, vert = validé,
gris = en cours ou délai en cours.

> **Décision consignée dans `DECISIONS.md`** : après clarification avec l'utilisateur,
> l'étape 6 est implémentée avec une comparaison `>=` (et non `>`) — le jour exact de
> l'expiration est considéré EXPIRÉ, pas « expire bientôt ».

## 6. Paramètres configurables

Jamais de valeur en dur dans le code. Valeurs par défaut actuelles :

- délai après expiration avant de lancer l'évaluation : **3 jours** ;
- délai de relance du bailleur sans réaction : **14 jours** ;
- préavis d'alerte avant expiration : **3 jours** ;
- heure d'envoi du résumé quotidien ;
- destinataires par défaut des notifications.

**Exigence importante** : ces délais doivent pouvoir être **surchargés par projet**,
car les bailleurs n'ont pas tous les mêmes délais de non-objection. Résolution :
valeur du projet si définie, sinon valeur globale.

## 7. Fonctionnalités

### 7.1 Reprise de l'existant (obligatoire)

- Création, consultation, modification, archivage d'un dossier (pas de suppression
  définitive : archivage avec motif, la traçabilité prime).
- Liste des dossiers avec recherche plein texte, filtres (projet, type, statut,
  période, responsable), tri, pagination.
- Saisie guidée pas à pas pour la création rapide, avec contrôles : date d'expiration
  postérieure à la publication, référence unique, dates non aberrantes.
- Tableau de bord : compteurs par statut, indicateurs (nombre de dossiers, dossiers en
  alerte, délai moyen d'évaluation, délai moyen de réaction du bailleur, taux de
  validation), répartition par projet, graphique de répartition par statut.
  **Tout le tableau de bord est filtré selon la portée de l'utilisateur connecté.**
- Gestion des projets : ajout d'un projet sans intervention technique.
- Gestion des utilisateurs et des rôles par l'administrateur.
- Export Excel et PDF des listes filtrées et du tableau de bord.

### 7.2 Ce que le web permet et que l'Excel ne permettait pas (à implémenter)

1. **Notifications automatiques par e-mail, sans ouvrir l'application.**
   Tâche planifiée quotidienne : envoi à chaque utilisateur d'un résumé de ses dossiers
   nécessitant une action, et à l'administrateur d'une vue globale. Notification
   immédiate au responsable au passage d'un dossier en état d'alerte.
   *C'est la limite structurelle de l'Excel qui disparaît : le point le plus important
   de ce projet.*
2. **Travail simultané réel** avec verrouillage optimistic (détection de modification
   concurrente et message clair, jamais d'écrasement silencieux).
3. **Journal d'audit complet** : qui a créé, modifié, transmis, relancé, et quand.
   Consultable sur la fiche du dossier.
4. **Pièces jointes** : avis publié, rapport d'évaluation, courrier de transmission,
   avis de non-objection. Le dossier devient autoportant.
5. **Traçabilité des relances** : chaque relance au bailleur enregistrée, avec date et
   canal. Permet de démontrer la diligence du Fonds en cas de contestation de délai.
6. **Historique des délais réels** : statistiques par projet et par période
   (délai moyen de réaction du bailleur, évolution dans le temps), exploitables dans
   les rapports institutionnels.
7. **Import du classeur Excel existant** : commande d'import à exécuter une fois,
   avec rapport de lignes rejetées et motifs.

### 7.3 Extensions souhaitables (à proposer, non prioritaires)

- Vue calendrier des échéances et vue tableau par colonnes de statut.
- Résumé hebdomadaire consolidé pour la Coordination.
- Alertes secondaires paramétrables (par exemple, rappel J-7 avant expiration).
- Application installable (PWA) et interface utilisable sur téléphone.
- Tableau de bord public en lecture seule pour la hiérarchie, sans compte nominatif —
  **à reconsidérer avant implémentation** : les AO/AMI en cours peuvent contenir des
  dates d'évaluation internes et des noms de responsables qu'il n'est pas souhaitable
  d'exposer sans authentification (voir `DECISIONS.md`).

L'agent est invité à **proposer d'autres améliorations pertinentes**, en les justifiant
par un gain de fiabilité ou de temps, et en signalant celles qu'il juge superflues.

## 8. Contraintes techniques et d'environnement

- **Langue de l'interface : français.** Dates au format `jj/mm/aaaa`.
  Fuseau horaire `Africa/Kinshasa`. Aucun code de format dépendant de la langue
  du poste (leçon tirée du prototype Excel).
- **Connectivité intermittente et bande passante limitée** : l'application doit rester
  utilisable sur une liaison lente. Pages légères, pas de dépendances lourdes inutiles,
  états de chargement explicites, tolérance aux coupures pendant la saisie.
- **Sécurité réelle**, contrairement au prototype : mots de passe hachés (Argon2id ou
  bcrypt), sessions signées, protection CSRF, limitation des tentatives de connexion,
  validation des entrées côté serveur, autorisation vérifiée sur chaque route,
  aucune donnée sensible dans les journaux. Politique de mot de passe et
  réinitialisation par l'administrateur.
- **Sauvegardes** : sauvegarde quotidienne automatisée de la base, procédure de
  restauration documentée et **testée**.
- **Déploiement** : conteneurisé, démarrable par une seule commande, variables
  d'environnement documentées dans `.env.example`. Cible : serveur interne ou VPS.
- **Identité visuelle FSRDC** : logo institutionnel, bleu `#1F4E9C` en couleur
  principale, accents jaune `#F5C400` et rouge `#CE1021` (drapeau national),
  typographie sobre. Sobriété institutionnelle, pas d'effet gratuit.
- **Accessibilité** : contrastes suffisants, navigation au clavier, libellés de
  formulaires explicites.

## 9. Pile technique

Deux options défendables. **L'agent doit recommander l'une des deux, avec ses arguments,
avant d'écrire du code**, puis s'y tenir.

**Option A — Next.js (App Router) + TypeScript + PostgreSQL + Prisma + Tailwind.**
Avantages : une seule base de code, interface moderne et réactive, écosystème riche,
déploiement souple. Inconvénient : plus de code à écrire pour l'administration.

**Option B — Django + PostgreSQL + templates + HTMX.**
Avantages : interface d'administration native (gain considérable pour la gestion des
comptes, des projets et des paramètres), ORM et migrations éprouvés, moins de
JavaScript à maintenir, tâches planifiées simples. Inconvénient : interface moins
« application » sans travail de design.

Critère de départage à expliciter : **qui maintiendra l'application dans deux ans**,
et avec quelles compétences. La réponse doit peser plus que la préférence esthétique.

> **Décision consignée dans `DECISIONS.md`** : Option B retenue.

Dans les deux cas : PostgreSQL, migrations versionnées, tests automatisés, journalisation.

## 10. Qualité attendue

- **Tests obligatoires** sur : la fonction de calcul du statut (tous les cas de §5,
  y compris les bornes exactes), les règles d'autorisation par rôle et par projet,
  la sélection des destinataires des notifications, l'import Excel.
- Un jeu de données de démonstration reproductible couvrant tous les statuts.
- README : installation, configuration, lancement, tests, déploiement, sauvegarde.
- `DECISIONS.md` : décisions d'architecture et leurs justifications, tenu à jour.
- Messages d'erreur en français, compréhensibles par un utilisateur non technique.

## 11. Livraison par étapes

À livrer dans cet ordre, chaque étape fonctionnelle et testée avant la suivante :

1. Socle : projet initialisé, base de données, modèle de données, migrations, jeu de démonstration.
2. Authentification, rôles, portée par projet, gestion des comptes.
3. Dossiers : création, liste, filtres, fiche détaillée, calcul du statut, journal d'audit.
4. Tableau de bord filtré par portée, avec indicateurs et graphique.
5. Notifications par e-mail : tâche planifiée et notifications immédiates.
6. Pièces jointes, relances, exports Excel et PDF.
7. Import du classeur Excel existant.
8. Déploiement, sauvegardes, documentation.

## 12. Ce que l'agent doit faire avant de coder

1. Lire ce document en entier.
2. Poser les questions dont la réponse change l'architecture (et seulement celles-là).
3. Proposer un plan d'implémentation par étapes et attendre validation.
4. Recommander une pile technique avec ses arguments.
5. Signaler explicitement les points de cette spécification qu'il juge discutables,
   coûteux ou améliorables. **La contradiction argumentée est attendue, pas l'exécution docile.**

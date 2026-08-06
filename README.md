# Suivi des appels d'offres et offres d'emploi — FSRDC

Application de suivi des appels d'offres, offres d'emploi et AMI du Fonds
Social de la RDC, en remplacement du classeur Excel à macros. Voir `SPEC.md`
pour le cahier des charges complet et `DECISIONS.md` pour les choix
d'architecture et leur justification.

**État d'avancement : les huit étapes sont écrites**, et l'application est
validée contre **PostgreSQL 18.4** — 328 tests, migrations, jeu de démonstration
et écrans. Seule la mécanique des conteneurs reste à éprouver sur site.

| Étape | État |
|---|---|
| 1. Socle, modèle de données, jeu de démonstration | livrée |
| 2. Authentification, rôles, portée par projet, comptes | livrée |
| 3. Dossiers, calcul du statut, filtres, journal d'audit | livrée |
| 4. Tableau de bord : indicateurs, répartitions, graphique | livrée |
| 5. Notifications par e-mail (résumé quotidien + alertes) | livrée |
| 6. Pièces jointes, exports Excel et PDF | livrée |
| 7. Import du classeur Excel existant | livrée |
| 8. Déploiement, sauvegardes, documentation | écrite ; base validée, **conteneurs à éprouver** |
| + Synchronisation avec le site institutionnel | livrée (hors spec, demandée par le Fonds) |
| + Extensions §7.3 (calendrier, colonnes, rappels, bilan, PWA, page publique) | livrées |

> **Important** : l'analyse du classeur Excel en service a révélé un cycle
> métier absent de la spécification écrite — un dossier rejeté par le bailleur
> est corrigé puis **resoumis**, autant de fois que nécessaire. L'application
> suit l'outil réel : 13 statuts, 3 types d'alerte, 4 délais paramétrables.
> Voir `DECISIONS.md`.

## Pile technique

Django 5.2 + PostgreSQL + templates + HTMX + Argon2id pour les mots de passe.
Exports Excel par openpyxl, PDF par ReportLab — aucun des deux ne demande de
bibliothèque système. Voir `DECISIONS.md` pour la justification des choix.

## Rôles et portée

| Rôle | Portée | Droits |
|---|---|---|
| `ADMIN` | Tous les projets | Tout, plus la gestion des comptes, projets et paramètres. |
| `COORDINATION` | Tous les projets | Lecture et écriture sur tous les dossiers, sans gestion des comptes. |
| `PROJET` | Projets attribués | Lecture et écriture sur ses projets uniquement. |
| `LECTEUR` | Projets attribués | Lecture seule et export. |

Le filtrage par projet est appliqué **côté serveur**, dans les requêtes, via
`comptes/permissions.py` — point de vérité unique. Aucune vue ne définit son
propre filtre.

## Prérequis

- Docker et Docker Compose (déploiement recommandé), **ou**
- Python 3.12+ et un serveur PostgreSQL local pour un développement sans Docker

## Installation avec Docker Compose (recommandé)

```bash
cp .env.example .env
# éditer .env : au minimum DJANGO_SECRET_KEY et POSTGRES_PASSWORD
docker compose up --build
```

L'entrée du conteneur applique automatiquement les migrations et collecte les
fichiers statiques avant de démarrer. Créer un compte administrateur :

```bash
docker compose exec web python manage.py createsuperuser
```

L'application est alors disponible sur `http://localhost:8000/admin/`.

> Pour une mise en service réelle, suivre **[DEPLOIEMENT.md](DEPLOIEMENT.md)**
> plutôt que ces quelques lignes : il couvre la configuration, la vérification
> avant ouverture aux utilisateurs, les sauvegardes et la restauration.

## Installation sans Docker (développement local)

```bash
python -m venv .venv
./.venv/Scripts/activate        # Windows
pip install -r requirements.txt
cp .env.example .env
# éditer .env : DATABASE_URL doit pointer vers un PostgreSQL accessible, ex.
# DATABASE_URL=postgres://fsrdc_suivi:motdepasse@localhost:5432/fsrdc_suivi
python manage.py migrate
python manage.py createsuperuser
python manage.py runserver
```

## Jeu de données de démonstration

```bash
python manage.py seed_demo
```

Crée 4 projets, 5 utilisateurs (un par rôle, portées sur différents projets)
et 15 dossiers couvrant **les treize statuts** — y compris les bornes de délai
exactes et le cycle de resoumission. Mot de passe unique affiché en fin de
commande. **Ne jamais exécuter en production.**

## Variables d'environnement

Voir `.env.example` pour la liste complète et leur usage. Aucune valeur n'est
codée en dur dans le projet — en particulier les délais métier (§6) ont une
valeur de repli configurable, surchargeable par projet depuis l'admin
(`Parametre`).

## Créer un dossier

Deux parcours, au choix :

- **Saisie guidée** (bouton « Nouveau dossier ») : quatre étapes courtes suivies
  d'une vérification avant création. Conçue pour la création occasionnelle.
- **Formulaire complet** : un seul écran, pour qui connaît l'outil.

Les deux appliquent exactement les mêmes contrôles : la saisie guidée rejoue le
formulaire complet au moment de créer.

## Gestion des projets

**Administration → Projets** (réservé au rôle `ADMIN`) : créer un projet,
modifier son libellé et son bailleur, le désactiver, et régler ses **délais
propres** — les bailleurs n'ayant pas tous les mêmes délais de non-objection.

Un délai laissé vide suit la valeur générale ; le vider supprime la surcharge.
Aucun passage par l'administration Django n'est nécessaire.

Un projet ne se supprime pas : le désactiver le retire des listes de saisie
tout en conservant ses dossiers et leur historique.

## Calcul du statut

Le statut d'un dossier n'est **jamais saisi ni stocké** : il est dérivé des
dates, de la soumission courante et de la date du jour par
`suivi/statuts.py:calculer_statut()`, une fonction pure à qui l'on passe la
date de référence et les délais applicables. Liste, tableau de bord, exports et
notifications appellent tous ce même code.

Trois statuts déclenchent une alerte : **à relancer**, **à évaluer**, et
**à corriger et resoumettre**.

Les délais sont résolus par `ResolveurDelais` : valeur du projet si définie,
sinon valeur globale, sinon valeur de configuration. Ils se règlent depuis
l'administration, sans intervention technique :

| Délai | Défaut |
|---|---|
| Après expiration, avant de lancer l'évaluation | 3 jours |
| Relance du bailleur sans réaction | 14 jours |
| Préavis d'alerte avant expiration | 3 jours |
| Correction et resoumission après un rejet | 7 jours |

## Cycle avec le bailleur

Un dossier est transmis au bailleur (« soumission n°1 »). Si le bailleur
rejette, on saisit le motif, on corrige le dossier, puis on **resoumet** :
une soumission n°2 est créée et le décompte du délai de réaction repart de
zéro. Chaque cycle reste consultable sur la fiche du dossier, avec son délai
de réaction propre.

## Notifications par e-mail

C'est la raison d'être de l'application : **ne plus dépendre de l'ouverture
d'un fichier pour découvrir une échéance.**

Avec Docker Compose, le service `notifications` s'en charge automatiquement,
chaque jour à l'heure définie par `HEURE_ENVOI_RESUME_QUOTIDIEN`. Hors Docker,
planifier la commande :

```bash
python manage.py envoyer_notifications
```

Deux envois dans le même passage :

- **notification immédiate** au responsable, au *passage* d'un dossier en
  alerte — envoyée une seule fois par alerte, pas chaque jour ;
- **résumé quotidien** à chaque utilisateur pour les dossiers de sa portée,
  plus une **vue globale** à l'administrateur signalant en tête les dossiers en
  alerte sans responsable assigné.

Un dossier sans responsable joignable (compte désactivé, notifications
refusées, ou aucun responsable) bascule sur les destinataires par défaut,
réglables dans l'administration (`Paramètre` → « Destinataires par défaut ») ou
via `NOTIFICATIONS_ADMIN_EMAIL_DEFAUT`.

En développement, laisser `EMAIL_BACKEND` vide : les messages s'affichent dans
la console au lieu d'être envoyés.

## Pièces jointes et exports

Chaque dossier accepte des pièces jointes (avis publié, rapport d'évaluation,
courrier de transmission, avis de non-objection) : PDF, Word, Excel ou image,
dans la limite de `PIECES_JOINTES_TAILLE_MAX_MO`.

Les fichiers ne sont **jamais servis directement** depuis `MEDIA_ROOT` : le
téléchargement passe par une vue qui vérifie la portée de l'utilisateur.
Aucune route ne dessert `MEDIA_URL`, pas même en développement — un écart de
comportement sur un contrôle d'accès produirait une fausse confiance.

Ne pas configurer le reverse proxy pour servir `/media/` en direct : cela
contournerait ce contrôle. Seul `/static/` peut l'être.

La liste des dossiers et le tableau de bord s'exportent en Excel et en PDF,
avec les filtres en cours et dans la portée de l'utilisateur. Le PDF est produit
par ReportLab, en Python pur : aucune bibliothèque système requise.

## Synchronisation avec le site institutionnel

Les offres publiées sur `fondsocial.cd` sont relevées automatiquement toutes
les 5 heures (`SITE_PUBLIC_INTERVALLE_HEURES`), via l'API JSON du site :

```bash
python manage.py synchroniser_site
```

L'application **ne crée aucun dossier automatiquement** : le site ne connaît ni
le projet ni la référence interne, et les deviner reviendrait à fabriquer une
donnée administrative. Les offres détectées apparaissent dans l'écran
**Offres publiées**, avec une pastille dans la navigation et un rappel dans la
vue globale quotidienne. Un clic ouvre un formulaire de dossier pré-rempli ; il
ne reste que le projet et la référence à saisir.

Si la date limite d'une offre déjà rattachée change sur le site, l'écart est
signalé — le dossier suivi ne correspondrait plus à ce qui est publié.

## Autres vues et extensions (§7.3)

- **Calendrier** : les échéances du mois, une pastille par dossier, coloriée
  selon son statut.
- **Colonnes de statut** : le portefeuille en colonnes, du plus urgent au plus
  avancé.
- **Rappels d'anticipation** : avant expiration, aux jalons de
  `RAPPELS_AVANT_EXPIRATION_DEFAUT` (15 et 7 jours par défaut), surchargeables
  par projet. Ils complètent les alertes, qui ne se déclenchent qu'après
  l'échéance.
- **Bilan hebdomadaire** adressé à la Coordination et à l'administrateur, le
  jour défini par `JOUR_RESUME_HEBDOMADAIRE`.
- **Application installable** (PWA) : manifeste et icônes ; le service worker ne
  met en cache que les fichiers statiques, jamais les pages — une échéance
  périmée servie depuis un cache serait pire que pas d'application du tout.

### Tableau de bord public

Page ouverte **sans authentification** à `/public/`, **désactivée par défaut**
(`TABLEAU_PUBLIC_ACTIF=False`).

Elle ne contient que des agrégats : nombre de dossiers par statut et par projet,
délais moyens, taux de validation. Jamais de référence, d'intitulé, de nom de
responsable, de date interne ni d'observation — des tests le vérifient
nommément. Elle répond à « le portefeuille est-il tenu ? », jamais à « où en est
tel dossier ? ».

## Import du classeur Excel existant

```bash
python manage.py importer_excel chemin/vers/classeur.xlsm --auteur admin@fondsocial.cd --simulation
```

`--simulation` produit le rapport (dossiers repris, lignes rejetées et motifs)
**sans rien écrire** : à lancer systématiquement avant l'import réel, qu'on
obtient en retirant l'option. `--importer-comptes` reprend aussi la feuille
« Utilisateurs ».

Les mots de passe du classeur, stockés en clair, ne sont **jamais** repris :
les comptes sont créés sans mot de passe utilisable et l'administrateur les
initialise depuis l'application.

## Tests

```bash
python manage.py test
```

381 tests à ce stade :

- `suivi/tests/test_statuts.py` — les treize statuts, **chaque borne exacte**
  (veille, jour pile, lendemain de chaque seuil), la priorité entre branches,
  le cycle de resoumission, et la surcharge des délais par projet ;
- `comptes/tests/` — autorisation par rôle et par projet, tentatives de
  contournement par accès direct à une URL (GET et POST), verrouillage des
  connexions ;
- `suivi/tests/test_vues_dossiers.py` — portée, filtres, contrôles de saisie,
  cycle bailleur, journal d'audit et verrouillage optimiste ;
- `suivi/tests/test_indicateurs.py` — indicateurs du tableau de bord et
  garde-fou anti N+1 ;
- `suivi/tests/test_import_excel.py` — import, analyse de l'historique en texte
  libre, et chaque motif de rejet de ligne ;
- `suivi/tests/test_notifications.py` — **sélection des destinataires** (§10),
  détection du passage en alerte, et non-répétition des alertes déjà signalées ;
- `suivi/tests/test_exports.py` — exports Excel et PDF réellement générés
  puis relus, et respect de la portée même avec un filtre forcé ;
- `suivi/tests/test_pieces_jointes.py` — contrôle d'accès au téléchargement,
  types et tailles refusés, suppression du fichier sur le disque ;
- `suivi/tests/test_site_public.py` — synchronisation avec le site (API
  simulée) : déduplication, conversion de fuseau, divergences, panne réseau ;
- `suivi/tests/test_projets.py` — gestion des projets et de leurs délais, et
  refus pour les rôles non administrateurs ;
- `suivi/tests/test_saisie_guidee.py` — parcours guidé, retour en arrière, et
  contrôles croisés rejoués à la création même si la session est modifiée ;
- `suivi/tests/test_extensions.py` — calendrier, colonnes, application
  installable, et **non-divulgation** sur le tableau public ;
- `suivi/tests/test_gabarits.py` — rend tous les écrans et échoue si de la
  syntaxe de gabarit fuit dans le HTML.

## Déploiement et sauvegardes

Voir **[DEPLOIEMENT.md](DEPLOIEMENT.md)** : installation, vérification avant
mise en service, reprise des données, exploitation courante et restauration.

`docker compose up -d --build` démarre quatre services : `db` (PostgreSQL),
`web` (application), `notifications` (alertes quotidiennes) et `sauvegarde`
(dump quotidien + purge selon rétention).

La procédure de restauration est **testable sans risque** — elle restaure dans
une base temporaire et compare le contenu :

```bash
docker compose exec sauvegarde /tester_restauration.sh
```

> Ces éléments n'ont **jamais été exécutés** : ni Docker ni PostgreSQL
> n'étaient disponibles pendant le développement. Syntaxe vérifiée,
> fonctionnement à valider au premier lancement.

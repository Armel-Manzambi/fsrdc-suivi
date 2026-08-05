# Mise en service

Procédure de première installation, d'exploitation courante et de reprise après
incident. Complète le `README.md`, qui décrit l'application elle-même.

> **À lire avant de commencer.** Le `Dockerfile`, le `docker-compose.yml` et les
> scripts de sauvegarde ont été écrits mais **jamais exécutés** : ni Docker ni
> PostgreSQL n'étaient disponibles dans l'environnement de développement. Leur
> syntaxe est vérifiée, leur fonctionnement ne l'est pas. Comptez une séance
> d'ajustement au premier lancement, et suivez la vérification du §4 avant
> d'ouvrir l'application aux utilisateurs.

## 1. Prérequis du serveur

- Docker et Docker Compose ;
- un nom de domaine interne pointant sur le serveur (ex. `suivi.fondsocial.cd`) ;
- un reverse proxy terminant le TLS (nginx, Traefik ou Caddy) ;
- un compte SMTP autorisé à envoyer depuis `@fondsocial.cd` — sans lui, la
  fonctionnalité centrale de l'application ne fonctionne pas ;
- un disque pour les sauvegardes, **distinct** de celui des données.

## 2. Installation

```bash
git clone <dépôt> /opt/fsrdc-suivi
cd /opt/fsrdc-suivi
cp .env.example .env
```

Éditer `.env`. Les valeurs à ne pas laisser par défaut :

| Variable | Remarque |
|---|---|
| `DJANGO_SECRET_KEY` | valeur aléatoire longue, jamais partagée |
| `DJANGO_DEBUG` | **False** en production, sans exception |
| `DJANGO_ALLOWED_HOSTS` | le nom de domaine réel |
| `DJANGO_CSRF_TRUSTED_ORIGINS` | `https://` + le domaine |
| `POSTGRES_PASSWORD` | mot de passe fort |
| `EMAIL_*` | compte SMTP réel |
| `NOTIFICATIONS_ADMIN_EMAIL_DEFAUT` | destinataire de repli des alertes |
| `DOSSIER_SAUVEGARDES_HOTE` | chemin sur le disque de sauvegarde |

Générer une clé secrète :

```bash
python -c "import secrets; print(secrets.token_urlsafe(64))"
```

Puis démarrer :

```bash
docker compose up -d --build
```

Les migrations et la collecte des fichiers statiques sont automatiques au
démarrage du service `web`.

## 3. Premier compte

```bash
docker compose exec web python manage.py createsuperuser
```

Ce compte est l'administrateur. Les autres se créent depuis l'écran
**Utilisateurs**, ou par l'import du classeur (§5).

**Ne jamais exécuter `seed_demo` en production** : cette commande crée des
comptes de démonstration dont le mot de passe est écrit dans le code source.

## 4. Vérification avant ouverture aux utilisateurs

À faire dans l'ordre, avant d'annoncer la mise en service :

```bash
# 1. Les quatre services tournent
docker compose ps

# 2. La configuration de production ne signale rien
docker compose exec web python manage.py check --deploy

# 3. Les journaux ne contiennent pas d'erreur au démarrage
docker compose logs web | tail -30
docker compose logs notifications | head -5   # doit afficher l'heure planifiée
docker compose logs sauvegarde | head -20     # doit afficher la sauvegarde initiale

# 4. L'envoi d'e-mail fonctionne réellement
docker compose exec web python manage.py envoyer_notifications
```

Le point 4 est le plus important : c'est la seule fonctionnalité que
l'application apporte et que l'Excel ne pouvait pas fournir. Si aucun message
n'arrive, l'application ne remplit pas son objet, quel que soit le reste.

```bash
# 5. La sauvegarde est restaurable — pas seulement présente
docker compose exec sauvegarde /tester_restauration.sh
```

Consigner la date de ce test. Le refaire après chaque mise à jour, et au moins
une fois par trimestre.

## 5. Reprise des données existantes

Toujours commencer par une simulation, qui n'écrit rien :

```bash
docker compose cp "FSRDC_Suivi_offres_version finale.xlsm" web:/tmp/classeur.xlsm
docker compose exec web python manage.py importer_excel /tmp/classeur.xlsm \
  --auteur admin@fondsocial.cd --simulation
```

Lire le rapport, corriger les lignes rejetées **dans le classeur**, puis relancer
sans `--simulation`. Ajouter `--importer-comptes` pour reprendre aussi les
utilisateurs.

Les mots de passe du classeur ne sont pas repris : les comptes créés sont
inutilisables tant qu'un mot de passe n'a pas été défini depuis l'écran
Utilisateurs.

## 6. Exploitation courante

| Opération | Commande |
|---|---|
| Voir l'état des services | `docker compose ps` |
| Consulter les journaux | `docker compose logs -f web` |
| Sauvegarde immédiate | `docker compose exec sauvegarde /sauvegarder.sh` |
| Lister les sauvegardes | `docker compose exec sauvegarde /restaurer.sh` |
| Tester une restauration | `docker compose exec sauvegarde /tester_restauration.sh` |
| Envoyer les alertes à la main | `docker compose exec web python manage.py envoyer_notifications` |

Les délais métier (évaluation, relance, préavis, correction) se règlent depuis
**Administration → Paramètres**, sans redéploiement, globalement ou par projet.

### Mise à jour

```bash
docker compose exec sauvegarde /sauvegarder.sh   # d'abord, toujours
git pull
docker compose up -d --build
docker compose logs web | tail -20
```

## 7. Restauration après incident

```bash
docker compose exec sauvegarde /restaurer.sh          # liste les archives
docker compose exec sauvegarde /restaurer.sh /sauvegardes/fsrdc_<horodatage>.sql.gz
docker compose restart web
```

Le script sauvegarde l'état actuel avant de l'écraser : si l'archive s'avère
inexploitable, le retour en arrière reste possible.

Les pièces jointes ne sont pas dans le dump SQL — il ne contient que leurs
chemins. Restaurer aussi l'archive correspondante :

```bash
docker compose exec sauvegarde tar -xzf /sauvegardes/fsrdc_media_<horodatage>.tar.gz -C /media
```

## 8. Ce qui reste à la charge de l'exploitant

- **Recopier les sauvegardes hors du serveur.** Le script les écrit sur un
  disque de la machine ; une sauvegarde stockée sur la machine qu'elle protège
  ne protège de rien. Prévoir une synchronisation vers un autre site.
- **Surveiller que les sauvegardes tournent.** Aucune alerte n'est envoyée si le
  service `sauvegarde` s'arrête. À vérifier avec les journaux.
- **Renouveler les certificats TLS** (automatique avec Caddy ou Traefik).
- **Consigner les tests de restauration** dans un registre d'exploitation.

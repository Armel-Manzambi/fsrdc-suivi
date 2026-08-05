"""
Configuration Django du projet de suivi des appels d'offres et offres d'emploi (FSRDC).

Toutes les valeurs qui changent entre environnements (secret, base de données,
e-mail, hôtes autorisés) viennent des variables d'environnement — jamais de
valeur en dur, voir .env.example.
"""

from pathlib import Path

import dj_database_url
from decouple import Csv, config

BASE_DIR = Path(__file__).resolve().parent.parent

SECRET_KEY = config('DJANGO_SECRET_KEY')
DEBUG = config('DJANGO_DEBUG', default=False, cast=bool)
ALLOWED_HOSTS = config('DJANGO_ALLOWED_HOSTS', default='localhost,127.0.0.1', cast=Csv())
CSRF_TRUSTED_ORIGINS = config('DJANGO_CSRF_TRUSTED_ORIGINS', default='', cast=Csv())


# Application definition

INSTALLED_APPS = [
    'django.contrib.admin',
    'django.contrib.auth',
    'django.contrib.contenttypes',
    'django.contrib.sessions',
    'django.contrib.messages',
    'django.contrib.staticfiles',
    'axes',
    'comptes',
    'suivi',
]

MIDDLEWARE = [
    'django.middleware.security.SecurityMiddleware',
    'django.contrib.sessions.middleware.SessionMiddleware',
    'django.middleware.common.CommonMiddleware',
    'django.middleware.csrf.CsrfViewMiddleware',
    'django.contrib.auth.middleware.AuthenticationMiddleware',
    'django.contrib.messages.middleware.MessageMiddleware',
    'django.middleware.clickjacking.XFrameOptionsMiddleware',
    # AxesMiddleware doit venir après AuthenticationMiddleware.
    'axes.middleware.AxesMiddleware',
]

ROOT_URLCONF = 'config.urls'

TEMPLATES = [
    {
        'BACKEND': 'django.template.backends.django.DjangoTemplates',
        'DIRS': [BASE_DIR / 'templates'],
        'APP_DIRS': True,
        'OPTIONS': {
            'context_processors': [
                'django.template.context_processors.request',
                'django.contrib.auth.context_processors.auth',
                'django.contrib.messages.context_processors.messages',
                'suivi.contexte.offres_a_rattacher',
                'suivi.contexte.mode_developpement',
            ],
        },
    },
]

WSGI_APPLICATION = 'config.wsgi.application'


# Base de données — DATABASE_URL est obligatoire, voir .env.example
# (ex: postgres://user:password@db:5432/fsrdc_suivi)

DATABASES = {
    'default': dj_database_url.parse(config('DATABASE_URL')),
}


# Authentification

AUTH_USER_MODEL = 'comptes.Utilisateur'

# Argon2id en premier : c'est le hasher utilisé pour les nouveaux mots de passe.
# Les autres restent listés pour pouvoir lire d'anciens hachages lors d'une migration future.
PASSWORD_HASHERS = [
    'django.contrib.auth.hashers.Argon2PasswordHasher',
    'django.contrib.auth.hashers.PBKDF2PasswordHasher',
    'django.contrib.auth.hashers.PBKDF2SHA1PasswordHasher',
]

AUTH_PASSWORD_VALIDATORS = [
    {'NAME': 'django.contrib.auth.password_validation.UserAttributeSimilarityValidator'},
    {'NAME': 'django.contrib.auth.password_validation.MinimumLengthValidator', 'OPTIONS': {'min_length': 10}},
    {'NAME': 'django.contrib.auth.password_validation.CommonPasswordValidator'},
    {'NAME': 'django.contrib.auth.password_validation.NumericPasswordValidator'},
]

LOGIN_URL = 'comptes:connexion'
LOGIN_REDIRECT_URL = 'suivi:tableau_de_bord'
LOGOUT_REDIRECT_URL = 'comptes:connexion'

# AxesBackend doit être listé en premier pour intercepter les tentatives
# avant que le backend classique ne valide le mot de passe.
AUTHENTICATION_BACKENDS = [
    'axes.backends.AxesStandaloneBackend',
    'django.contrib.auth.backends.ModelBackend',
]

# Limitation des tentatives de connexion (§8).
AXES_FAILURE_LIMIT = config('AXES_FAILURE_LIMIT', default=5, cast=int)
AXES_COOLOFF_TIME = config('AXES_COOLOFF_TIME_HEURES', default=1, cast=int)  # heures
# La liste imbriquée impose la **combinaison** (adresse IP ET identifiant).
# Une liste plate signifierait « IP OU identifiant » et aurait deux défauts :
#  - verrouillage sur l'IP seule : les postes du Fonds sortant probablement
#    derrière une même adresse publique, un seul agent se trompant de mot de
#    passe bloquerait tous ses collègues ;
#  - verrouillage sur l'identifiant seul : un tiers pourrait bloquer
#    volontairement le compte d'un collègue (déni de service).
AXES_LOCKOUT_PARAMETERS = [['ip_address', 'username']]
# axes déduit sinon ce nom de USERNAME_FIELD (« email »), alors que le champ
# POST de AuthenticationForm s'appelle « username ». Sans cette ligne, axes ne
# retrouve pas l'identifiant, l'enregistre à NULL, et le verrouillage retombe
# de fait sur l'adresse IP seule — le cas que AXES_LOCKOUT_PARAMETERS
# ci-dessus cherche précisément à éviter. Couvert par test_verrouillage.py.
AXES_USERNAME_FORM_FIELD = 'username'
AXES_LOCKOUT_TEMPLATE = 'comptes/verrouillage.html'
AXES_RESET_ON_SUCCESS = True
AXES_VERBOSE = False  # ne pas journaliser les identifiants tentés (§8)


# Internationalisation — interface en français, fuseau horaire de Kinshasa (§8).

LANGUAGE_CODE = 'fr-fr'
TIME_ZONE = 'Africa/Kinshasa'
USE_I18N = True
USE_TZ = True


# Fichiers statiques et médias (pièces jointes, §4)

STATIC_URL = 'static/'
STATIC_ROOT = BASE_DIR / 'staticfiles'
STATICFILES_DIRS = [BASE_DIR / 'static']

# En production, les fichiers statiques portent l'empreinte de leur contenu
# dans leur nom. Un fichier modifié change donc d'URL : ni le navigateur ni
# le service worker ne peuvent servir une version périmée après une mise à
# jour. Sans cela, une correction de feuille de style resterait invisible.
if not DEBUG:
    STORAGES = {
        'default': {'BACKEND': 'django.core.files.storage.FileSystemStorage'},
        'staticfiles': {
            'BACKEND': 'django.contrib.staticfiles.storage.ManifestStaticFilesStorage'
        },
    }

MEDIA_URL = '/media/'
MEDIA_ROOT = BASE_DIR / 'media'

# Types et taille max des pièces jointes (§4) — surchargeable par variable d'env.
PIECES_JOINTES_TYPES_AUTORISES = [
    'application/pdf',
    'application/vnd.openxmlformats-officedocument.wordprocessingml.document',
    'application/vnd.openxmlformats-officedocument.spreadsheetml.sheet',
    'image/png',
    'image/jpeg',
]
PIECES_JOINTES_TAILLE_MAX_MO = config('PIECES_JOINTES_TAILLE_MAX_MO', default=10, cast=int)
FILE_UPLOAD_MAX_MEMORY_SIZE = PIECES_JOINTES_TAILLE_MAX_MO * 1024 * 1024

DEFAULT_AUTO_FIELD = 'django.db.models.BigAutoField'


# E-mail (§7.2.1 — notifications sans ouvrir l'application)

EMAIL_BACKEND = config(
    'EMAIL_BACKEND', default='django.core.mail.backends.console.EmailBackend'
)
EMAIL_HOST = config('EMAIL_HOST', default='')
EMAIL_PORT = config('EMAIL_PORT', default=587, cast=int)
EMAIL_HOST_USER = config('EMAIL_HOST_USER', default='')
EMAIL_HOST_PASSWORD = config('EMAIL_HOST_PASSWORD', default='')
EMAIL_USE_TLS = config('EMAIL_USE_TLS', default=True, cast=bool)
DEFAULT_FROM_EMAIL = config('DEFAULT_FROM_EMAIL', default='suivi-fsrdc@fondsocial.cd')

# Destinataire de la vue globale quotidienne (§6) — peut être surchargé en base
# via Parametre, cette valeur est le repli si aucun paramètre n'est défini.
NOTIFICATIONS_ADMIN_EMAIL_DEFAUT = config('NOTIFICATIONS_ADMIN_EMAIL_DEFAUT', default='')


# Sécurité (§8)

SECURE_BROWSER_XSS_FILTER = True
SECURE_CONTENT_TYPE_NOSNIFF = True
X_FRAME_OPTIONS = 'DENY'
CSRF_COOKIE_HTTPONLY = True
SESSION_COOKIE_HTTPONLY = True

if not DEBUG:
    SESSION_COOKIE_SECURE = True
    CSRF_COOKIE_SECURE = True
    SECURE_SSL_REDIRECT = config('DJANGO_SECURE_SSL_REDIRECT', default=True, cast=bool)
    SECURE_HSTS_SECONDS = 31536000
    SECURE_HSTS_INCLUDE_SUBDOMAINS = True

    # Derrière un reverse proxy terminant TLS, Django ne voit que du HTTP :
    # sans cet en-tête il redirigerait indéfiniment vers HTTPS.
    if config('DJANGO_DERRIERE_PROXY', default=True, cast=bool):
        SECURE_PROXY_SSL_HEADER = ('HTTP_X_FORWARDED_PROTO', 'https')

# SECURE_HSTS_PRELOAD reste volontairement désactivé. L'inscription à la liste
# de préchargement des navigateurs est un engagement quasi irréversible, qui
# impose HTTPS à **tous** les sous-domaines de fondsocial.cd — y compris ceux
# que cette application ne maîtrise pas. Le bénéfice ne le justifie pas pour
# une application interne ; HSTS lui-même reste actif.
SILENCED_SYSTEM_CHECKS = ['security.W021']

# Paramètres métier par défaut (§6) — repli si aucune ligne Parametre correspondante.
DELAI_AVANT_EVALUATION_DEFAUT = config('DELAI_AVANT_EVALUATION_DEFAUT', default=3, cast=int)
DELAI_RELANCE_BAILLEUR_DEFAUT = config('DELAI_RELANCE_BAILLEUR_DEFAUT', default=14, cast=int)
PREAVIS_EXPIRATION_DEFAUT = config('PREAVIS_EXPIRATION_DEFAUT', default=3, cast=int)
# Délai laissé pour corriger et resoumettre un dossier rejeté par le bailleur.
# Absent de la spec, repris du classeur Excel en service (§ DECISIONS.md).
DELAI_CORRECTION_RESOUMISSION_DEFAUT = config(
    'DELAI_CORRECTION_RESOUMISSION_DEFAUT', default=7, cast=int
)
HEURE_ENVOI_RESUME_QUOTIDIEN = config('HEURE_ENVOI_RESUME_QUOTIDIEN', default='07:00')
# Rappels d'anticipation avant expiration (§7.3), en jours. Vide = désactivés.
RAPPELS_AVANT_EXPIRATION_DEFAUT = config('RAPPELS_AVANT_EXPIRATION_DEFAUT', default='15,7')
# Jour d'envoi du résumé hebdomadaire : 0 = lundi … 6 = dimanche.
JOUR_RESUME_HEBDOMADAIRE = config('JOUR_RESUME_HEBDOMADAIRE', default=0, cast=int)


# Synchronisation avec le site institutionnel : les offres y sont publiées via
# une API JSON, interrogée périodiquement pour ne rater aucune publication.
SITE_PUBLIC_API_URL = config('SITE_PUBLIC_API_URL', default='https://fs-api.updev.cloud/api')
SITE_PUBLIC_URL_CARRIERES = config(
    'SITE_PUBLIC_URL_CARRIERES', default='https://fondsocial.cd/actualites/carrieres'
)
SITE_PUBLIC_DELAI_SECONDES = config('SITE_PUBLIC_DELAI_SECONDES', default=20, cast=int)
# Intervalle entre deux synchronisations, en heures.
SITE_PUBLIC_INTERVALLE_HEURES = config('SITE_PUBLIC_INTERVALLE_HEURES', default=5, cast=int)


# Tableau de bord public, sans compte nominatif (§7.3).
# **Désactivé par défaut** : ouvrir sans authentification une page alimentée
# par des dossiers de passation de marchés demande une décision explicite.
# Seuls des agrégats y figurent — jamais une référence, un intitulé, un nom
# de responsable ni une date interne. Voir suivi/views.py:tableau_public.
TABLEAU_PUBLIC_ACTIF = config('TABLEAU_PUBLIC_ACTIF', default=False, cast=bool)
TABLEAU_PUBLIC_ORGANISATION = config(
    'TABLEAU_PUBLIC_ORGANISATION',
    default='Fonds Social de la République Démocratique du Congo',
)
TABLEAU_PUBLIC_CACHE_SECONDES = config('TABLEAU_PUBLIC_CACHE_SECONDES', default=900, cast=int)


# Journalisation — jamais de données sensibles dans les journaux (§8).

LOGGING = {
    'version': 1,
    'disable_existing_loggers': False,
    'handlers': {
        'console': {'class': 'logging.StreamHandler'},
    },
    'root': {
        'handlers': ['console'],
        'level': config('DJANGO_LOG_LEVEL', default='INFO'),
    },
    'loggers': {
        # axes journalise chaque tentative en INFO, ce qui noie les journaux
        # applicatifs. Seuls les verrouillages effectifs (WARNING) nous intéressent.
        'axes': {
            'handlers': ['console'],
            'level': config('AXES_LOG_LEVEL', default='WARNING'),
            'propagate': False,
        },
    },
}

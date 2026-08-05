"""
Synchronisation avec le site institutionnel du Fonds.

Le site publie ses offres via une API JSON (deux collections : `job-offers` et
`tenders`). Interroger cette API plutôt que d'analyser le HTML rend la
synchronisation stable : une refonte graphique du site ne la casse pas.

Ce module **ne crée jamais de dossier**. Le site ne connaît ni le projet ni la
référence interne, qui sont obligatoires côté suivi ; les inventer serait
inacceptable dans un outil de passation de marchés. Les offres détectées
attendent donc un rattachement humain, formulaire pré-rempli à l'appui.
"""

import datetime
import json
import logging
import urllib.error
import urllib.request
import zoneinfo

from django.conf import settings
from django.utils import timezone

from suivi.models import OffreDetectee

journal = logging.getLogger(__name__)

FUSEAU_LOCAL = zoneinfo.ZoneInfo('Africa/Kinshasa')

# Les deux collections publiées, et le type de dossier correspondant.
COLLECTIONS = [
    (OffreDetectee.Source.OFFRE_EMPLOI, 'job-offers'),
    (OffreDetectee.Source.APPEL_OFFRES, 'tenders'),
]


class SiteIndisponible(Exception):
    """Le site n'a pas répondu, ou a répondu autre chose que du JSON exploitable."""


def _url(collection):
    base = settings.SITE_PUBLIC_API_URL.rstrip('/')
    return f'{base}/{collection}?status=published'


def _telecharger(url, delai=None):
    delai = delai or settings.SITE_PUBLIC_DELAI_SECONDES
    requete = urllib.request.Request(
        url,
        headers={
            # Identifier l'appelant : si la synchronisation posait problème,
            # l'exploitant du site doit pouvoir la reconnaître dans ses journaux.
            'User-Agent': 'FSRDC-Suivi/1.0 (synchronisation interne des offres)',
            'Accept': 'application/json',
        },
    )
    try:
        with urllib.request.urlopen(requete, timeout=delai) as reponse:
            return json.loads(reponse.read().decode('utf-8'))
    except urllib.error.HTTPError as erreur:
        raise SiteIndisponible(
            f'Le site a répondu {erreur.code} pour {url}.'
        ) from erreur
    except urllib.error.URLError as erreur:
        raise SiteIndisponible(
            f'Le site est injoignable ({erreur.reason}). '
            'La synchronisation sera retentée au prochain passage.'
        ) from erreur
    except json.JSONDecodeError as erreur:
        raise SiteIndisponible(
            f'La réponse du site n’est pas du JSON exploitable ({url}).'
        ) from erreur


def _date_locale(valeur):
    """
    Convertit un horodatage ISO (UTC) en date à Kinshasa.

    Prendre la date sans convertir décalerait d'un jour toutes les échéances
    fixées en soirée : une limite à 23h30 UTC tombe le lendemain à Kinshasa,
    et le statut calculé serait faux d'un jour.
    """
    if not valeur:
        return None
    texte = str(valeur).replace('Z', '+00:00')
    try:
        horodatage = datetime.datetime.fromisoformat(texte)
    except ValueError:
        try:
            return datetime.date.fromisoformat(str(valeur)[:10])
        except ValueError:
            return None

    if horodatage.tzinfo is None:
        horodatage = horodatage.replace(tzinfo=datetime.timezone.utc)
    return horodatage.astimezone(FUSEAU_LOCAL).date()


def _extraire(element, source):
    """Traduit un enregistrement de l'API en champs de OffreDetectee."""
    titre = (element.get('title_fr') or element.get('title_en') or '').strip()
    description = (element.get('description_fr') or element.get('description_en') or '').strip()

    return {
        'titre': titre[:500],
        'description': description,
        'lieu': (element.get('location') or '').strip()[:255],
        'date_publication': _date_locale(element.get('published_at')),
        'date_expiration': _date_locale(element.get('deadline')),
        'url_publique': settings.SITE_PUBLIC_URL_CARRIERES,
        'donnees_brutes': {
            cle: element.get(cle)
            for cle in ('id', 'title_fr', 'location', 'job_type', 'category_fr',
                        'published_at', 'deadline', 'attached_files', 'status')
            if cle in element
        },
    }


def synchroniser(collections=None):
    """
    Interroge le site et enregistre les offres publiées.

    Renvoie un dictionnaire de compteurs. Une offre déjà connue n'est pas
    dupliquée : elle est rafraîchie, et toute modification de sa date limite
    est signalée comme divergence si un dossier lui est déjà rattaché.
    """
    resultats = {'nouvelles': 0, 'inchangees': 0, 'divergences': 0, 'ignorees': 0}
    collections = collections or COLLECTIONS

    for source, collection in collections:
        elements = _telecharger(_url(collection))
        if not isinstance(elements, list):
            # L'API renvoie aujourd'hui un tableau nu ; on tolère une enveloppe
            # au cas où elle évoluerait, plutôt que d'échouer brutalement.
            elements = elements.get('data') or elements.get('results') or []

        for element in elements:
            identifiant = str(element.get('id') or '').strip()
            champs = _extraire(element, source)
            if not identifiant or not champs['titre']:
                # Sans identifiant stable, impossible de dédupliquer : mieux vaut
                # ignorer que créer un doublon à chaque passage.
                resultats['ignorees'] += 1
                journal.warning(
                    'Offre ignorée (%s) : identifiant ou intitulé manquant.', collection
                )
                continue

            offre, creee = OffreDetectee.objects.get_or_create(
                source=source, identifiant_externe=identifiant, defaults=champs
            )

            if creee:
                resultats['nouvelles'] += 1
                continue

            divergence = ''
            if (
                offre.etat == OffreDetectee.Etat.RATTACHEE
                and champs['date_expiration'] != offre.date_expiration
            ):
                divergence = (
                    f'Date limite modifiée sur le site : '
                    f'{_fr(offre.date_expiration)} → {_fr(champs["date_expiration"])}'
                )
                resultats['divergences'] += 1
            else:
                resultats['inchangees'] += 1

            for champ, valeur in champs.items():
                setattr(offre, champ, valeur)
            offre.divergence = divergence
            offre.save()

    return resultats


def _fr(valeur):
    return f'{valeur:%d/%m/%Y}' if valeur else 'non renseignée'


def offres_a_rattacher():
    return OffreDetectee.objects.filter(etat=OffreDetectee.Etat.NOUVELLE)


def divergences_en_cours():
    return OffreDetectee.objects.filter(
        etat=OffreDetectee.Etat.RATTACHEE
    ).exclude(divergence='').select_related('dossier__projet')

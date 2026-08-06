"""
Routes de l'application.

L'administration Django reste accessible, mais les écrans courants (dossiers,
projets, comptes) ont leurs propres vues en français : voir DECISIONS.md.
"""

from django.contrib import admin
from django.urls import include, path

from suivi.views import service_worker

urlpatterns = [
    # Servi depuis la racine et à URL stable : voir suivi/views.py.
    path('service-worker.js', service_worker, name='service_worker'),
    path('admin/', admin.site.urls),
    path('comptes/', include('comptes.urls')),
    path('', include('suivi.urls')),
]

# MEDIA_URL n'est desservi par aucune route, pas même en développement.
#
# Django propose `static(MEDIA_URL, ...)` en mode DEBUG, mais cette route sert
# les fichiers **sans aucune vérification** : n'importe qui devinant une URL
# téléchargerait un rapport d'évaluation. L'écart entre développement et
# production serait d'autant plus trompeur que tout le reste de l'application
# contrôle la portée.
#
# Les pièces jointes passent donc toujours par `suivi.views.telecharger_piece_jointe`,
# qui part du jeu de dossiers autorisé.

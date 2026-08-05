"""
Routes de l'application.

L'administration Django reste accessible, mais les écrans courants (dossiers,
projets, comptes) ont leurs propres vues en français : voir DECISIONS.md.
"""

from django.conf import settings
from django.conf.urls.static import static
from django.contrib import admin
from django.urls import include, path
from django.views.generic import RedirectView

urlpatterns = [
    # Le service worker doit être servi depuis la racine : son périmètre
    # d'action est limité au dossier dont il provient. Sous /static/, il ne
    # couvrirait que /static/ et n'aurait aucun effet sur les pages.
    path(
        'service-worker.js',
        RedirectView.as_view(
            url=settings.STATIC_URL + 'js/service-worker.js', permanent=False
        ),
        name='service_worker',
    ),
    path('admin/', admin.site.urls),
    path('comptes/', include('comptes.urls')),
    path('', include('suivi.urls')),
]

if settings.DEBUG:
    # En production, les fichiers déposés ne sont **jamais** servis directement :
    # ils passent par une vue qui vérifie la portée (voir suivi/views.py).
    urlpatterns += static(settings.MEDIA_URL, document_root=settings.MEDIA_ROOT)

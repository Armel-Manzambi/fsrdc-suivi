from django.urls import path, re_path

from suivi import views

app_name = 'suivi'

urlpatterns = [
    path('', views.tableau_de_bord, name='tableau_de_bord'),
    path('public/', views.tableau_public, name='tableau_public'),
    path('dossiers/', views.liste_dossiers, name='liste_dossiers'),
    path('dossiers/calendrier/', views.calendrier_dossiers, name='calendrier_dossiers'),
    path('dossiers/colonnes/', views.colonnes_statut, name='colonnes_statut'),
    path('dossiers/nouveau/', views.creer_dossier, name='creer_dossier'),
    path('dossiers/assistant/', views.creer_dossier_guide, name='creer_dossier_guide_debut'),
    path('dossiers/assistant/<str:etape>/', views.creer_dossier_guide, name='creer_dossier_guide'),
    path('dossiers/assistant-recapitulatif/', views.creer_dossier_guide_recapitulatif,
         name='creer_dossier_guide_recapitulatif'),
    path('dossiers/assistant-abandon/', views.abandonner_saisie_guidee,
         name='abandonner_saisie_guidee'),
    path('dossiers/<int:pk>/', views.detail_dossier, name='detail_dossier'),
    path('dossiers/<int:pk>/modifier/', views.modifier_dossier, name='modifier_dossier'),
    path('dossiers/<int:pk>/journal/', views.journal_dossier, name='journal_dossier'),
    path('dossiers/<int:pk>/archiver/', views.archiver_dossier, name='archiver_dossier'),
    path('dossiers/<int:pk>/desarchiver/', views.desarchiver_dossier, name='desarchiver_dossier'),
    path('dossiers/<int:pk>/relance/', views.ajouter_relance, name='ajouter_relance'),
    path('dossiers/<int:pk>/transmettre/', views.transmettre_au_bailleur, name='transmettre_au_bailleur'),
    path('dossiers/<int:pk>/reaction/', views.enregistrer_reaction, name='enregistrer_reaction'),
    path('projets/', views.liste_projets, name='liste_projets'),
    path('projets/nouveau/', views.creer_projet, name='creer_projet'),
    path('projets/<int:pk>/modifier/', views.modifier_projet, name='modifier_projet'),
    path('offres-publiees/', views.offres_detectees, name='offres_detectees'),
    path('offres-publiees/<int:pk>/rattacher/', views.rattacher_offre, name='rattacher_offre'),
    path('offres-publiees/<int:pk>/ignorer/', views.ignorer_offre, name='ignorer_offre'),
    path('dossiers/<int:pk>/piece-jointe/', views.ajouter_piece_jointe, name='ajouter_piece_jointe'),
    path('pieces-jointes/<int:pk>/', views.telecharger_piece_jointe, name='telecharger_piece_jointe'),
    path('pieces-jointes/<int:pk>/supprimer/', views.supprimer_piece_jointe, name='supprimer_piece_jointe'),
    # Le format est contraint dans l'URL : une valeur inattendue doit produire
    # un 404, pas retomber silencieusement sur un format par défaut.
    re_path(r'^dossiers/export/(?P<format_export>excel|pdf)/$',
            views.exporter_dossiers, name='exporter_dossiers'),
    re_path(r'^tableau-de-bord/export/(?P<format_export>excel|pdf)/$',
            views.exporter_tableau_de_bord, name='exporter_tableau_de_bord'),
]

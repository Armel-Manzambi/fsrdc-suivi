from django.urls import path

from suivi import views

app_name = 'suivi'

urlpatterns = [
    path('', views.tableau_de_bord, name='tableau_de_bord'),
    path('dossiers/', views.liste_dossiers, name='liste_dossiers'),
    path('dossiers/nouveau/', views.creer_dossier, name='creer_dossier'),
    path('dossiers/<int:pk>/', views.detail_dossier, name='detail_dossier'),
    path('dossiers/<int:pk>/modifier/', views.modifier_dossier, name='modifier_dossier'),
    path('dossiers/<int:pk>/archiver/', views.archiver_dossier, name='archiver_dossier'),
    path('dossiers/<int:pk>/desarchiver/', views.desarchiver_dossier, name='desarchiver_dossier'),
    path('dossiers/<int:pk>/relance/', views.ajouter_relance, name='ajouter_relance'),
    path('dossiers/<int:pk>/transmettre/', views.transmettre_au_bailleur, name='transmettre_au_bailleur'),
    path('dossiers/<int:pk>/reaction/', views.enregistrer_reaction, name='enregistrer_reaction'),
]

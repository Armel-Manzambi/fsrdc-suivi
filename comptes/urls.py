from django.urls import path

from comptes import views

app_name = 'comptes'

urlpatterns = [
    path('connexion/', views.ConnexionView.as_view(), name='connexion'),
    path('deconnexion/', views.DeconnexionView.as_view(), name='deconnexion'),
    path('mot-de-passe/', views.ChangementMotDePasseView.as_view(), name='changement_mot_de_passe'),
    path('utilisateurs/', views.ListeUtilisateursView.as_view(), name='liste_utilisateurs'),
    path('utilisateurs/nouveau/', views.CreationUtilisateurView.as_view(), name='creation_utilisateur'),
    path('utilisateurs/<int:pk>/modifier/', views.ModificationUtilisateurView.as_view(), name='modification_utilisateur'),
    path('utilisateurs/<int:pk>/mot-de-passe/', views.reinitialiser_mot_de_passe, name='reinitialisation_mot_de_passe'),
]

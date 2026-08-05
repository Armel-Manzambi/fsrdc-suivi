from django.contrib import admin

from .models import (
    Dossier,
    EvenementDossier,
    Parametre,
    PieceJointe,
    Projet,
    Relance,
    Soumission,
    UtilisateurProjet,
)


class UtilisateurProjetInline(admin.TabularInline):
    model = UtilisateurProjet
    extra = 1
    autocomplete_fields = ['utilisateur']


class ParametreInline(admin.TabularInline):
    model = Parametre
    extra = 0


@admin.register(Projet)
class ProjetAdmin(admin.ModelAdmin):
    list_display = ['code', 'libelle', 'bailleur', 'actif']
    list_filter = ['actif']
    search_fields = ['code', 'libelle', 'bailleur']
    inlines = [UtilisateurProjetInline, ParametreInline]


@admin.register(Parametre)
class ParametreAdmin(admin.ModelAdmin):
    list_display = ['cle', 'projet', 'valeur']
    list_filter = ['cle', 'projet']


class PieceJointeInline(admin.TabularInline):
    model = PieceJointe
    extra = 0
    readonly_fields = ['taille', 'type_mime', 'auteur', 'date_depot']


class RelanceInline(admin.TabularInline):
    model = Relance
    extra = 0


class SoumissionInline(admin.TabularInline):
    model = Soumission
    extra = 0
    fields = ['numero', 'date_envoi', 'date_reaction', 'issue', 'motif_rejet', 'auteur']


@admin.register(Dossier)
class DossierAdmin(admin.ModelAdmin):
    list_display = ['reference', 'projet', 'type', 'intitule', 'responsable', 'est_archive', 'date_expiration']
    list_filter = ['projet', 'type', 'est_archive']
    search_fields = ['reference', 'intitule']
    autocomplete_fields = ['responsable', 'auteur']
    date_hierarchy = 'date_publication'
    inlines = [SoumissionInline, PieceJointeInline, RelanceInline]
    readonly_fields = ['version', 'date_creation', 'date_modification']


@admin.register(EvenementDossier)
class EvenementDossierAdmin(admin.ModelAdmin):
    list_display = ['dossier', 'type_evenement', 'utilisateur', 'horodatage']
    list_filter = ['type_evenement']
    readonly_fields = [f.name for f in EvenementDossier._meta.fields]

    def has_add_permission(self, request):
        return False

    def has_change_permission(self, request, obj=None):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

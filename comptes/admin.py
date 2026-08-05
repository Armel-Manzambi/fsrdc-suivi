from django.contrib import admin
from django.contrib.auth.admin import UserAdmin

from .models import Utilisateur


@admin.register(Utilisateur)
class UtilisateurAdmin(UserAdmin):
    model = Utilisateur
    ordering = ['nom_complet']
    list_display = ['email', 'nom_complet', 'role', 'is_active', 'last_login']
    list_filter = ['role', 'is_active']
    search_fields = ['email', 'nom_complet']
    fieldsets = (
        (None, {'fields': ('email', 'password')}),
        ('Informations personnelles', {'fields': ('nom_complet',)}),
        ('Rôle et accès', {'fields': ('role', 'is_active', 'is_staff', 'is_superuser', 'groups', 'user_permissions')}),
        ('Notifications', {'fields': ('notifications_actives',)}),
        ('Dates', {'fields': ('last_login', 'date_creation')}),
    )
    add_fieldsets = (
        (None, {
            'classes': ('wide',),
            'fields': ('email', 'nom_complet', 'role', 'password1', 'password2'),
        }),
    )
    readonly_fields = ['date_creation', 'last_login']

from django.contrib.auth.base_user import AbstractBaseUser, BaseUserManager
from django.contrib.auth.models import PermissionsMixin
from django.db import models


class UtilisateurManager(BaseUserManager):
    use_in_migrations = True

    def _creer_utilisateur(self, email, password, **extra_fields):
        if not email:
            raise ValueError("L'adresse e-mail est obligatoire.")
        email = self.normalize_email(email)
        utilisateur = self.model(email=email, **extra_fields)
        utilisateur.set_password(password)
        utilisateur.save(using=self._db)
        return utilisateur

    def create_user(self, email, password=None, **extra_fields):
        extra_fields.setdefault('is_staff', False)
        extra_fields.setdefault('is_superuser', False)
        extra_fields.setdefault('role', Utilisateur.Role.LECTEUR)
        return self._creer_utilisateur(email, password, **extra_fields)

    def create_superuser(self, email, password=None, **extra_fields):
        extra_fields.setdefault('is_staff', True)
        extra_fields.setdefault('is_superuser', True)
        extra_fields.setdefault('role', Utilisateur.Role.ADMIN)
        if extra_fields.get('is_staff') is not True:
            raise ValueError("Un superutilisateur doit avoir is_staff=True.")
        if extra_fields.get('is_superuser') is not True:
            raise ValueError("Un superutilisateur doit avoir is_superuser=True.")
        return self._creer_utilisateur(email, password, **extra_fields)


class Utilisateur(AbstractBaseUser, PermissionsMixin):
    """
    Utilisateur applicatif. Le rôle détermine la portée (§3) ; pour PROJET et
    LECTEUR, la portée précise vient de la relation N-N UtilisateurProjet
    (définie dans l'app suivi pour éviter une dépendance circulaire).
    """

    class Role(models.TextChoices):
        ADMIN = 'ADMIN', 'Administrateur'
        COORDINATION = 'COORDINATION', 'Coordination'
        PROJET = 'PROJET', 'Projet'
        LECTEUR = 'LECTEUR', 'Lecteur'

    email = models.EmailField('adresse e-mail', unique=True)
    nom_complet = models.CharField('nom complet', max_length=150)
    role = models.CharField('rôle', max_length=20, choices=Role.choices, default=Role.LECTEUR)
    is_active = models.BooleanField('actif', default=True)
    is_staff = models.BooleanField('accès admin Django', default=False)
    notifications_actives = models.BooleanField(
        'recevoir les notifications par e-mail', default=True
    )
    date_creation = models.DateTimeField('créé le', auto_now_add=True)

    objects = UtilisateurManager()

    USERNAME_FIELD = 'email'
    REQUIRED_FIELDS = ['nom_complet']

    class Meta:
        verbose_name = 'utilisateur'
        verbose_name_plural = 'utilisateurs'
        ordering = ['nom_complet']

    def __str__(self):
        return f'{self.nom_complet} <{self.email}>'

    def a_portee_totale(self):
        """ADMIN et COORDINATION voient tous les projets (§3)."""
        return self.role in (self.Role.ADMIN, self.Role.COORDINATION)

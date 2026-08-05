from django.conf import settings
from django.db import models


def chemin_piece_jointe(instance, nom_fichier):
    return f'dossiers/{instance.dossier.projet.code}/{instance.dossier_id}/{nom_fichier}'


class Projet(models.Model):
    code = models.CharField('code', max_length=20, unique=True, help_text="Sigle unique, ex. PAGDC.")
    libelle = models.CharField('libellé complet', max_length=255)
    bailleur = models.CharField('bailleur', max_length=255)
    actif = models.BooleanField('actif', default=True)
    date_creation = models.DateTimeField('créé le', auto_now_add=True)

    class Meta:
        verbose_name = 'projet'
        verbose_name_plural = 'projets'
        ordering = ['code']

    def __str__(self):
        return f'{self.code} — {self.libelle}'


class UtilisateurProjet(models.Model):
    """Portée d'accès des rôles PROJET et LECTEUR (relation N-N, §3)."""

    utilisateur = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.CASCADE, related_name='projets_attribues'
    )
    projet = models.ForeignKey(Projet, on_delete=models.CASCADE, related_name='utilisateurs_attribues')
    date_attribution = models.DateTimeField('attribué le', auto_now_add=True)

    class Meta:
        verbose_name = "attribution d'un utilisateur à un projet"
        verbose_name_plural = 'attributions utilisateur ↔ projet'
        constraints = [
            models.UniqueConstraint(fields=['utilisateur', 'projet'], name='unique_utilisateur_projet')
        ]

    def __str__(self):
        return f'{self.utilisateur} ↔ {self.projet}'


class Parametre(models.Model):
    """
    Paramètre clé/valeur, globale ou surchargée par projet (§6).
    Résolution : valeur du projet si définie, sinon valeur globale.
    """

    class Cle(models.TextChoices):
        DELAI_AVANT_EVALUATION = 'DELAI_AVANT_EVALUATION', "Délai avant évaluation (jours)"
        DELAI_RELANCE_BAILLEUR = 'DELAI_RELANCE_BAILLEUR', 'Délai de relance du bailleur (jours)'
        PREAVIS_EXPIRATION = 'PREAVIS_EXPIRATION', "Préavis d'alerte avant expiration (jours)"
        DELAI_CORRECTION_RESOUMISSION = (
            'DELAI_CORRECTION_RESOUMISSION',
            'Délai de correction et resoumission après un rejet (jours)',
        )
        HEURE_ENVOI_RESUME = 'HEURE_ENVOI_RESUME', 'Heure d’envoi du résumé quotidien (HH:MM)'
        DESTINATAIRES_DEFAUT = 'DESTINATAIRES_DEFAUT', 'Destinataires par défaut (e-mails séparés par virgule)'
        RAPPELS_AVANT_EXPIRATION = (
            'RAPPELS_AVANT_EXPIRATION',
            'Rappels avant expiration (jours, séparés par virgule — ex. 30,15,7)',
        )

    cle = models.CharField('clé', max_length=50, choices=Cle.choices)
    valeur = models.CharField('valeur', max_length=255)
    projet = models.ForeignKey(
        Projet, on_delete=models.CASCADE, null=True, blank=True, related_name='parametres',
        help_text='Laisser vide pour une valeur globale.',
    )

    class Meta:
        verbose_name = 'paramètre'
        verbose_name_plural = 'paramètres'
        constraints = [
            models.UniqueConstraint(fields=['cle', 'projet'], name='unique_cle_par_portee')
        ]

    def __str__(self):
        portee = self.projet.code if self.projet else 'global'
        return f'{self.get_cle_display()} ({portee}) = {self.valeur}'


class Dossier(models.Model):
    class Type(models.TextChoices):
        APPEL_OFFRES = 'APPEL_OFFRES', "Appel d'offres"
        OFFRE_EMPLOI = 'OFFRE_EMPLOI', "Offre d'emploi"
        AMI = 'AMI', "Avis à manifestation d'intérêt"
        CONSULTATION = 'CONSULTATION', 'Consultation'
        AUTRE = 'AUTRE', 'Autre'

    class Issue(models.TextChoices):
        VALIDE = 'VALIDE', 'Validé'
        OBSERVATIONS = 'OBSERVATIONS', 'Validé avec observations'
        REJETE = 'REJETE', 'Rejeté'

    projet = models.ForeignKey(Projet, on_delete=models.PROTECT, related_name='dossiers')
    type = models.CharField('type', max_length=20, choices=Type.choices)
    intitule = models.CharField('intitulé', max_length=255)
    reference = models.CharField('référence', max_length=100)

    date_publication = models.DateField('date de publication', null=True, blank=True)
    date_expiration = models.DateField('date d’expiration', null=True, blank=True)
    date_fin_evaluation = models.DateField("date de fin d'évaluation", null=True, blank=True)

    # Le cycle avec le bailleur (envoi, réaction, issue) est porté par le modèle
    # Soumission : un dossier rejeté est corrigé puis **resoumis**, autant de
    # fois que nécessaire. Voir DECISIONS.md.

    responsable = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='dossiers_responsable', verbose_name='responsable assigné',
    )
    observations = models.TextField('observations', blank=True)

    est_archive = models.BooleanField('archivé', default=False)
    motif_archivage = models.CharField('motif d’archivage', max_length=255, blank=True)
    date_archivage = models.DateTimeField('archivé le', null=True, blank=True)
    archive_par = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='dossiers_archives',
    )

    auteur = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='dossiers_crees',
    )
    date_creation = models.DateTimeField('créé le', auto_now_add=True)
    date_modification = models.DateTimeField('modifié le', auto_now=True)

    # Verrouillage optimiste (§7.2.2) : incrémenté à chaque écriture, vérifié
    # par la vue avant d'accepter une modification concurrente.
    version = models.PositiveIntegerField('version', default=1)

    # Dernier statut d'alerte pour lequel une notification a été envoyée (§7.2.1).
    # Sert à ne prévenir qu'au **passage** en alerte, et non chaque jour : le
    # statut étant calculé, c'est le seul moyen de détecter une transition.
    alerte_notifiee = models.CharField('alerte notifiée', max_length=30, blank=True)
    date_alerte_notifiee = models.DateTimeField('alerte notifiée le', null=True, blank=True)

    class Meta:
        verbose_name = 'dossier'
        verbose_name_plural = 'dossiers'
        ordering = ['-date_creation']
        constraints = [
            models.UniqueConstraint(fields=['projet', 'reference'], name='unique_reference_par_projet')
        ]
        indexes = [
            models.Index(fields=['projet', 'type']),
            models.Index(fields=['responsable']),
            models.Index(fields=['date_expiration']),
            models.Index(fields=['est_archive']),
        ]

    def __str__(self):
        return f'[{self.projet.code}] {self.reference} — {self.intitule}'

    @property
    def soumission_courante(self):
        """
        Dernière soumission au bailleur, ou None si le dossier n'a jamais été
        transmis. Utiliser `prefetch_related('soumissions')` dans les listes :
        sans cela, chaque dossier déclenche une requête.
        """
        soumissions = list(self.soumissions.all())
        return max(soumissions, key=lambda s: s.numero) if soumissions else None


class Soumission(models.Model):
    """
    Une transmission du dossier au bailleur, et la réaction obtenue.

    Absent de la spécification, mais central dans l'outil Excel en service : un
    dossier rejeté est corrigé puis **resoumis**, et chaque cycle doit rester
    traçable (motif du rejet, délai de réaction propre à chaque soumission).
    L'Excel archivait ces cycles en texte libre ; ici ils sont exploitables.
    """

    dossier = models.ForeignKey(Dossier, on_delete=models.CASCADE, related_name='soumissions')
    numero = models.PositiveIntegerField('numéro de soumission', default=1)
    date_envoi = models.DateField('date d’envoi au bailleur')
    date_reaction = models.DateField('date de réaction du bailleur', null=True, blank=True)
    issue = models.CharField(
        'issue', max_length=20, choices=Dossier.Issue.choices, null=True, blank=True
    )
    motif_rejet = models.TextField('motif du rejet / observations du bailleur', blank=True)
    auteur = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.PROTECT, related_name='soumissions'
    )
    date_creation = models.DateTimeField('enregistrée le', auto_now_add=True)

    class Meta:
        verbose_name = 'soumission au bailleur'
        verbose_name_plural = 'soumissions au bailleur'
        ordering = ['dossier', 'numero']
        constraints = [
            models.UniqueConstraint(fields=['dossier', 'numero'], name='unique_numero_par_dossier')
        ]

    def __str__(self):
        return f'{self.dossier.reference} — soumission n°{self.numero}'

    @property
    def delai_reaction(self):
        """Nombre de jours entre l'envoi et la réaction, si elle est arrivée."""
        if self.date_reaction is None:
            return None
        return (self.date_reaction - self.date_envoi).days

    @property
    def est_rejetee(self):
        return self.issue == Dossier.Issue.REJETE


class PieceJointe(models.Model):
    dossier = models.ForeignKey(Dossier, on_delete=models.CASCADE, related_name='pieces_jointes')
    fichier = models.FileField('fichier', upload_to=chemin_piece_jointe)
    nom_fichier = models.CharField('nom du fichier', max_length=255)
    taille = models.PositiveIntegerField('taille (octets)')
    type_mime = models.CharField('type MIME', max_length=100)
    auteur = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    date_depot = models.DateTimeField('déposé le', auto_now_add=True)

    class Meta:
        verbose_name = 'pièce jointe'
        verbose_name_plural = 'pièces jointes'
        ordering = ['-date_depot']

    def __str__(self):
        return self.nom_fichier


class EvenementDossier(models.Model):
    """Journal d'audit (§4, §7.2.3) — écrit automatiquement, jamais modifié à la main."""

    class TypeEvenement(models.TextChoices):
        CREATION = 'CREATION', 'Création'
        MODIFICATION = 'MODIFICATION', 'Modification'
        TRANSMISSION = 'TRANSMISSION', 'Transmission au bailleur'
        REACTION_BAILLEUR = 'REACTION_BAILLEUR', 'Réaction du bailleur enregistrée'
        RELANCE = 'RELANCE', 'Relance'
        RESOUMISSION = 'RESOUMISSION', 'Resoumission après rejet'
        ARCHIVAGE = 'ARCHIVAGE', 'Archivage'
        DESARCHIVAGE = 'DESARCHIVAGE', 'Désarchivage'
        PIECE_JOINTE_AJOUTEE = 'PIECE_JOINTE_AJOUTEE', 'Pièce jointe ajoutée'
        PIECE_JOINTE_SUPPRIMEE = 'PIECE_JOINTE_SUPPRIMEE', 'Pièce jointe supprimée'

    dossier = models.ForeignKey(Dossier, on_delete=models.CASCADE, related_name='evenements')
    utilisateur = models.ForeignKey(
        settings.AUTH_USER_MODEL, on_delete=models.SET_NULL, null=True, related_name='evenements'
    )
    type_evenement = models.CharField('type', max_length=30, choices=TypeEvenement.choices)
    valeurs_avant = models.JSONField('valeurs avant', null=True, blank=True)
    valeurs_apres = models.JSONField('valeurs après', null=True, blank=True)
    horodatage = models.DateTimeField('le', auto_now_add=True)

    class Meta:
        verbose_name = 'événement de dossier'
        verbose_name_plural = 'journal des événements'
        ordering = ['-horodatage']
        indexes = [models.Index(fields=['dossier', '-horodatage'])]

    def __str__(self):
        return f'{self.get_type_evenement_display()} — {self.dossier} — {self.horodatage:%d/%m/%Y %H:%M}'


class RappelEnvoye(models.Model):
    """
    Trace d'un rappel secondaire déjà envoyé pour un dossier (§7.3).

    Les alertes de §5 signalent qu'une échéance est **dépassée** ; ces rappels
    préviennent en amont, à des jalons choisis (30, 15, 7 jours avant
    l'expiration). Sans mémoire, le rappel repartirait à chaque passage de la
    tâche planifiée et finirait ignoré — le même écueil que pour les alertes.

    La contrainte d'unicité (dossier, jours_avant) est ce qui garantit
    l'envoi unique ; supprimer ces lignes suffit à réarmer les rappels si la
    date d'expiration change.
    """

    dossier = models.ForeignKey(Dossier, on_delete=models.CASCADE, related_name='rappels')
    jours_avant = models.PositiveIntegerField('jalon (jours avant expiration)')
    date_expiration_visee = models.DateField(
        'date d’expiration au moment de l’envoi',
        help_text='Permet de réarmer le rappel si l’échéance est repoussée.',
    )
    date_envoi = models.DateTimeField('envoyé le', auto_now_add=True)

    class Meta:
        verbose_name = 'rappel envoyé'
        verbose_name_plural = 'rappels envoyés'
        ordering = ['dossier', '-jours_avant']
        constraints = [
            models.UniqueConstraint(
                fields=['dossier', 'jours_avant'], name='unique_rappel_par_jalon'
            )
        ]

    def __str__(self):
        return f'{self.dossier.reference} — rappel J-{self.jours_avant}'


class OffreDetectee(models.Model):
    """
    Offre publiée sur le site institutionnel, détectée automatiquement.

    Le site expose les offres publiées via une API, mais **sans le projet ni la
    référence interne** — deux informations obligatoires côté suivi. Une
    création automatique de dossier supposerait donc de les inventer, ce qui est
    exclu dans un outil de passation de marchés.

    Les détections attendent donc un rattachement humain : l'agent choisit le
    projet et saisit la référence, le reste est pré-rempli. Rien n'échappe au
    suivi, rien de faux n'y entre.
    """

    class Source(models.TextChoices):
        OFFRE_EMPLOI = 'JOB_OFFERS', 'Offres d’emploi du site'
        APPEL_OFFRES = 'TENDERS', 'Appels d’offres du site'

    class Etat(models.TextChoices):
        NOUVELLE = 'NOUVELLE', 'À rattacher'
        RATTACHEE = 'RATTACHEE', 'Rattachée à un dossier'
        IGNOREE = 'IGNOREE', 'Ignorée'

    source = models.CharField('source', max_length=20, choices=Source.choices)
    identifiant_externe = models.CharField(
        'identifiant sur le site', max_length=100,
        help_text='Identifiant fourni par l’API du site : sert à ne pas détecter '
                  'deux fois la même offre.',
    )

    titre = models.CharField('intitulé', max_length=500)
    description = models.TextField('description', blank=True)
    lieu = models.CharField('lieu', max_length=255, blank=True)
    date_publication = models.DateField('date de publication', null=True, blank=True)
    date_expiration = models.DateField('date limite', null=True, blank=True)
    url_publique = models.URLField('page publique', blank=True)
    donnees_brutes = models.JSONField('données reçues', default=dict, blank=True)

    etat = models.CharField('état', max_length=20, choices=Etat.choices, default=Etat.NOUVELLE)
    dossier = models.ForeignKey(
        Dossier, on_delete=models.SET_NULL, null=True, blank=True,
        related_name='offres_detectees', verbose_name='dossier rattaché',
    )
    motif_ignoree = models.CharField('motif', max_length=255, blank=True)

    date_detection = models.DateTimeField('détectée le', auto_now_add=True)
    date_derniere_vue = models.DateTimeField('vue pour la dernière fois le', auto_now=True)
    # Signalé quand la date limite change sur le site après rattachement : le
    # dossier suivi ne correspondrait plus à ce qui est publié.
    divergence = models.CharField('divergence constatée', max_length=255, blank=True)

    class Meta:
        verbose_name = 'offre détectée sur le site'
        verbose_name_plural = 'offres détectées sur le site'
        ordering = ['-date_publication', '-date_detection']
        constraints = [
            models.UniqueConstraint(
                fields=['source', 'identifiant_externe'], name='unique_offre_externe'
            )
        ]
        indexes = [models.Index(fields=['etat'])]

    def __str__(self):
        return f'[{self.get_source_display()}] {self.titre[:60]}'

    @property
    def type_dossier_suggere(self):
        return (
            Dossier.Type.OFFRE_EMPLOI
            if self.source == self.Source.OFFRE_EMPLOI
            else Dossier.Type.APPEL_OFFRES
        )


class Relance(models.Model):
    class Canal(models.TextChoices):
        EMAIL = 'EMAIL', 'E-mail'
        COURRIER = 'COURRIER', 'Courrier'
        REUNION = 'REUNION', 'Réunion'

    dossier = models.ForeignKey(Dossier, on_delete=models.CASCADE, related_name='relances')
    date = models.DateField('date')
    canal = models.CharField('canal', max_length=20, choices=Canal.choices)
    auteur = models.ForeignKey(settings.AUTH_USER_MODEL, on_delete=models.PROTECT)
    commentaire = models.TextField('commentaire', blank=True)

    class Meta:
        verbose_name = 'relance'
        verbose_name_plural = 'relances'
        ordering = ['-date']

    def __str__(self):
        return f'Relance {self.get_canal_display()} — {self.dossier} — {self.date:%d/%m/%Y}'

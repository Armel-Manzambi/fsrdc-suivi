"""
Exports Excel et PDF des listes et du tableau de bord (§7.1).

Les deux formats partent du **même jeu de dossiers déjà filtré par la portée**
que l'écran correspondant : un export ne doit jamais révéler plus que ce que
l'utilisateur peut consulter. Les vues passent donc le résultat de
`selecteurs.dossiers_filtres()`, elles ne réinterrogent pas la base.

Le PDF est produit par ReportLab, en Python pur : aucune bibliothèque système
requise, donc un comportement identique en développement et en production —
condition pour que ces exports soient réellement testés (voir DECISIONS.md).
"""

import io
from datetime import date

from django.utils import timezone
from openpyxl import Workbook
from openpyxl.styles import Alignment, Border, Font, PatternFill, Side
from openpyxl.utils import get_column_letter
from reportlab.lib import colors
from reportlab.lib.enums import TA_RIGHT
from reportlab.lib.pagesizes import A4, landscape
from reportlab.lib.styles import ParagraphStyle, getSampleStyleSheet
from reportlab.lib.units import mm
from reportlab.platypus import PageBreak, Paragraph, SimpleDocTemplate, Spacer, Table, TableStyle

from suivi.statuts import LIBELLES

# Identité visuelle FSRDC (§8), reprise dans les documents exportés.
BLEU = colors.HexColor('#1F4E9C')
BLEU_CLAIR = colors.HexColor('#EAF0FA')
JAUNE = colors.HexColor('#F5C400')
GRIS = colors.HexColor('#5A5A5A')
BORDURE = colors.HexColor('#D4D8DE')

COLONNES = [
    ('Référence', 'reference', 22),
    ('Projet', 'projet', 10),
    ('Type', 'type', 16),
    ('Intitulé', 'intitule', 48),
    ('Publication', 'publication', 13),
    ('Expiration', 'expiration', 13),
    ('Statut', 'statut', 26),
    ('Responsable', 'responsable', 26),
]


def _valeurs(dossier):
    """Une ligne d'export à partir d'un dossier déjà décoré de son statut."""
    return {
        'reference': dossier.reference,
        'projet': dossier.projet.code,
        'type': dossier.get_type_display(),
        'intitule': dossier.intitule,
        'publication': dossier.date_publication,
        'expiration': dossier.date_expiration,
        'statut': getattr(dossier, 'statut_libelle', LIBELLES.get(getattr(dossier, 'statut', ''), '')),
        'responsable': dossier.responsable.nom_complet if dossier.responsable_id else 'Non assigné',
    }


def _date_fr(valeur):
    return valeur.strftime('%d/%m/%Y') if isinstance(valeur, date) else ''


def nom_de_fichier(prefixe, extension):
    """Nom horodaté : un export daté est exploitable, un export anonyme non."""
    return f'{prefixe}_{timezone.localdate():%Y-%m-%d}.{extension}'


# --- Excel ------------------------------------------------------------------


def exporter_dossiers_excel(dossiers, filtres_appliques=None):
    """Classeur Excel de la liste filtrée. Renvoie les octets du fichier."""
    classeur = Workbook()
    feuille = classeur.active
    feuille.title = 'Dossiers'

    titre = Font(bold=True, size=13, color='1F4E9C')
    entete = Font(bold=True, color='FFFFFF')
    fond_entete = PatternFill('solid', fgColor='1F4E9C')
    bordure = Border(bottom=Side(style='thin', color='D4D8DE'))

    feuille['A1'] = 'FSRDC — Suivi des appels d’offres et offres d’emploi'
    feuille['A1'].font = titre
    feuille['A2'] = f'État au {timezone.localdate():%d/%m/%Y}'
    feuille['A2'].font = Font(italic=True, color='5A5A5A')
    if filtres_appliques:
        feuille['A3'] = f'Filtres : {filtres_appliques}'
        feuille['A3'].font = Font(italic=True, size=9, color='5A5A5A')

    ligne_entetes = 5
    for colonne, (libelle, _, largeur) in enumerate(COLONNES, start=1):
        cellule = feuille.cell(ligne_entetes, colonne, libelle)
        cellule.font = entete
        cellule.fill = fond_entete
        cellule.alignment = Alignment(vertical='center')
        feuille.column_dimensions[get_column_letter(colonne)].width = largeur

    for index, dossier in enumerate(dossiers, start=ligne_entetes + 1):
        valeurs = _valeurs(dossier)
        for colonne, (_, cle, _) in enumerate(COLONNES, start=1):
            valeur = valeurs[cle]
            cellule = feuille.cell(index, colonne)
            if isinstance(valeur, date):
                # Date réelle et non chaîne : le classeur reste triable et
                # filtrable dans Excel, ce qu'une date en texte interdirait.
                cellule.value = valeur
                cellule.number_format = 'DD/MM/YYYY'
            else:
                cellule.value = valeur
            cellule.border = bordure
            cellule.alignment = Alignment(vertical='top', wrap_text=(cle == 'intitule'))

    feuille.freeze_panes = feuille.cell(ligne_entetes + 1, 1)
    feuille.auto_filter.ref = (
        f'A{ligne_entetes}:{get_column_letter(len(COLONNES))}'
        f'{max(ligne_entetes, ligne_entetes + len(dossiers))}'
    )

    flux = io.BytesIO()
    classeur.save(flux)
    return flux.getvalue()


def exporter_tableau_de_bord_excel(indicateurs):
    """Classeur du tableau de bord : indicateurs, statuts et projets."""
    classeur = Workbook()
    titre = Font(bold=True, size=13, color='1F4E9C')
    entete = Font(bold=True, color='FFFFFF')
    fond = PatternFill('solid', fgColor='1F4E9C')

    feuille = classeur.active
    feuille.title = 'Indicateurs'
    feuille['A1'] = 'FSRDC — Tableau de bord'
    feuille['A1'].font = titre
    feuille['A2'] = f'Situation au {timezone.localdate():%d/%m/%Y}'
    feuille['A2'].font = Font(italic=True, color='5A5A5A')
    feuille.column_dimensions['A'].width = 46
    feuille.column_dimensions['B'].width = 14

    mesures = [
        ('Dossiers enregistrés', indicateurs.total),
        ('Dossiers en alerte', indicateurs.en_alerte),
        ('Délai moyen d’évaluation après expiration (jours)', indicateurs.delai_moyen_evaluation),
        ('Délai moyen de réaction du bailleur (jours)', indicateurs.delai_moyen_reaction),
        ('Taux de dossiers validés (%)', indicateurs.taux_validation),
        ('Dossiers rejetés au moins une fois', indicateurs.dossiers_avec_rejet),
        ('Nombre moyen de soumissions par dossier transmis', indicateurs.soumissions_moyennes),
    ]
    for index, (libelle, valeur) in enumerate(mesures, start=4):
        feuille.cell(index, 1, libelle)
        feuille.cell(index, 2, valeur if valeur is not None else '—')

    statuts = classeur.create_sheet('Répartition par statut')
    statuts.column_dimensions['A'].width = 34
    statuts.column_dimensions['B'].width = 12
    for colonne, libelle in enumerate(['Statut', 'Dossiers'], start=1):
        cellule = statuts.cell(1, colonne, libelle)
        cellule.font = entete
        cellule.fill = fond
    for index, compteur in enumerate(indicateurs.repartition, start=2):
        statuts.cell(index, 1, compteur['libelle'])
        statuts.cell(index, 2, compteur['nombre'])

    projets = classeur.create_sheet('Répartition par projet')
    colonnes = ['Projet', 'Libellé', 'Dossiers', 'En alerte', 'Rejetés au moins une fois', 'Validés']
    largeurs = [12, 52, 12, 12, 26, 12]
    for colonne, (libelle, largeur) in enumerate(zip(colonnes, largeurs), start=1):
        cellule = projets.cell(1, colonne, libelle)
        cellule.font = entete
        cellule.fill = fond
        projets.column_dimensions[get_column_letter(colonne)].width = largeur
    for index, ligne in enumerate(indicateurs.par_projet, start=2):
        for colonne, valeur in enumerate(
            [ligne.code, ligne.libelle, ligne.dossiers, ligne.en_alerte, ligne.rejets, ligne.valides],
            start=1,
        ):
            projets.cell(index, colonne, valeur)

    flux = io.BytesIO()
    classeur.save(flux)
    return flux.getvalue()


# --- PDF --------------------------------------------------------------------


def _styles():
    base = getSampleStyleSheet()
    return {
        'titre': ParagraphStyle('titre', parent=base['Heading1'], fontSize=15,
                                textColor=BLEU, spaceAfter=2),
        'sous_titre': ParagraphStyle('sous_titre', parent=base['Normal'], fontSize=9,
                                     textColor=GRIS, spaceAfter=10),
        'section': ParagraphStyle('section', parent=base['Heading2'], fontSize=11,
                                  textColor=BLEU, spaceBefore=10, spaceAfter=5),
        'cellule': ParagraphStyle('cellule', parent=base['Normal'], fontSize=7.5, leading=9),
        'pied': ParagraphStyle('pied', parent=base['Normal'], fontSize=7,
                               textColor=GRIS, alignment=TA_RIGHT),
    }


def _pied_de_page(canevas, document):
    """Numérotation et mention d'origine sur chaque page."""
    canevas.saveState()
    canevas.setFont('Helvetica', 7)
    canevas.setFillColor(GRIS)
    largeur = document.pagesize[0]
    canevas.drawString(
        15 * mm, 10 * mm,
        'Fonds Social de la République Démocratique du Congo — document généré automatiquement',
    )
    canevas.drawRightString(largeur - 15 * mm, 10 * mm, f'Page {canevas.getPageNumber()}')
    canevas.setStrokeColor(JAUNE)
    canevas.setLineWidth(1.5)
    canevas.line(15 * mm, 13 * mm, largeur - 15 * mm, 13 * mm)
    canevas.restoreState()


def _document(flux, paysage=True):
    return SimpleDocTemplate(
        flux,
        pagesize=landscape(A4) if paysage else A4,
        leftMargin=15 * mm, rightMargin=15 * mm,
        topMargin=15 * mm, bottomMargin=18 * mm,
        title='FSRDC — Suivi des dossiers',
        author='Fonds Social de la République Démocratique du Congo',
    )


def _style_tableau(nombre_lignes):
    style = [
        ('BACKGROUND', (0, 0), (-1, 0), BLEU),
        ('TEXTCOLOR', (0, 0), (-1, 0), colors.white),
        ('FONTNAME', (0, 0), (-1, 0), 'Helvetica-Bold'),
        ('FONTSIZE', (0, 0), (-1, 0), 8),
        ('VALIGN', (0, 0), (-1, -1), 'TOP'),
        ('LINEBELOW', (0, 0), (-1, -1), 0.25, BORDURE),
        ('TOPPADDING', (0, 0), (-1, -1), 3),
        ('BOTTOMPADDING', (0, 0), (-1, -1), 3),
    ]
    # Alternance de fond : sur une liste dense, elle évite de sauter une ligne
    # en la parcourant du regard.
    for ligne in range(2, nombre_lignes + 1, 2):
        style.append(('BACKGROUND', (0, ligne), (-1, ligne), BLEU_CLAIR))
    return TableStyle(style)


def exporter_dossiers_pdf(dossiers, filtres_appliques=None):
    """Liste filtrée en PDF paysage. Renvoie les octets du fichier."""
    flux = io.BytesIO()
    document = _document(flux, paysage=True)
    styles = _styles()

    elements = [
        Paragraph('FSRDC — Suivi des appels d’offres et offres d’emploi', styles['titre']),
        Paragraph(
            f'État au {timezone.localdate():%d/%m/%Y} · '
            f'{len(dossiers)} dossier{"s" if len(dossiers) > 1 else ""}'
            + (f' · Filtres : {filtres_appliques}' if filtres_appliques else ''),
            styles['sous_titre'],
        ),
    ]

    if dossiers:
        donnees = [[Paragraph(f'<b>{libelle}</b>', styles['cellule']) for libelle, _, _ in COLONNES]]
        for dossier in dossiers:
            valeurs = _valeurs(dossier)
            donnees.append([
                Paragraph(
                    _date_fr(valeurs[cle]) if isinstance(valeurs[cle], date) else str(valeurs[cle]),
                    styles['cellule'],
                )
                for _, cle, _ in COLONNES
            ])

        largeurs = [largeur * mm * 0.92 for _, _, largeur in COLONNES]
        tableau = Table(donnees, colWidths=largeurs, repeatRows=1)
        tableau.setStyle(_style_tableau(len(dossiers)))
        elements.append(tableau)
    else:
        elements.append(Paragraph('Aucun dossier ne correspond aux critères.', styles['cellule']))

    document.build(elements, onFirstPage=_pied_de_page, onLaterPages=_pied_de_page)
    return flux.getvalue()


def exporter_tableau_de_bord_pdf(indicateurs):
    """Tableau de bord en PDF portrait : indicateurs, statuts et projets."""
    flux = io.BytesIO()
    document = _document(flux, paysage=False)
    styles = _styles()

    elements = [
        Paragraph('FSRDC — Tableau de bord', styles['titre']),
        Paragraph(f'Situation au {timezone.localdate():%d/%m/%Y}', styles['sous_titre']),
        Paragraph('Indicateurs de performance', styles['section']),
    ]

    def texte(valeur, suffixe=''):
        return '—' if valeur is None else f'{valeur}{suffixe}'

    mesures = [
        ('Dossiers enregistrés', str(indicateurs.total)),
        ('Dossiers en alerte', str(indicateurs.en_alerte)),
        ('Délai moyen d’évaluation après expiration', texte(indicateurs.delai_moyen_evaluation, ' j')),
        ('Délai moyen de réaction du bailleur', texte(indicateurs.delai_moyen_reaction, ' j')),
        ('Taux de dossiers validés', texte(indicateurs.taux_validation, ' %')),
        ('Dossiers rejetés au moins une fois', str(indicateurs.dossiers_avec_rejet)),
        ('Soumissions par dossier transmis', texte(indicateurs.soumissions_moyennes)),
    ]
    tableau = Table(
        [[Paragraph(f'<b>Indicateur</b>', styles['cellule']),
          Paragraph('<b>Valeur</b>', styles['cellule'])]]
        + [[Paragraph(libelle, styles['cellule']), Paragraph(valeur, styles['cellule'])]
           for libelle, valeur in mesures],
        colWidths=[120 * mm, 40 * mm],
    )
    tableau.setStyle(_style_tableau(len(mesures)))
    elements.append(tableau)

    elements.append(Paragraph('Répartition par statut', styles['section']))
    lignes = [c for c in indicateurs.repartition if c['nombre']]
    tableau_statuts = Table(
        [[Paragraph('<b>Statut</b>', styles['cellule']),
          Paragraph('<b>Dossiers</b>', styles['cellule'])]]
        + [[Paragraph(c['libelle'], styles['cellule']), Paragraph(str(c['nombre']), styles['cellule'])]
           for c in lignes],
        colWidths=[120 * mm, 40 * mm],
    )
    tableau_statuts.setStyle(_style_tableau(len(lignes)))
    elements.append(tableau_statuts)

    if indicateurs.par_projet:
        elements.append(Paragraph('Répartition par projet', styles['section']))
        entetes = ['Projet', 'Dossiers', 'En alerte', 'Rejetés', 'Validés']
        donnees = [[Paragraph(f'<b>{e}</b>', styles['cellule']) for e in entetes]]
        for ligne in indicateurs.par_projet:
            donnees.append([
                Paragraph(str(v), styles['cellule'])
                for v in (ligne.code, ligne.dossiers, ligne.en_alerte, ligne.rejets, ligne.valides)
            ])
        tableau_projets = Table(donnees, colWidths=[40 * mm, 30 * mm, 30 * mm, 30 * mm, 30 * mm])
        tableau_projets.setStyle(_style_tableau(len(indicateurs.par_projet)))
        elements.append(tableau_projets)

    document.build(elements, onFirstPage=_pied_de_page, onLaterPages=_pied_de_page)
    return flux.getvalue()

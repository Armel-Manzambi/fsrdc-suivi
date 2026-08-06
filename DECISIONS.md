# Journal des décisions d'architecture

Ce document consigne les décisions prises et leur justification, comme demandé
par la spécification (§10). Il est mis à jour à chaque étape.

## Étape 1 — Socle

### Emplacement du projet

Le dépôt Git initial de la machine (`C:\Users\armel\OneDrive\Documents`) couvre
tout le dossier personnel de l'utilisateur, contient des dizaines de fichiers
sans rapport avec le projet, et pointe déjà vers un remote GitHub
(`portail-fsrdc-html`). Le projet est donc initialisé dans un dépôt Git
indépendant à `C:\fsrdc-suivi`, hors de tout dossier synchronisé OneDrive —
ce dernier point compte aussi en pratique : OneDrive tend à verrouiller ou
ralentir la synchronisation de dossiers volumineux et changeants comme
`.venv/`, `media/` ou un volume Docker de PostgreSQL.
Décision validée avec l'utilisateur.

### Pile technique : Django + PostgreSQL + templates + HTMX

Conformément à la spec (§9), le critère de départage est « qui maintiendra
l'application dans deux ans, et avec quelles compétences ». Le contexte
observé (macro VBA développée en interne, un « Chargé du Numérique » unique
plutôt généraliste que développeur dédié) favorise Django :

- l'admin Django fournit gratuitement la gestion des comptes, projets et
  paramètres (§7.1) — une fonctionnalité entière de la spec sans code
  supplémentaire ;
- les tâches planifiées (§7.2.1, la fonctionnalité la plus importante du
  projet) sont natives à l'écosystème Django (management commands + cron/
  Celery beat) plutôt qu'une brique à opérer séparément ;
- moins de JavaScript à maintenir pour un futur mainteneur non spécialisé
  front-end ;
- rendu serveur + HTMX = pages plus légères qu'un bundle SPA, ce qui sert
  directement l'exigence de connectivité limitée (§8).

### Modèle utilisateur

`Utilisateur` (app `comptes`) remplace le modèle Django par défaut : l'e-mail
est l'identifiant de connexion (pas de username séparé), conformément à §4.
Hasher Argon2id en tête de `PASSWORD_HASHERS` (§8).

### Statut du dossier : non stocké

`Dossier` ne contient aucun champ `statut`. Le calcul (§5) sera implémenté à
l'étape 3 comme fonction pure `calculer_statut()`, appelée à la demande. Vu le
volume attendu (dossiers d'un fonds, pas des millions de lignes), calculer à
la volée plutôt que de maintenir une colonne dérivée évite un risque
d'incohérence sans coût de performance réel à cette échelle.

### Règle de bordure sur la date d'expiration — tranchée avec l'utilisateur

Le texte littéral de la spec (§5, étapes 6-7) laisse un dossier en
« EXPIRE BIENTÔT » le jour même de son expiration, et ne bascule en
« EXPIRÉ, DÉLAI EN COURS » que le lendemain. Question posée à l'utilisateur :
**le jour exact de l'expiration compte désormais comme EXPIRÉ** (comparaison
`>=` au lieu de `>` à l'étape 6). À appliquer dans `calculer_statut()` à
l'étape 3, avec un test unitaire sur cette borne précise.

### Couleur manquante pour les dossiers rejetés — signalé, pas encore résolu

L'étape 1 du calcul de statut (§5) peut produire l'issue `REJETE` ou
`OBSERVATIONS`, mais la palette de couleurs de §5 ne prévoit qu'une couleur
« vert = validé » pour cette branche. Un dossier rejeté afficherait donc la
même couleur qu'un dossier validé sans réserve. **Point ouvert** : décider
d'une couleur distincte pour `REJETE` avant l'implémentation du tableau de
bord (étape 4). Un dossier de démonstration (`AO-2026-002`) illustre
volontairement ce cas.

### Paramètres (§6) : table clé/valeur générique

`Parametre` suit la structure décrite en §4 (clé, valeur, portée) plutôt que
d'ajouter des colonnes ad hoc sur `Projet`. La fonction de résolution
« valeur du projet si définie, sinon valeur globale » sera écrite à l'étape 3,
utilisée à la fois par `calculer_statut()` et par les notifications.

### Limitation des tentatives de connexion — reportée à l'étape 2

`django-axes` (ou équivalent) sera câblé à l'étape 2 (Authentification), en
même temps que les vues de connexion. Aucune dépendance à moitié configurée
n'a été laissée dans `settings.py` à cette étape.

### Environnement de vérification local

Ni Docker ni PostgreSQL ni `psql` ne sont disponibles dans le bac à sable où
ce socle a été développé. `Dockerfile`, `docker-compose.yml` et
`docker/entrypoint.sh` ont donc été écrits mais **pas encore construits ni
exécutés** — à valider en priorité au premier lancement réel, avant l'étape 2.
Les migrations et le jeu de démonstration ont en revanche été testés
localement contre SQLite (fichier temporaire, jamais committé) uniquement
pour vérifier la cohérence des modèles ; SQLite n'est pas la cible et ne le
sera jamais — PostgreSQL reste la seule base supportée en configuration
(`DATABASE_URL` obligatoire, §9).

L'image Docker cible Python 3.12 (`python:3.12-slim`), plus conservatrice et
mieux couverte par l'écosystème Debian que le 3.14 utilisé localement dans ce
bac à sable pour le développement.

### `requirements.txt` : dépendances directes seulement

Le fichier liste les paquets réellement importés par le projet, pas un
`pip freeze` complet — plus lisible, et `pip` résout les sous-dépendances
(asgiref, cffi, etc.) automatiquement à l'installation.

## Étape 2 — Authentification, rôles et portée par projet

### `comptes/permissions.py` : point de vérité unique de la portée

La spec exige que le filtrage par projet soit appliqué côté serveur, dans les
requêtes, et jamais par un masquage d'interface (§3). Pour que cette règle
soit vérifiable plutôt que déclarative, toutes les décisions de portée passent
par un seul module. Les vues n'écrivent jamais leur propre filtre : elles
partent de `dossiers_visibles(user)` ou `projets_visibles(user)`.

Corollaire retenu : un dossier hors portée renvoie **404 et non 403**.
Un 403 confirmerait à l'utilisateur que la référence existe dans un projet
auquel il n'a pas accès ; le 404 ne révèle rien.

### Comptes désactivés

`projets_visibles()` et `peut_ecrire()` renvoient vide/faux pour un compte
`is_active=False`, en plus du blocage de connexion assuré par Django. Ces
fonctions servent aussi à la sélection des destinataires de notifications
(étape 5), où aucune session n'est impliquée : la vérification ne pouvait donc
pas reposer uniquement sur l'authentification.

### Rôles à portée totale et attributions de projets

Lorsqu'un compte passe à ADMIN ou COORDINATION, ses lignes `UtilisateurProjet`
sont supprimées. Conserver des attributions pour un rôle qui voit déjà tout
afficherait dans l'interface une restriction qui n'existe pas, et deviendrait
piégeux si le compte repassait plus tard à un rôle restreint.

### Réinitialisation de mot de passe : par l'administrateur, sans e-mail

La spec demande une « réinitialisation par l'administrateur » (§8). Le flux
classique par lien e-mail a été écarté : il suppose une remise d'e-mail fiable
et immédiate, hypothèse fragile dans le contexte de connectivité décrit en §8,
et il n'apporte rien ici puisque l'administrateur est joignable en interne.
L'administrateur définit donc un mot de passe provisoire qu'il communique
directement. L'interface le rappelle explicitement.

### Verrouillage des tentatives de connexion : deux réglages non évidents

`django-axes` est configuré avec `AXES_LOCKOUT_PARAMETERS = [['ip_address',
'username']]` — liste **imbriquée**, qui impose la combinaison (IP ET
identifiant). Une liste plate signifierait « IP OU identifiant » :

- verrouiller sur l'IP seule bloquerait tous les agents du Fonds ensemble,
  puisqu'ils sortent vraisemblablement derrière une même adresse publique ;
- verrouiller sur l'identifiant seul permettrait à un tiers de bloquer
  volontairement le compte d'un collègue.

Second réglage, découvert en écrivant les tests : axes déduit
`AXES_USERNAME_FORM_FIELD` du `USERNAME_FIELD` du modèle utilisateur, soit
`email` chez nous, alors que le champ POST de `AuthenticationForm` s'appelle
`username`. Sans `AXES_USERNAME_FORM_FIELD = 'username'`, axes n'associait
aucun identifiant aux tentatives (`username` à NULL en base) et le
verrouillage retombait de fait sur l'IP seule — précisément le comportement
que le réglage précédent visait à écarter. Les deux points sont couverts par
`comptes/tests/test_verrouillage.py`.

Contrepartie assumée : le verrouillage étant lié au poste, il ne suit pas un
attaquant qui changerait d'adresse IP. Pour une application interne, la
protection contre le blocage collectif prime sur ce cas.

### Contrainte métier : rôle restreint sans projet

Un compte `PROJET` ou `LECTEUR` sans aucun projet attribué serait
silencieusement aveugle — connecté, mais ne voyant rien, sans message
explicatif. Le formulaire de création/modification refuse donc cette
situation. La contrainte est portée par le formulaire et non par la base,
car l'ordre d'écriture (création de l'utilisateur puis des attributions)
rend une contrainte d'intégrité impraticable.

### HTMX : introduit à l'étape 3, pas avant

La pile retenue prévoit HTMX (§9), mais les écrans de l'étape 2 sont de
simples formulaires POST qui n'en ont aucun besoin. La bibliothèque sera
ajoutée — servie localement et non depuis un CDN, pour la contrainte de
connectivité de §8 — quand la liste des dossiers en aura l'usage réel.

### CSS : feuille unique, sans framework (étape 2, complété à l'étape 3)

Aucun framework CSS n'est utilisé. La spec impose des pages légères sur
liaison lente (§8) et une sobriété institutionnelle ; une feuille unique
d'environ 300 lignes couvre le besoin sans imposer un téléchargement de
plusieurs centaines de kilo-octets ni une dépendance à maintenir.

Les teintes de statut sont volontairement assombries par rapport aux couleurs
vives de l'outil Excel (§5) : le jaune et l'orange purs ne donnent pas un
contraste suffisant avec du texte foncé (§8, accessibilité). Les couleurs
restent identifiables et l'association statut → couleur est préservée.

## Étape 3 — Dossiers, calcul du statut, journal d'audit

### `calculer_statut()` : fonction pure, sans accès base ni horloge

La date du jour et les délais sont **passés en arguments**. C'est ce qui permet
de tester chaque borne exacte sans manipuler l'horloge système, et garantit que
la liste, le tableau de bord, les exports et les notifications appliquent
littéralement le même code (§5). Le statut n'est jamais stocké : le matérialiser
en colonne serait une invitation à le désynchroniser des dates.

### Trois statuts que la palette de §5 ne couvrait pas

La spec donne six couleurs pour huit branches, et la branche « réaction du
bailleur reçue » y est entièrement verte. Choix retenus, à valider :

- **Rejeté** : rouge sombre distinct. Afficher un rejet en vert, sur un tableau
  de bord destiné à la hiérarchie, serait trompeur. **Point signalé dès
  l'étape 1, toujours ouvert.**
- **Validé avec observations** : teinte olive, entre le vert et l'ambre.
- **À transmettre au bailleur** : orange sombre — une action est attendue de
  notre côté, mais ce statut ne déclenche pas de notification, §5 ne le
  classant pas parmi les alertes.
- **À compléter** : gris, comme les autres états neutres.

`STATUTS_ALERTE` reste strictement limité aux deux statuts que §5 marque comme
tels ; c'est la source unique qu'utilisera la tâche planifiée de l'étape 5.

### Résolution des délais : un résolveur chargé en une requête

`ResolveurDelais` charge tous les `Parametre` d'un coup et résout ensuite en
mémoire. Une résolution naïve produirait une requête par dossier sur la liste et
le tableau de bord. Un test (`assertNumQueries`) verrouille ce comportement.
Une valeur non numérique saisie en base est ignorée au profit du défaut plutôt
que de faire échouer l'écran entier.

### Filtrer sur un statut qui n'existe pas en base

C'est le compromis le plus discutable de cette étape. Le statut dépend des dates
**et** des délais propres à chaque projet ; le traduire en expressions SQL
reviendrait à réécrire §5 une seconde fois, avec le risque que les deux
implémentations divergent — ce que la spec interdit explicitement.

Le filtre calcule donc les statuts en Python, puis convertit le résultat en
filtre sur les identifiants, de sorte que tri et pagination restent gérés par la
base. Coût : une lecture des dossiers correspondant aux autres filtres, limitée
aux seules colonnes utiles. À l'échelle du Fonds (quelques milliers de dossiers
au plus) c'est sans conséquence. Au-delà, il faudrait matérialiser le statut et
accepter le risque de désynchronisation — à ne faire que sur constat de lenteur
réelle, pas par anticipation.

### Verrouillage optimiste : écriture conditionnelle, pas comparaison en Python

`UPDATE ... WHERE version = version_attendue` : la base arbitre. Comparer les
versions en Python laisserait passer deux enregistrements simultanés, chacun
ayant lu la même version avant que l'autre n'écrive. Le message d'erreur indique
à l'utilisateur que **rien n'a été enregistré** et ce qu'il doit faire — la spec
exige un message clair, pas seulement l'absence d'écrasement (§7.2.2).

### Journal d'audit écrit par le code applicatif, pas par un signal

Un `post_save` ne connaît ni l'utilisateur à l'origine du changement, ni la
nature métier de l'action. Le journal qualifie donc les modifications :
renseigner une date d'envoi au bailleur est enregistré comme « Transmission »,
pas comme une modification quelconque, et l'historique se lit comme le récit du
cycle de vie du dossier. Contrepartie : l'appel doit être explicite dans chaque
vue — les tests vérifient qu'il l'est. Aucun événement n'est créé si rien n'a
changé, pour ne pas noyer l'historique.

Les clés étrangères sont journalisées sous forme lisible (code projet, nom du
responsable) plutôt que par identifiant : un journal d'audit doit rester
compréhensible même si l'objet lié est renommé ou supprimé plus tard.

### Contrôles de chronologie : toute la chaîne, pas seulement §7.1

La spec ne demande explicitement que « expiration postérieure à la publication ».
Les mêmes contrôles ont été appliqués à toute la chaîne du cycle de vie
(évaluation ≥ expiration, envoi ≥ évaluation, réaction ≥ envoi, issue seulement
après réaction). Une saisie incohérente sur ces dates fausserait directement le
calcul du statut, donc les alertes — l'objet même de l'application.

Ajout non demandé : les dates à plus de dix ans d'écart sont refusées. C'est la
faute de frappe la plus courante sur l'année, et elle passerait sinon inaperçue
tout en produisant un statut aberrant.

### HTMX en amélioration progressive uniquement

Le formulaire de filtres est un `<form method="get">` qui fonctionne
intégralement sans JavaScript. HTMX ne fait que remplacer le rechargement
complet par la mise à jour du seul tableau. Sur une liaison lente ou coupée
(§8), l'écran reste utilisable ; la bibliothèque (50 Ko) est servie depuis le
projet et non depuis un CDN, pour ne dépendre d'aucun tiers.

### Le design, et ce qu'il privilégie

Un chargé de passation ouvre la liste pour répondre à une seule question :
« qu'est-ce qui demande une action aujourd'hui ? ». La liste est donc dense
(pas de cartes aérées), et le statut est porté **trois fois** : couleur de la
bordure gauche de la ligne, pastille colorée, et libellé écrit. La redondance
est délibérée — la couleur seule exclurait les utilisateurs daltoniens et ne
survivrait pas à une impression en noir et blanc, or ces listes sont destinées
à être transmises à la hiérarchie (§2.5, §8).

Les compteurs du tableau de bord sont des liens vers la liste pré-filtrée : le
chemin entre « je vois qu'il y a 3 dossiers à relancer » et « je vois lesquels »
ne doit pas passer par une ressaisie de filtres.

### Logo institutionnel : extrait des sources officielles, pas redessiné

Le logo fourni par le Fonds a été récupéré depuis l'archive de signatures
e-mail officielle du FSRDC (`assets/fsrdc-logo-trim.png`), et non reconstitué
en SVG. Redessiner des armoiries d'État produirait une approximation, ce qui
n'est acceptable ni pour un emblème officiel ni pour un document institutionnel.

Les fichiers d'origine pèsent 1,5 Mo. Ils ont été réduits et quantifiés à
256 couleurs — le logo étant composé d'aplats, la perte est invisible :

| Usage | Fichier | Poids |
|---|---|---|
| En-tête | `fsrdc-logo-entete.png` (96 px de haut) | 6 Ko |
| Page de connexion | `fsrdc-logo-connexion.png` (180 px) | 13 Ko |
| Favicon | `fsrdc-favicon.png` (64 px, armoiries seules) | 3 Ko |

Servir l'original de 1,5 Mo sur chaque page aurait contredit frontalement
l'exigence de bande passante limitée de §8.

### En-tête restructuré autour du logo

Le logo officiel est composé en noir sur fond clair et n'existe pas en version
inversée (vérifié : les deux variantes de l'archive sont identiques, sur fond
blanc). Le poser sur l'aplat bleu prévu initialement l'aurait rendu illisible.

L'en-tête est donc devenu un bandeau blanc portant l'identité (logo + nom de
l'application, séparés par un filet), suivi de la barre de navigation bleue
bordée de jaune. C'est aussi la disposition habituelle des sites d'institutions
publiques, et elle libère l'aplat bleu pour la navigation.

### Défaut corrigé : commentaires de gabarit non interprétés

La syntaxe `{# … #}` de Django est **mono-ligne**. Deux commentaires écrits sur
plusieurs lignes — dont un dans le `<head>` de `base.html`, donc présent sur
toutes les pages — étaient rendus littéralement dans le HTML servi. Remplacés
par `{% comment %}`.

Un test de non-régression (`suivi/tests/test_gabarits.py`) rend désormais tous
les écrans principaux et échoue si `{#`, `{%` ou `{{` apparaît dans la sortie.
Ce défaut ne se voyait ni dans les tests fonctionnels ni au premier coup d'œil
sur la page : seule une inspection de l'arbre d'accessibilité l'a révélé.

## Découverte : le classeur Excel contredit la spécification

L'analyse du classeur en service (`FSRDC_Suivi_offres_version finale.xlsm`,
désigné par le Fonds comme faisant foi) a révélé un cycle métier entier absent
de la spécification écrite. Décision prise avec l'utilisateur : **aligner
l'application sur l'outil réel**, pas sur le texte de la spec.

### Le cycle de resoumission

Un rejet du bailleur n'est pas terminal. Le mode d'emploi du classeur est
explicite : « Un dossier peut être rejeté plusieurs fois : chaque cycle est
conservé dans l'historique. » On saisit le motif, on corrige, on resoumet ; le
numéro de soumission s'incrémente et le décompte du délai de réaction repart
de zéro.

Écarts constatés avec §4 et §5 :

| Point | Spécification | Outil en service |
|---|---|---|
| Statuts | 8 | 13 |
| Statuts en alerte | 2 | **3** (+ « à corriger et resoumettre ») |
| Délais paramétrables | 3 | **4** (+ correction après rejet, 7 jours) |
| Réaction reçue sans issue saisie | non prévu | statut distinct « issue à préciser » |
| Cycles de soumission | valeur unique | historique multi-cycles |

Deux défauts de l'implémentation initiale en découlaient : un dossier avec une
date de réaction mais sans issue était compté comme **validé**, et un rejet
était traité comme terminal alors qu'il doit déclencher un compte à rebours.

### Modèle retenu : une table `Soumission`

Option validée avec l'utilisateur, contre deux alternatives (copier l'historique
en texte libre comme l'Excel, ou ignorer les resoumissions). Chaque soumission
est une ligne : numéro, date d'envoi, date de réaction, issue, motif du rejet.

Le classeur archivait ces cycles en **texte libre**, ce qui interdisait tout
calcul. Or son propre tableau de bord affiche « Dossiers ayant subi au moins un
rejet » et « Nombre moyen de soumissions par dossier transmis » — deux mesures
que la version relationnelle rend exactes et vérifiables.

Conséquence sur `calculer_statut()` : la soumission courante est passée en
argument explicite, ce qui préserve la pureté de la fonction. Les appelants
doivent avoir fait `prefetch_related('soumissions')` ; deux tests
`assertNumQueries` verrouillent l'absence de N+1 sur la liste et le tableau de bord.

### Codes couleur : la question ouverte depuis l'étape 1 est tranchée

Le classeur donne la palette complète, que §5 n'énumérait pas : saumon = rejeté
(correction en cours), violet = à corriger et resoumettre. Le point signalé
depuis l'étape 1 — un rejet affiché en vert — est donc résolu par la source,
pas par une préférence de notre part.

### Libellés de projets corrigés

Ceux du jeu de démonstration avaient été inventés. Repris de la feuille
« Listes » : PAGDC = Appui à la Gouvernance et au Développement des
**Compétences** (et non « Communautaire »), PRECAPE = réponse à la crise en
appui aux populations affectées dans l'Est (et non « Renforcement des
Capacités »).

## Étape 4 — Tableau de bord

Les indicateurs reprennent ceux du classeur, y compris ceux qui découlent du
cycle de resoumission. Deux choix de calcul méritent d'être explicités :

- **Délai moyen de réaction du bailleur** : moyenne sur **chaque soumission**
  ayant reçu une réponse, pas par dossier. Moyenner par dossier masquerait
  précisément les cycles de resoumission que l'on cherche à mesurer.
- **Taux de validation** : rapporté à l'ensemble des dossiers, comme dans
  l'Excel. Il répond à « quelle part du portefeuille est validée », et non à
  « quelle part des dossiers transmis a été acceptée ». Les deux lectures sont
  défendables ; la continuité avec l'outil actuel a été privilégiée.

Le graphique de répartition est construit en HTML/CSS, sans bibliothèque : rien
à télécharger (§8), et le tableau sous-jacent reste lisible sans les couleurs.
Les compteurs sont des liens vers la liste pré-filtrée.

## Étape 7 — Import du classeur

Commande `importer_excel`, transactionnelle : en cas d'anomalie bloquante rien
n'est écrit, plutôt que de laisser une base à moitié reprise. Une option
`--simulation` produit le rapport sans rien écrire — à utiliser avant l'import
réel.

**Les mots de passe du classeur, stockés en clair, ne sont jamais repris.** Les
comptes créés par `--importer-comptes` le sont sans mot de passe utilisable ;
l'administrateur les initialise depuis l'application. C'est le point que la
spec dénonçait dans le prototype (§1) : il ne devait pas être transposé.

L'historique en texte libre est analysé par expression régulière pour
reconstituer de vraies soumissions. Piège rencontré : le motif de rejet réel
contient un point-virgule (« Critères insuffisamment détaillés ; revoir la
section III du DAO »), ce qui cassait un découpage naïf sur ce séparateur. Le
motif court désormais jusqu'au cycle suivant. Les fragments non reconnus sont
signalés dans le rapport **et** conservés dans les observations : rien n'est
perdu silencieusement.

Résultat sur le classeur réel : 4 projets, 7 dossiers, 5 soumissions, aucune
ligne rejetée. Les statuts recalculés correspondent à ceux affichés par l'Excel,
à une exception près et attendue : un avis expirant le jour même passe chez nous
en « Expiré » là où le classeur affichait « Expire bientôt » — c'est la règle de
bordure tranchée à l'étape 1.

## Étape 5 — Notifications par e-mail

C'est la fonctionnalité qui lève la limite structurelle de l'Excel (§7.2.1) :
une échéance ne peut plus passer inaperçue faute d'avoir ouvert le fichier.

### Détecter le **passage** en alerte, pas l'état d'alerte

Un dossier peut entrer en alerte sans qu'aucun utilisateur n'agisse — par le
seul écoulement du temps. Aucun signal applicatif ne peut donc déclencher la
notification : seule une exécution planifiée peut la détecter.

Le statut étant calculé et non stocké, comparer « avant / après » demandait une
mémoire. Deux champs sur `Dossier` (`alerte_notifiee`, `date_alerte_notifiee`)
conservent le dernier statut d'alerte signalé. Conséquences voulues :

- une même alerte n'est envoyée **qu'une fois** — la renvoyer chaque jour la
  ferait ignorer, ce qui reviendrait à ne pas alerter du tout ;
- un changement de type d'alerte (« à relancer » → « à corriger et
  resoumettre ») redéclenche, car c'est une action différente ;
- un dossier sorti d'alerte voit sa mémoire remise à zéro, pour qu'un retour en
  alerte plus tard soit de nouveau signalé.

### Sélection des destinataires : le repli est le point critique

Le responsable assigné reçoit l'alerte — c'est l'exigence de §2.1, « une
personne nommément responsable ». Mais trois situations le rendent injoignable :
compte désactivé, notifications refusées dans ses préférences, ou aucun
responsable assigné. Dans ces cas, l'alerte bascule sur les destinataires par
défaut plutôt que de disparaître.

Sans ce repli, le cas le plus dangereux serait aussi le plus silencieux : un
dossier sans responsable n'alerterait personne, et rien ne le signalerait. La
vue globale quotidienne adressée à l'administrateur met d'ailleurs ces dossiers
**en tête**, avec un avertissement explicite.

### Qui reçoit quoi

| Rôle | Contenu du résumé |
|---|---|
| `ADMIN` | Son résumé, **plus** la vue globale tous projets |
| `COORDINATION` | Tous les dossiers en alerte |
| `PROJET` | Ses projets, et seulement les dossiers dont il est responsable **ou** qui n'ont aucun responsable |
| `LECTEUR` | Ses projets (la hiérarchie doit rester informée sans agir) |

Le filtre supplémentaire sur les rôles `PROJET` évite que chaque agent d'un
projet reçoive les alertes de tous ses collègues — un volume de courriels non
pertinents est la première cause d'abandon de ce genre de dispositif. Les
dossiers non assignés restent inclus, sans quoi ils n'atteindraient aucun agent
du projet.

### Courriels en texte brut

Pas de HTML : les messages restent légers (§8), lisibles sur n'importe quel
client, et ne dépendent d'aucune image distante. Un test vérifie qu'aucune
syntaxe de gabarit ne fuit dans le corps des messages.

### Planification : un conteneur dédié

Le service `notifications` du `docker-compose.yml` exécute cron. Un conteneur
séparé du web plutôt qu'un cron embarqué dans celui-ci : le service web peut
être redémarré ou dupliqué sans qu'on se demande lequel des exemplaires envoie
les courriels, et donc sans risque d'envoi en double.

L'heure d'envoi vient de `HEURE_ENVOI_RESUME_QUOTIDIEN` (§6). cron n'héritant
pas de l'environnement du conteneur, la configuration est recopiée dans un
fichier que la tâche source à l'exécution.

Une seule connexion SMTP est ouverte pour l'ensemble des envois : sur une
liaison lente, rouvrir une connexion par message multiplierait la durée.

## Étape 8 — Déploiement et sauvegardes

### Une sauvegarde non restaurée est une hypothèse

La spec exige une procédure de restauration « documentée **et testée** » (§8).
Documenter ne suffisait pas : `docker/sauvegarde/tester_restauration.sh`
restaure la dernière archive dans une base temporaire, compare le nombre de
lignes des tables principales avec l'original, puis supprime la base de test.
Le test ne touche jamais la production et peut donc être rejoué à volonté —
c'est la condition pour qu'il le soit réellement.

Trois garde-fous dans le script de sauvegarde, chacun répondant à une manière
concrète de perdre des données :

- écriture dans un fichier `.partiel` renommé seulement en cas de succès : une
  sauvegarde interrompue ne doit pas laisser une archive tronquée qui
  *ressemble* à une sauvegarde valide ;
- `gzip -t` immédiat après l'écriture : une archive illisible est une
  sauvegarde qui n'existe pas, autant le découvrir tout de suite ;
- sauvegarde de l'état courant **avant** toute restauration : si l'archive
  s'avère inexploitable, le retour en arrière reste possible.

### Les pièces jointes sauvegardées séparément

Le dump SQL ne contient que les chemins des fichiers, pas les fichiers. Une
restauration de la seule base laisserait des dossiers pointant vers des pièces
absentes. Une archive `tar.gz` du volume media est donc produite en parallèle,
et la procédure de restauration rappelle de la restaurer aussi.

### Sauvegardes hors du volume Docker

Le dossier de sauvegardes est monté depuis l'hôte
(`DOSSIER_SAUVEGARDES_HOTE`), pas dans un volume Docker : un `docker compose
down -v` effacerait les sauvegardes en même temps que les données qu'elles sont
censées protéger. Le README rappelle qu'il faut en outre les recopier hors du
serveur — ce que l'application ne peut pas faire à la place de l'exploitant.

### `pg_dump` à la version du serveur

Le service de sauvegarde utilise la même image `postgres:16-alpine` que la base.
Un `pg_dump` d'une version différente produit des archives que le serveur peut
refuser de restaurer — panne qui ne se manifesterait qu'au pire moment.

### HSTS oui, préchargement non

`manage.py check --deploy` réclame `SECURE_HSTS_PRELOAD`. Réglage refusé et
silencé explicitement (`SILENCED_SYSTEM_CHECKS`) : l'inscription à la liste de
préchargement des navigateurs est un engagement quasi irréversible qui impose
HTTPS à **tous** les sous-domaines de `fondsocial.cd`, y compris ceux que cette
application ne maîtrise pas. HSTS lui-même reste actif.

`SECURE_PROXY_SSL_HEADER` a été ajouté : derrière un reverse proxy terminant le
TLS, Django ne voit que du HTTP et redirigerait indéfiniment vers HTTPS sans cet
en-tête. C'est la panne classique d'une première mise en production.

### Ce qui n'a pas pu être vérifié

Ni Docker ni PostgreSQL n'étaient disponibles dans l'environnement de
développement. La syntaxe des scripts shell est validée (`sh -n`), celle du
`docker-compose.yml` aussi (analyse YAML, quatre services cohérents), mais
**rien n'a été exécuté**. Une erreur avait déjà été trouvée par relecture — le
service cron utilisait `crond`/`/etc/crontabs` (Alpine) sur une image Debian —
ce qui suggère qu'il peut en rester d'autres. `DEPLOIEMENT.md` ouvre sur cet
avertissement et donne une séquence de vérification à dérouler avant d'ouvrir
l'application aux utilisateurs.

## Étape 6 — Pièces jointes et exports

### ReportLab au lieu de WeasyPrint pour le PDF

WeasyPrint, prévu à l'étape 1, a été remplacé par ReportLab. Motif : WeasyPrint
s'appuie sur des bibliothèques système (Pango, Cairo, GDK-PixBuf) absentes des
postes Windows — l'import échoue avec `cannot load library 'libgobject-2.0-0'`.
Les exports n'auraient donc été testables qu'en conteneur.

Or l'impossibilité de vérifier localement est déjà le risque principal de ce
projet. Ajouter un composant de plus dans ce cas aurait aggravé la situation,
et le futur mainteneur travaillera vraisemblablement lui aussi sous Windows.

ReportLab est en Python pur : comportement identique en développement et en
production, exports réellement testés (`suivi/tests/test_exports.py` génère les
fichiers et les relit). Effet de bord favorable : six paquets système
disparaissent du `Dockerfile`, qui ne conserve que `cron`.

Contrepartie assumée : la mise en page se code au lieu de s'écrire en HTML/CSS.
Pour des tableaux — ce que sont ces exports — c'est précisément le terrain où
ReportLab est le plus à l'aise.

### Les exports ne réinterrogent pas la base

`exporter_dossiers` part de `selecteurs.dossiers_filtres()`, exactement comme la
liste affichée : mêmes filtres, même portée. Un export qui reconstruirait sa
propre requête finirait tôt ou tard par diverger de l'écran, et par révéler des
dossiers hors portée. Un test vérifie qu'un référent demandant explicitement un
projet auquel il n'a pas accès n'obtient rien.

Les dates sont écrites comme de vraies dates Excel et non comme du texte : le
classeur reste triable et filtrable, ce qu'une date en chaîne interdirait — le
genre de détail qui décide si un export est utilisé ou refait à la main.

### Pièces jointes : jamais servies directement

Les fichiers ne sont pas exposés par le serveur web depuis `MEDIA_ROOT`. Ils
transitent par une vue qui part du jeu de dossiers autorisé : une URL devinée
donnerait sinon accès à un rapport d'évaluation sans aucune vérification. Un
fichier hors portée renvoie 404, cohérent avec le reste de l'application.

**Conséquence pour le déploiement** : ne pas configurer le reverse proxy pour
servir `/media/` en direct, ce qui contournerait ce contrôle. Seul `/static/`
peut l'être.

Le contrôle du type de fichier recoupe l'extension **et** le type MIME déclaré :
l'un comme l'autre est falsifiable isolément. La taille maximale est vérifiée
côté serveur, l'attribut `accept` du navigateur n'étant qu'un confort de saisie.

La suppression efface le fichier du disque en plus de la ligne en base : des
fichiers orphelins feraient grossir le stockage sans fin, et sur un serveur
interne l'espace disque est une contrainte réelle.

Cas traité explicitement : une pièce référencée en base mais absente du disque
(restauration partielle, suppression manuelle) affiche un message clair invitant
à prévenir l'administrateur, au lieu d'une erreur 500 opaque.

## Synchronisation avec le site institutionnel

Fonctionnalité demandée par le Fonds, absente de la spécification : les offres
étant déjà publiées sur `fondsocial.cd`, les ressaisir à la main est le point
où un dossier peut être oublié — précisément ce que §2.1 veut éviter.

### Une API, pas du HTML

Le site est une application JavaScript : la page ne contient rien au
chargement. Les données viennent de deux points d'entrée JSON :

```
https://fs-api.updev.cloud/api/job-offers?status=published
https://fs-api.updev.cloud/api/tenders?status=published
```

Interroger l'API plutôt que d'analyser le HTML rend la synchronisation stable :
une refonte graphique du site ne la casse pas. Chaque offre porte un `id`
(UUID) qui sert de clé de déduplication — sans identifiant stable, chaque
passage recréerait des doublons.

### Pourquoi la création automatique est impossible

L'API fournit l'intitulé, les dates de publication et limite, le lieu, la
description et les fichiers joints. Elle ne fournit **ni le projet** (PAGDC,
PADCV, PRECAPE, AXIS) **ni la référence interne** — deux champs obligatoires
côté suivi.

Les déduire serait envisageable (le projet est parfois cité dans la
description), mais deviner l'imputation d'un marché dans un outil de suivi de
passation revient à fabriquer une donnée administrative. C'est exclu.

D'où le modèle `OffreDetectee` : une file d'attente. La synchronisation
enregistre ce qu'elle trouve, l'agent rattache d'un clic sur un formulaire
pré-rempli, et ne saisit que le projet et la référence. Rien n'échappe au
suivi, rien de faux n'y entre.

### Trois détails qui comptent

**Fuseau horaire.** Les horodatages de l'API sont en UTC ; les dates sont
converties à `Africa/Kinshasa` avant d'être tronquées au jour. Prendre la date
brute décalerait d'un jour toute échéance fixée en soirée : une limite à 23h30
UTC tombe le lendemain à Kinshasa, et le statut calculé serait faux. Un test
couvre ce cas.

**Offres ignorées, pas supprimées.** Une offre écartée (doublon, republication)
conserve son enregistrement avec le motif : la supprimer la ferait réapparaître
au passage suivant, et la trace de la décision serait perdue.

**Divergences.** Si la date limite change sur le site après rattachement, l'écart
est signalé sur l'écran des offres — le dossier suivi ne correspondrait plus à
ce qui est publié.

### Rappel permanent plutôt qu'écran à consulter

Le nombre d'offres en attente est affiché en pastille dans la navigation, via
un processeur de contexte, et repris dans la vue globale quotidienne adressée à
l'administrateur. Sans ce rappel, l'écran ne serait ouvert que par ceux qui y
pensent — ce qui reproduirait le défaut que la synchronisation corrige.

La requête supplémentaire que cela coûte sur chaque page est évitée pour les
comptes en lecture seule, et le test `assertNumQueries` du tableau de bord a été
mis à jour pour la comptabiliser explicitement : c'est ce garde-fou qui l'a
signalée.

### Planification et robustesse

Toutes les 5 heures (`SITE_PUBLIC_INTERVALLE_HEURES`), dans le conteneur qui
porte déjà les notifications. La tâche est lancée avec
`--silencieux-si-injoignable` : une coupure réseau — banale dans le contexte
décrit en §8 — ne doit pas faire échouer la tâche planifiée, la synchronisation
reprend au passage suivant.

L'appelant s'identifie par un en-tête `User-Agent` explicite, pour que
l'exploitant du site puisse reconnaître ce trafic dans ses journaux.

## Gestion des projets hors administration Django

§7.1 demande « l'ajout d'un projet sans intervention technique ». L'admin
Django y suffisait techniquement, mais il est partiellement en anglais, ne suit
pas l'identité visuelle du Fonds, et surtout expose la table `Parametre` brute :
régler un délai y demanderait de comprendre un couple clé/valeur et une portée.
C'est précisément l'intervention technique que la spec veut éviter.

### Les délais présentés comme des champs du projet

Les quatre délais apparaissent comme des champs facultatifs du formulaire de
projet, avec en aide la valeur générale qui s'appliquera si on les laisse vides.
La conversion en lignes `Parametre` est faite à l'enregistrement.

Vider un champ **supprime** la surcharge plutôt que d'enregistrer une valeur
nulle : le projet revient à la valeur générale. Sans cela, un réglage resterait
actif alors que le champ paraît vide — le genre d'écart entre l'affichage et le
comportement réel qui fait perdre confiance dans un outil.

### Désactiver plutôt que supprimer

Un projet ne se supprime pas. `Dossier.projet` est en `PROTECT` : supprimer un
projet portant des dossiers est refusé par la base, ce qui est voulu. Le rendre
inactif le retire des listes de saisie tout en conservant l'historique. Le
formulaire signale explicitement combien de dossiers actifs restent suivis
lorsqu'on désactive un projet — ils continuent de déclencher des alertes.

### Réservé à ADMIN, pas à COORDINATION

La Coordination écrit sur tous les dossiers mais ne gère ni les comptes ni les
projets (§3). Créer un projet revient à créer une portée d'accès : c'est une
décision d'administration, pas de gestion courante. Les tests vérifient le refus
en GET **et** en POST.

## Saisie guidée pas à pas

§7.1 demande une « saisie guidée pas à pas pour la création rapide ». Elle
**s'ajoute** au formulaire complet plutôt que de le remplacer : un agent qui
connaît l'outil saisit plus vite sur un écran unique, et le parcours guidé
propose un lien direct vers ce formulaire à chaque étape.

### Quatre étapes, puis une vérification

Projet et type · Identification · Dates · Suivi · Vérification. Le découpage
suit les questions que se pose l'agent, pas la structure de la table : les deux
dates qui déterminent les alertes forment une étape à elles seules, avec en
aide la conséquence de les laisser vides (« le dossier restera à compléter et
ne déclenchera aucune alerte d'échéance »).

### La validation finale rejoue le formulaire complet

C'est le point de sûreté du dispositif. Chaque étape ne valide que ses propres
champs — sans quoi on ne pourrait pas avancer — mais l'écran de vérification
reconstruit un `DossierForm` complet à partir de la session et le valide
intégralement.

Conséquence : les contrôles croisés de §7.1 (expiration postérieure à la
publication, référence unique par projet, dates non aberrantes) et la
restriction de portée s'appliquent quoi qu'il arrive, y compris si l'utilisateur
revient en arrière ou modifie directement la session. Un test le vérifie en
écrivant un projet hors portée dans la session d'un référent.

Les erreurs détectées à la vérification sont rattachées à l'étape où le champ
se saisit, avec un lien « Corriger » : un message d'erreur sans action possible
sur un écran de fin de parcours est une impasse.

### Session plutôt que champs cachés

Les valeurs partielles transitent par la session, sérialisées en JSON simple
(identifiants pour les objets, ISO pour les dates). Des champs cachés
reportés d'écran en écran auraient été plus simples à écrire, mais exposeraient
toute la saisie dans le HTML et grossiraient à chaque étape — contraire à
l'exigence de légèreté de §8.

Le parcours n'est accessible qu'aux rôles autorisés à créer, et une étape
tardive atteinte directement par l'URL avec une session vide renvoie au début
plutôt que d'afficher un formulaire final incomplet.

## Deux correctifs

### Mémoire d'alerte et archivage

`notifier_nouvelles_alertes()` remettait à zéro la mémoire d'alerte des seuls
dossiers **non archivés**. Or `dossiers_en_alerte()` exclut les archivés : un
dossier archivé alors qu'il était en alerte conservait donc son marqueur
indéfiniment, et son désarchivage ultérieur ne prévenait plus personne — le
dossier revenait dans le suivi en silence.

La remise à zéro porte désormais sur tous les dossiers hors alerte, archivés
compris. Deux tests couvrent le cycle archivage → désarchivage.

### Journal d'audit paginé

Le journal n'est jamais purgé — c'est voulu, la traçabilité prime (§1). Mais la
fiche chargeait et affichait **tous** les événements : un dossier très actif
aurait produit une page de plusieurs centaines d'entrées, contraire à
l'exigence de légèreté de §8.

La fiche n'affiche plus que les dix derniers, avec le total et un lien vers un
écran dédié paginé. La chronologie est factorisée dans un gabarit partagé par
les deux écrans, pour qu'ils ne divergent pas.

Purger le journal aurait été l'autre option : elle est écartée. Un journal
d'audit tronqué ne vaut rien face à une contestation, et c'est précisément ce
que la spec attend de lui (§1, « présentable à la hiérarchie et aux bailleurs »).

## Validation sur PostgreSQL

Le développement s'est fait contre SQLite faute de PostgreSQL disponible, ce
qui constituait le principal risque résiduel : les deux bases diffèrent sur les
contraintes, les tris avec valeurs nulles, le typage JSON et la sensibilité à la
casse. Un test qui passe sur l'une peut échouer sur l'autre.

Cette validation a été faite le 05/08/2026 contre **PostgreSQL 18.4**, la
version installée sur le poste de développement :

| Vérification | Résultat |
|---|---|
| 328 tests | tous passent |
| Migrations (0001 à 0004, plus axes) | appliquées sans erreur |
| Jeu de démonstration | 4 projets, 5 comptes, 15 dossiers, 9 soumissions |
| Synchronisation du site | 36 offres relevées |
| `check --deploy` en configuration production | aucun signalement |
| Écrans, filtres, exports Excel et PDF | identiques à SQLite |

Les indicateurs du tableau de bord donnent exactement les mêmes valeurs que sur
SQLite, ce qui confirme que rien ne dépendait d'un comportement propre à l'une
des deux bases.

**Ce qui reste non validé** se réduit donc à la mécanique des conteneurs :
construction de l'image, entrée du conteneur web, service cron, service de
sauvegarde. La couche applicative et la base sont, elles, éprouvées.

SQLite n'est plus utilisé nulle part, pas même en développement.

## Extensions de §7.3

La spécification les qualifie de « souhaitables, non prioritaires ». Elles ont
été livrées après que le socle a été validé sur PostgreSQL, jamais avant.

### Rappels d'anticipation avant expiration

Les alertes de §5 se déclenchent **après** l'échéance : « à évaluer » suppose
que l'avis a déjà expiré. Ces rappels préviennent en amont, à des jalons
configurables (15 et 7 jours par défaut), surchargeables par projet.

Trois choix non évidents :

- **Un seul message même si plusieurs jalons sont franchis d'un coup.** Un
  dossier saisi tardivement, ou dont l'échéance est rapprochée, franchit J-15 et
  J-7 simultanément. Envoyer deux courriels le même jour, puis un par jour
  suivant, transformerait le rappel en bruit. Le message porte le jalon le plus
  serré, et tous les jalons franchis sont marqués comme traités.
  *Ce cas est un vrai défaut trouvé à l'exécution* : la première version
  envoyait un rappel par passage, en descendant les jalons un à un.
- **Aucun rappel pour un dossier déjà transmis au bailleur** : il n'a plus
  d'échéance de dépôt, rappeler son expiration n'aurait aucun sens.
- **Une échéance repoussée réarme le jalon** — d'où le champ
  `date_expiration_visee` sur `RappelEnvoye` : le rappel précédent portait sur
  une autre date.

### Bilan hebdomadaire

Le résumé quotidien répond à « qu'est-ce qui bloque aujourd'hui ». Le bilan
hebdomadaire répond à « comment la semaine s'est passée, et que faut-il
anticiper ». Il s'adresse donc aux rôles à portée totale (ADMIN, COORDINATION)
et non aux référents, qui n'ont pas à recevoir un état du portefeuille entier.

Il part le jour configuré (`JOUR_RESUME_HEBDOMADAIRE`), décidé dans la commande
et non dans cron : une seule tâche planifiée quotidienne reste plus simple à
exploiter que deux entrées cron dont l'une passerait inaperçue si elle échouait.

### Calendrier et colonnes de statut

Ni l'une ni l'autre n'introduit de donnée nouvelle : elles réordonnent ce que la
liste montre déjà, pour répondre à deux questions différentes — « quand » et
« où en est-on ».

La grille du calendrier déborde volontairement sur les mois voisins, et la
requête est élargie d'une semaine de chaque côté : sans cela, les premiers et
derniers jours paraîtraient vides à tort.

Les colonnes vides sont conservées : leur absence laisserait croire que l'étape
n'existe pas, alors qu'elle est simplement inoccupée.

### Application installable

Manifeste, icônes (dont une « maskable » avec marge, les systèmes recadrant en
cercle), et un service worker **volontairement restrictif** : il ne met en cache
que les fichiers statiques, jamais les pages.

Servir une page de suivi depuis un cache afficherait des échéances et des
statuts périmés sans que rien ne le signale — exactement le défaut que cette
application corrige. Sur une liaison lente (§8), le gain se joue de toute façon
sur la feuille de style et les images, pas sur le HTML.

Deux garde-fous découverts en développement :

- `ManifestStaticFilesStorage` est activé en production : les fichiers statiques
  portent l'empreinte de leur contenu dans leur nom. Un fichier modifié change
  donc d'URL, et ni le navigateur ni le service worker ne peuvent servir une
  version périmée après une mise à jour. Sans cela, une correction de feuille de
  style resterait invisible pour les postes ayant déjà installé l'application.
- Le service worker n'est **pas enregistré en développement**, où les fichiers
  n'ont pas de nom versionné.

La variable `debug` exposée aux gabarits vient d'un processeur de contexte
maison : celui de Django ne la renseigne que si l'appelant figure dans
`INTERNAL_IPS`, ce qui aurait rendu le test silencieusement faux.

### Tableau de bord public — désactivé par défaut

Point signalé comme discutable dès la lecture de la spec, et traité en
conséquence. La page est accessible sans authentification à `/public/`, mais
`TABLEAU_PUBLIC_ACTIF` vaut **False** par défaut : ouvrir une page publique
alimentée par des dossiers de passation de marchés demande une décision
explicite, pas un réglage hérité.

Elle ne contient que des **agrégats**. En sont exclus, et des tests le
vérifient nommément :

| Exclu | Motif |
|---|---|
| Références et intitulés | désignent des marchés en cours, permettraient un suivi nominatif depuis l'extérieur |
| Noms des responsables | donnée personnelle, sans objet ici |
| Dates d'expiration, d'évaluation, de transmission | calendrier interne exploitable par un soumissionnaire |
| Observations et motifs de rejet | appréciations internes |
| Navigation applicative | ne pas exposer la structure de l'application |

La page répond à « le portefeuille est-il tenu ? », jamais à « où en est tel
dossier ? ». Le gabarit est autonome, sans `base.html`, pour qu'aucun ajout
ultérieur à la navigation ne s'y retrouve par inadvertance.

## Relecture à froid

Faite une fois la spécification couverte, en repartant des URL plutôt que du
code : recenser toutes les routes et vérifier une à une ce qui les protège. Deux
défauts en sont sortis, tous deux invisibles depuis les tests existants.

### `/media/` servait les pièces jointes sans aucun contrôle

Django propose `static(MEDIA_URL, ...)` en mode DEBUG, et cette ligne figurait
dans `config/urls.py` depuis l'étape 1. Elle sert les fichiers **directement**,
sans authentification ni vérification de portée : en développement, une URL
devinée donnait accès à un rapport d'évaluation.

La route est supprimée, y compris en développement. Les pièces jointes passent
donc toujours par `telecharger_piece_jointe`, dans les deux environnements —
un écart de comportement entre développement et production sur un contrôle
d'accès est exactement ce qui produit une fausse confiance.

Trois tests verrouillent l'absence de cette route, dont un avec `DEBUG=True`.

### Le service worker était servi depuis `/static/`

Deux contraintes se combinaient mal :

- un service worker ne s'applique qu'au dossier dont il provient : sous
  `/static/`, il ne couvrirait que `/static/` ;
- son URL doit rester **stable**, car c'est en comparant le contenu servi à
  cette adresse que le navigateur détecte une nouvelle version.

La première version redirigeait `/service-worker.js` vers le fichier statique.
Avec `ManifestStaticFilesStorage`, cela visait un chemin non versionné, servi
avec les en-têtes de cache longs que les reverse proxies posent volontiers sur
`/static/` — le worker aurait pu ne jamais se mettre à jour.

Il est désormais envoyé par une vue dédiée, à URL stable et en `no-cache`.

### `collectstatic` vérifié en configuration production

`ManifestStaticFilesStorage` échoue si une feuille de style référence un fichier
absent, et cet échec bloquerait le démarrage du conteneur. Vérifié : 137 fichiers
traités, aucune référence manquante.

### Cohérence des protections

`reinitialiser_mot_de_passe` vérifiait l'authentification dans son corps plutôt
que par un décorateur. Le comportement était correct, mais la protection
reposait sur une ligne qu'une réécriture pouvait supprimer sans que rien ne le
signale. `@login_required` a été ajouté, la vérification de rôle restant en
place.

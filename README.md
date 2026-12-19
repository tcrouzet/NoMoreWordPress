# NoMoreWordPress

NoMoreWordPress génère un site statique à partir d’un vault de fichiers
Markdown. Le contenu est écrit dans Obsidian, la configuration est en YAML et
les templates produisent un export HTML autonome. Un même code peut générer
plusieurs sites : le nom passé à la commande sélectionne `sites/<site>.yml`.

## Hiérarchie du projet

```text
NoMoreWordPress/
├── tools/                 scripts Python de lecture, génération et sync
├── templates/<template>/  HTML Liquid, CSS, JavaScript et assets du site
├── sites/                 une configuration YAML par site
├── gen.sh                 activation du venv puis génération
└── sync_md.sh             synchronisation autonome du miroir Markdown
```

Le vault suit une hiérarchie année/mois pour les billets horodatés. Voici une
structure complète (tous les éléments sont facultatifs, sauf les fichiers que
vous utilisez réellement) :

```text
vault/
├── home.md                page d'accueil (gérée spécialement)
├── footer.md              footer et source éventuelle du menu haut
├── contact.md             page racine (à publier avec un tag date)
├── 727.md                 page racine (à publier avec un tag date)
├── 2026/
│   └── 08/
│       ├── billet.md      billet de journal
│       ├── autre.md       billet en attente de publication possible
│       └── _i/             images propres à ce mois (optionnel)
├── page/                  rangement possible des fichiers portant #page
│   └── access.md
├── books/                 rangement possible des fichiers portant #book
│   └── mon-livre.md
├── routes/                routes (type spécifique)
│   └── g727.md
├── _i/                    images partagées ou placées à la racine du vault
├── static/                fichiers copiés tels quels vers export/static/
└── comments/              commentaires associés (si `vault_comments` est défini)
```

### Comment un fichier est classé

Les tags déclarés dans `pages` classent le Markdown comme page, avec une URL non datée qui conserve le chemin relatif du fichier :

| Tag ou emplacement | Type généré | Comportement |
| --- | --- | --- |
| `#page`, déclaré dans `pages` | page (`type: 1`) | Le chemin source, sans `.md`, devient l'URL, même avec du YAML bibliographique. |
| `#book`, déclaré dans `pages`, et YAML contenant `baseline` | livre (`type: 2`) | Même règle d'URL, avec le gabarit livre et les métadonnées bibliographiques. |
| Autre tag déclaré dans `pages`, sans YAML bibliographique | page (`type: 1`) | Même règle d'URL. |
| `AAAA/MM/fichier.md` sans tag de page | billet (`type: 0`) | URL datée, indexé dans le journal si publié. |
| Racine du vault (`contact.md`, `727.md`, etc.) | page (`type: 1`) | `/contact/`, `/727/`, etc. ; publication seulement avec un tag date. |
| `routes/` | route (`type: 4`) | Gabarit et rubriques de routes. |
| `home.md` | accueil | Page spéciale de la configuration. |
| `footer.md` | contenu global | Non affiché comme article ; alimente le footer et le menu configuré. |

`pages` liste des tags, sans `#` : par exemple `pages: [page, book]`. Un fichier `books/resistants/resistants-us.md` portant `#page` ou `#book` produit `/books/resistants/resistants-us/`. Les tags ne préfixent pas l'URL et ne suppriment aucun sous-dossier. `#page` impose le type page ; sinon le YAML bibliographique, reconnu par la présence de `baseline`, sélectionne la présentation livre. Le dossier source sert aussi à résoudre les chemins des images et des liens Markdown. Sans tag déclaré dans `pages`, les fichiers à la racine conservent leur règle de page racine et les fichiers de `routes/` leur règle de route.

Les pages sommaires restent définies par `tags.<tag>.title` et `tags.<tag>.url`. Ainsi `tags.book.url: bibliographie` place le sommaire à `/bibliographie/`, indépendamment de l'adresse des livres. Lorsqu'un fichier passe d'une page à un billet daté, l'ancien export est supprimé et les liens internes enregistrés sont mis à jour. Les sous-pages restent conservées lors de la suppression d'un export parent. Pour les contenus portant un tag déclaré dans `pages`, le classement page/livre est recalculé depuis les métadonnées déjà en base, même si le Markdown est inchangé ; seuls les contenus dont le type change sont marqués à régénérer. Aucune reconstruction complète n'est nécessaire pour ce classement.

Le classement « page » ne déclenche pas à lui seul la publication. Toute page
destinée au site doit porter un tag date `#YYYY-M-D-HhMM`, comme un billet. Une
page sans ce tag reste dans le vault et n’est pas publiée. `footer.md` est une
exception technique : il sert à construire le footer et le menu, sans être une
page publique. `home.md` est également traité par la génération de l’accueil.

Les chemins d’images sont relatifs au fichier Markdown. Ainsi, depuis
`2026/08/billet.md`, `_i/photo.webp` désigne `2026/08/_i/photo.webp` ; depuis
une page à la racine, `_i/photo.webp` désigne `vault/_i/photo.webp`. Une image
peut aussi être placée dans un dossier commun si le chemin relatif est adapté.
Les médias ne sont pas des billets et ne doivent pas recevoir de tag de
publication.

`comments/` n’est parcouru que lorsqu’un `vault_comments` est configuré. Les
fichiers de `static/` ne sont pas interprétés : ils sont copiés tels quels dans
le dossier cible lorsque `static_folder` est défini.

Un fichier Markdown peut exister dans le vault sans être publié. Pour un
billet, la publication est activée par le tag date décrit plus bas ; une page
peut être générée selon son emplacement, son front matter et les règles du
template. Les fichiers Markdown non publiés ne sont pas copiés dans le miroir
`export_github_md`.

## Configuration d’un site

Copier `sites/site_model.yml` vers `sites/<site>.yml`, puis adapter au moins
`vault`, `export`, `canonical_domain` et `templates`. Les chemins peuvent être
absolus ou relatifs au projet selon le script qui les utilise.

Les principales options sont :

| Clé | Rôle |
| --- | --- |
| `build` | `0` : détecte et génère localement les nouveaux/modifiés sans synchronisation distante ; `1` : nouveaux/modifiés avec synchronisation ; `2` : régénération complète sans recréer le schéma ; `3` : reconstruction complète de la base et du site. |
| `version` | Version des CSS/JS/assets. En local, `0` produit une version dynamique ; en production, incrémenter après une modification d’asset. |
| `vault` / `vault_img` | Vault source et dossier des images, généralement `_i/`. |
| `export` | Dossier de sortie du site statique. |
| `static_folder` | Dossier du vault copié tel quel vers `export/static/`, avec suppression des fichiers disparus. |
| `images_dir` / `feeds_dir` | Répertoires d’export des images et des flux. |
| `title`, `description`, `home_title`, `canonical_domain` | Métadonnées générales du site et URL canonique. |
| `pages` | Tags traités comme des pages à URL non datée, par exemple `[page, book]`. |
| `tags` | Dictionnaire `slug: {title, url}` des rubriques générées. Le slug est la valeur utilisée dans les tags Markdown. |
| `home_exclude` / `home_tags` | Exclusions et rubriques spéciales de la page d’accueil. |
| `no_export` | Données internes à ne pas exporter, par exemple `comments` ou `notes`. |
| `redirects` | Anciennes URL et destinations correspondantes. |
| `header_menu_filter` | Filtre du menu haut, par exemple `bold` pour les entrées marquées en gras dans `footer.md`. |
| `contact` | Paramètres du formulaire de contact. |
| `events` | Valeurs par défaut des données structurées d’événement (`location`, `organizer`, prix). |
| `diaporamas` | Options des diaporamas : `grid_km` et liste `types` (`vtt`, `gravel`, etc.). |
| `export_github_md` | Dépôt miroir Markdown facultatif. Sa présence active `sync_md`. |
| `gemini_export` | Export Gemini facultatif ; si absent, `sync_gmi` n’est pas lancé. |

### Templates

`templates` est une liste : chaque entrée peut définir `name`, `export`,
`domain`, `skip`, `image_max_size`, `image_min_size`, `sizes`,
`infinite_scroll`, `post_per_page`, `jpeg_thumb`, `inline_assets`,
`comments`, `poster`, `code_blocks`, `background_images` et `sync`.

`image_max_size` limite la largeur de la version principale ;
`image_min_size` sert à produire la petite version responsive. Le générateur
conserve les proportions. Les images raster WebP, AVIF, JPEG, PNG et GIF sont
prises en charge ; SVG, PDF et audio sont copiés sans conversion. Pour les
images WebP/AVIF utilisées comme thumbs sociales, `jpeg_thumb: true` crée aussi
une copie JPEG.

## Front matter YAML des Markdown

Un front matter est placé entre deux lignes `---`, au tout début du fichier :

```yaml
---
layout: page
metatitle: "Titre SEO"
metadescription: "Description pour les moteurs de recherche."
date: 2026-09-26T06:00:00Z
header_button: Inscription
header_link: https://example.org/inscription
poster: 1
comments: false
---
```

Champs courants : `layout`, `title`, `description`, `metatitle`,
`metadescription`, `date`, `end_date`, `header_title`,
`header_text`, `header_button`, `header_link`, `comments` et
`background`. Les champs inconnus restent disponibles aux templates Liquid.

`date` sert de date d’événement quand elle est future et de date éditoriale
pour les pages qui l’utilisent. Une date passée ne produit pas de données
structurées `Event`. Pour un événement, renseigner aussi `location`,
`organizer`, `offers` ou utiliser les valeurs `events` du site.

## Publication et tags

Un billet horodaté est publié lorsqu’il contient une ligne de tags de la forme
suivante, généralement en dernière ligne :

```markdown
#blog #2026-8-2-12h00
```

Le tag date `#YYYY-M-D-HhMM` fixe la date de publication. Les autres tags
alimentent les pages de rubriques et les menus configurés dans le YAML. Sans
ce tag date, le Markdown peut être traité localement mais n’est pas copié dans
`export_github_md`. Retirer le tag date retire donc le fichier du miroir lors
de la synchronisation.

Les pages suivent la même règle de publication : elles doivent aussi porter un tag date pour être publiées. Les tags déclarés dans `pages` choisissent une URL non datée conservant la hiérarchie des fichiers ; le YAML bibliographique sélectionne le type livre.

## Images, thumb et arrière-plans

Pour choisir une vignette indépendamment des images du texte, définir son chemin dans le front matter :

```yaml
---
image: _i/vignette.webp
caption: "Légende facultative de la vignette"
---
```

Ce chemin est relatif au fichier Markdown. Le champ `image` est prioritaire sur les images du texte, leur marqueur `thumb` et le champ `background`. Il n’ajoute aucune image au corps du texte et conserve toutes celles qui y figurent déjà. Un champ absent ou vide conserve la sélection habituelle.

Avec une `image` définie dans le YAML, `caption` permet de préciser sa légende. Si `caption` est absent ou vide, le titre du billet est utilisé. Sans `image` dans le YAML, la légende reste issue du texte alternatif de l’image sélectionnée.

Sans ce champ, la première image placée juste après le titre devient le thumb du billet. Pour choisir explicitement une autre image, ajouter `thumb` à son texte alternatif :

```markdown
![Photo de couverture thumb](_i/couverture.webp)
```

Avec `poster: 1` dans la configuration du template, cette image est utilisée
comme poster sous le titre et retirée du corps du billet ; avec `poster: 0`,
elle reste également dans le contenu. Une image dont l’alt se termine par
`background` est traitée comme image de fond/parallax lorsque le template le
permet :

```markdown
![Paysage background](_i/paysage.webp)
```

Le texte avant `thumb` ou `background` devient la légende interne. Les images
sont redimensionnées à la génération selon les options du template ; leur
rapport largeur/hauteur est conservé.

Pour limiter l’affichage d’une image à une fraction de la largeur disponible,
terminer son texte alternatif par un pourcentage entre 1 et 100 :

```markdown
![Carte du parcours 70%](_i/carte.webp)
```

Le générateur retire alors `70%` de la légende et applique une largeur maximale
de `70%` à la figure, tout en conservant les proportions de l’image. Cette
mise à l’échelle concerne l’affichage dans la page ; elle ne modifie pas le
fichier source ni les versions redimensionnées produites pour les autres
usages. Le suffixe peut être combiné avec `background` ou `poster` lorsque le
template les prend en charge, par exemple `Paysage background 80%`.

Les formats Markdown usuels sont acceptés, notamment les tableaux, les notes
de bas de page et les blocs de code. Les balises éditoriales propres au site
peuvent être écrites directement dans le Markdown :

```markdown
{% bouton = [Gravel](/tag/gravel) %}
{% contact %}
```

Le contenu de `footer.md` est utilisé pour le footer et, selon
`header_menu_filter`, pour les entrées du menu haut. Le fichier est donc un
contenu éditorial du vault, pas une option à recopier dans le YAML.

## Commandes

### Générer un site

```sh
python3 ./tools/gen.py tcrouzet
python3 ./tools/gen.py 727
./gen.sh tcrouzet
./gen.sh 727
```

`gen.sh` active le venv seulement si nécessaire et transmet son premier
argument à `gen.py`. Le script ne pousse aucun dépôt Git : la publication reste
une opération séparée, volontaire.

### Exporter le blog en PDF

```sh
./pdf.sh                       # profil pdf du site tcrouzet
./pdf.sh pdf_broché             # profil nommé dans sites/tcrouzet.yml
./pdf.sh pdp_color              # autre profil, par exemple pour les carnets
./pdf.sh pdp_color cover        # seulement les couvertures de ce profil
./pdf.sh pdf_color 1            # épreuve du seul volume 1, sans toucher aux suivants
./pdf.sh pdf --site 727         # profil pdf du site 727
./pdf.sh pdf cover --site 727   # seulement ses couvertures
```

Pour les essais de mise en page, `1` reprend le dernier billet de l’index CSV du volume 1 comme borne : seuls les billets actuels jusqu’à cette borne sont composés. Sans index utilisable, le générateur calcule la première coupure normalement et s’arrête au volume 1. Pour recalculer toute la répartition après un changement de format ou de contenu, lancer la commande sans `1`.

Pandoc et LuaLaTeX doivent être installés (TeX Live/MacTeX complet). L'export lit la base existante en lecture seule via `get_blog_posts()`, reprend ses URL et classe les articles du plus ancien au plus récent. Les pages et livres sont exclus. Les filtres `include` et `exclude` du profil définissent la sélection par tags ; `private` et `invisible` n'ont aucun effet implicite sur le PDF. Pour les exclure du PDF, les ajouter à `exclude`. Dans le profil PDF du YAML du site, `pdf.include` vide ou absent garde tous les articles admissibles ; une liste de tags garde uniquement les articles portant au moins l'un de ces tags, même si ce n'est pas leur premier tag. `pdf.exclude` retire les articles portant l'un des tags indiqués et reste prioritaire sur `include`. Ces filtres concernent uniquement le PDF. L'export ne régénère ni ne publie le site.

Dans chaque profil, `from_date: 2015` limite la sélection à 2015 incluse et aux années suivantes, en complément des filtres de tags. La valeur est une année entière ; absente ou vide, elle ne limite pas la sélection. Le carnet utilise l'année du titre mensuel, avec la date de publication comme référence pour les autres titres ; le layout compact utilise l'année de publication. Les contenus antérieurs ne sont pas composés et leurs images ne sont pas traitées.

Le premier paramètre sélectionne la clé YAML du profil, `pdf` par défaut. `--site` choisit le site, `tcrouzet` par défaut. Le profil `pdf` conserve la sortie `_output/<site>.pdf` ; les autres utilisent `_output/<site>-<profil>.pdf` pour séparer leurs fichiers et caches. Un index CSV de même nom donne les URL et les pages de début et de fin. Avec la limite activée, la commande ajoute `-volume-1`, puis les volumes suivants jusqu'à épuisement des articles, chacun avec son index CSV. Elle affiche leur nombre de pages et leur dernier article. Les anciens fichiers d'export ne sont pas supprimés.

Le mode `cover` ne recompose pas les intérieurs, ne touche pas aux CSV et ne lit pas la base SQLite. Il utilise les PDF du profil choisi déjà présents dans `_output/`, dont LuaTeX relit le nombre réel de pages, et leurs index CSV pour retrouver les années. Avec `limit: true`, il traite les volumes existants ; sinon le PDF unique du profil. Les PDF intérieurs et leurs CSV doivent donc déjà exister. Ce mode convient aux changements de couleur, de débord ou de présentation de la couverture ; un changement du format intérieur exige d'abord une génération complète. `./pdf.sh cover` reste le raccourci pour les couvertures du profil `pdf` de `tcrouzet`.

Le format se règle dans le profil choisi de `sites/<site>.yml`. Toutes les dimensions sont en millimètres ; les marges intérieure et extérieure sont en miroir. Les clés `top-magin` et `bottom-magin` sont conservées telles quelles.

```yaml
pdf:
  layout: compact
  # from_date: 2015
  include: []
  exclude:
    - "digest"
  type: paperback
  title: "tcrouzet.com"
  author: "Thierry Crouzet"
  copyright: "(cc) Thierry Crouzet 2027"
  page_width: 203.2
  page_height: 254
  top-magin: 6.35
  bottom-magin: 6.35
  outside-margin: 6.35
  inside-margin: 22.3
  max-pages: 828
  limit: false
  justification: false
  hyphenation: false
  cover: # facultatif : couverture broché séparée, dimensions en mm
    spine-per-page: 0.05969 # par page du PDF, pas par feuille
    spine-extra: 0 # supplément fixe au dos
    bleed-horizontal: 3.175 # de chaque côté
    bleed-vertical: 3.175 # en haut et en bas
    safe-margin: 3.175
    margin: 10 # retrait supplémentaire du texte de première, ajouté à safe-margin
    spine-safe-margin: 1.5875
    color: "F7F4B1" # couleur de première/quatrième et du texte sur le dos
    spine-color: "0" # noir ; sinon 6 chiffres hexadécimaux sans #
    spine-overlay: 10 # débord du fond du dos, en mm de chaque côté
```

Le PDF intérieur commence par une page de garde blanche, textes centrés : `pdf.title`, `pdf.author` et années du premier et du dernier article effectivement inclus, sans mention du numéro de volume. Sans ces deux champs, le titre et l'auteur du site sont repris. Le texte de `pdf.copyright` apparaît en bas de cette page ; à défaut, le copyright reprend l'auteur et l'année de génération. Le verso reste entièrement blanc. Ces deux pages n'affichent pas de numéro mais sont comptées : le texte et les positions de l'index CSV commencent donc page 3 en layout compact. En carnet, la page annuelle et son verso blanc repoussent le premier mois à la page 5 ; l'index CSV indique la page du mois, pas celle de l'année.

Avec `pdf.type: paperback` ou `hardcover` et `pdf.cover`, chaque intérieur reçoit une couverture dépliée séparée : `_output/<site>-cover.pdf` ou `_output/<site>-volume-N-cover.pdf`. Les deux reliures utilisent les mêmes champs et la même formule, avec les valeurs fournies dans le YAML. Une seule page, quatrième à gauche, dos au centre et première à droite, sans traits de coupe imprimés. Le gabarit `tools/pdf_cover.tex` affiche le titre, les années des articles inclus et l'auteur. La quatrième reste vierge. `color` définit la couleur de première/quatrième et celle du texte sur le dos ; `spine-color` celle du fond du dos. Ces couleurs utilisent 6 chiffres hexadécimaux sans `#` ; `"0"` signifie noir. Sans ces paramètres, le jaune `FFD500` et le noir sont conservés. Sans `pdf.cover`, aucune couverture n'est générée.

Le dos vaut `nombre réel de pages du PDF intérieur × spine-per-page + spine-extra`, garde, pages blanches et achevé compris. La largeur totale vaut `2 × page_width + dos + 2 × bleed-horizontal` ; la hauteur vaut `page_height + 2 × bleed-vertical`. `spine-extra`, `bleed-horizontal` et `bleed-vertical` doivent être renseignés dans les deux cas ; mettre `spine-extra: 0` sans supplément fixe. L'ancienne clé unique `bleed` est remplacée par les deux fonds perdus séparés. Par exemple, pour 550 pages au format 209,55 × 279,4 mm, avec `spine-per-page: 0.0635`, `spine-extra: 4.8`, `bleed-horizontal: 20` et `bleed-vertical: 18`, le dos mesure 39,725 mm et la planche 498,825 × 315,4 mm.

`spine-overlay` étend le fond du dos sur la première et la quatrième, de chaque côté, sans changer l'épaisseur physique du dos ni les dimensions de la planche ; sa valeur par défaut est 0. Le texte de première reçoit un retrait de `safe-margin + margin` depuis la bande débordante et la coupe extérieure ; `margin` vaut 0 par défaut. Son centrage horizontal porte sur la zone imprimée colorée, hors fond perdu et hors débord du dos. Le titre conserve sa position verticale ; les dates sont à mi-distance du titre et du nom de l'auteur. `spine-safe-margin` réserve le retrait de chaque côté du titre de tranche, indépendamment de `margin`. Ce titre s'agrandit ou se réduit sans déformation pour occuper au maximum 80 % de la zone sûre du dos en largeur et en longueur ; si les deux marges occupent toute la largeur du dos, son titre est omis et l'export le signale. Les coefficients sont à adapter au papier et aux consignes de l'imprimeur.

`limit: false` exporte tout le blog, même au-delà de `max-pages`. Avec `limit: true`, chaque volume respecte le plafond, garde et verso compris, et se termine si possible sur la dernière année entière qui y tient. Le volume suivant reprend au premier article non inclus, sans omission ni doublon. L'année est celle de la date de publication enregistrée en base. Si aucune année entière ne tient, le volume conserve les articles complets tenant dans le plafond et le signale. Si le premier article et les deux pages liminaires dépassent à eux seuls la limite, l'export s'arrête avec une erreur et le PDF précédent reste intact. Le profil sélectionné doit exister dans le YAML ; sans dimensions explicites, le format initial 209,55 × 279,4 mm est conservé, sans limite par défaut.

`layout: compact` est le choix par défaut. Son gabarit `tools/pdf_export.tex` conserve les deux colonnes, Barlow Condensed 7/7,5 points et les QR de 15 mm. `justification: true` justifie les paragraphes ; `false` (valeur par défaut) conserve l'alignement à gauche. `hyphenation: true` active la césure française, indépendamment de la justification, dans les layouts `compact` et `carnet` ; sa valeur par défaut est `false` pour faciliter l'OCR. Les listes numérotées utilisent des étiquettes à largeur naturelle pour garder les numéros dans la colonne, même à plusieurs chiffres. Les italiques et les gras italiques utilisent leurs vraies fontes Barlow Condensed. Les balises HTML `<sup>` et `<sub>` sont conservées par Pandoc pour les exposants et les indices. Les libellés des liens sont soulignés ; leurs adresses ne sont pas ajoutées au texte. Les images sont omises, les légendes déjà présentes dans le texte sont conservées. Les polices de secours Noto, DejaVu et Harano Aji servent uniquement aux caractères absents de Barlow. Les fichiers intermédiaires restent dans `_temp/pdf-<nom-de-sortie>/` ; les bibliothèques Python PDF ne sont pas nécessaires.

`layout: carnet` utilise `tools/pdf_carnet.py` et `tools/pdf_carnet.tex` : police sérif Lora en 11 points (à installer sur le système), interligne et grille de base de 13,5 points, premier paragraphe sans alinéa après un titre, alinéa de 5 mm pour les suivants et aucun espace entre les paragraphes. Les séparateurs Markdown `---` (`<hr>`) sont conservés dans le layout compact ; dans le carnet, ceux placés immédiatement après une image ne sont pas dessinés, mais séparent toujours les séries de photos. Les autres filets restent dans la colonne et respectent la grille ; leur espacement est réduit d'une ligne, avec le trait centré entre le bas du texte précédent et le haut du suivant. Un filet peut terminer une colonne sans emporter le texte suivant ; son espace après est supprimé en pied de colonne, et son espace avant en tête de colonne. Pour éviter une dernière ligne de paragraphe isolée en tête de colonne, l'interlignage de la colonne précédente peut se resserrer d'au plus 1 point ; les autres colonnes gardent l'interligne normal. Le texte occupe deux colonnes ; les titres et blocs d'images consomment des multiples entiers de la grille pour préserver l'alignement des lignes de base. Le titre du mois, sans l'année, est centré sur toute la largeur des deux colonnes, placé en haut de page et souligné d'un filet centré de la largeur du nom du mois, suivi de trois lignes vides. Chaque mois commence sur une nouvelle page, puis le texte reprend sous son titre. Aucun en-tête courant ni libellé de pied n'est imprimé ; seul le numéro de page apparaît en bas à l'extérieur (à gauche sur les pages paires, à droite sur les impaires), au-dessus de la marge basse du profil. La hauteur utile est ramenée à un nombre entier de pas de grille ; la zone de texte s'arrête au moins 10 mm au-dessus de cette marge pour réserver le pied et maintenir au moins 6 mm entre le contenu et le folio. La garde et son copyright respectent aussi les marges définies. Il n'affiche aucun QR. Chaque année occupe seule une page de droite : titre annuel centré horizontalement au tiers supérieur de la page, dans les marges, sans filet ni folio ; son verso reste blanc et le premier mois commence sur la page impaire suivante. Aucune photo n'est déplacée sous l'année : toutes restent rattachées à leur journée. Les autres mois commencent sur la page suivante, paire ou impaire. Les carnets sont triés par année puis par mois d'après leur titre mensuel, même si leur date de publication diffère. L'année des ouvertures, des volumes et des couvertures suit aussi ce titre. Si le titre n'est pas de la forme « Mois AAAA », la date de publication sert de référence. Les journées de texte s'enchaînent sans saut forcé de page ou de colonne. Le texte suit la colonne gauche puis la droite, sans équilibrage entre les journées. À la fin de chaque mois, les deux dernières colonnes sont équilibrées. La dernière page du mois reste comptée mais ne porte pas de folio, même si le mois tient sur une seule page ou se termine par une planche. Un titre de journée ne ferme pas les colonnes ; seul un bloc pleine largeur peut interrompre ce flux. Les titres de journée et les intertitres restent avec les deux premières lignes du paragraphe suivant dans la même colonne ; le placement des illustrations préserve les deux premières lignes de texte sous le titre. Les images conservées en colonnes restent dans le flux du texte ; les compositions regroupées en planches sont mobiles. Si le mois commence par des journées purement photographiques, leurs photos sont reportées après la première entrée écrite. Les images seules occupent une colonne. Pour moins de quatre photos consécutives, le remplissage linéaire est prioritaire : images et texte suivent leur ordre dans la colonne gauche puis dans la droite. Pour ces courtes séries, LuaLaTeX mesure la séquence normale avant d'essayer un montage dans la place restante des deux colonnes ; si elle tient, elle reste linéaire. En fin de mois, si la dernière page contient une seule image et qu'aucune planche n'est encore en attente, le texte est équilibré au-dessus et l'image utilise l'espace restant sur la largeur des deux colonnes, avec sa légende. La disposition initiale est conservée si cette recomposition ne permet pas d'agrandir l'image. Dans les courtes séries, les images de formats différents restent en séquence ; les paires et rangées réunissent d'abord des proportions proches (écart maximal de 5 %, pour tolérer les différences de numérisation), puis suivent le recadrage commun du montage. Les premiers groupes suivent les images consécutives ; le regroupement final dépend des pages mesurées pendant la composition, jamais de la date des photos. Si leur bloc dépasse la hauteur disponible sous un montage pleine largeur, il passe à la page suivante, sans réduction supplémentaire ni débordement dans les marges. Les illustrations d'une colonne peuvent remonter avant leur journée, dans le même mois, pour combler un blanc dans la colonne précédente, selon leur hauteur réellement composée ; les titres restent avec au moins deux lignes de texte et l'ordre du texte est conservé. Toutes les planches, quelle que soit leur taille, peuvent avancer ou reculer dans leur mois. Celles qui laissent de la place au texte sont placées au-dessus des deux colonnes, séparées du texte par un interligne, plutôt que sur une page dédiée. Le titre du mois reste avant ses planches ; aucune planche ne passe dans un autre mois. Une ligne d'espace supplémentaire sépare la dernière légende d'un montage court pleine largeur de la reprise du texte. La première composition forme les montages à partir des suites de photos sans texte intercalé. Une recomposition peut rassembler les images d'une même page avec celles de la page précédente ou suivante, dans le même mois, même si du texte les sépare à la source. Une planche de huit photos peut accueillir une neuvième photo située sur la même page ou la page voisine, dans le même mois, pour éviter de l'isoler. Les planches de neuf sont conservées ; les autres groupes peuvent réunir jusqu'à neuf images. La longueur du texte n'entre pas dans cette décision. Une fois un montage choisi, son placement est indépendant de son point d'apparition dans le texte ; les paragraphes conservent leur ordre. Il ne coupe pas les colonnes au milieu de la page. Une photo terminant la colonne de gauche est alignée en bas de cette colonne. Les montages de quatre photos forment systématiquement deux paires séparées par la gouttière de 6 mm ; chaque légende datée reste centrée directement sous sa photo, puis le texte reprend sous la composition. À partir de quatre photos consécutives, les images sont regroupées en planche ; celle-ci partage sa page avec le texte quand sa hauteur le permet et occupe sinon une page dédiée. Les rangées sont disposées en 2 + 2 pour quatre photos, 2 + 1 + 2 pour cinq photos, 3 + 3 pour six, 2 + 3 + 2 pour sept 3 + 2 + 3 pour huit et 3 + 3 + 3 pour neuf, avec 6 mm entre les images et une légende sous chacune. Les séries plus longues sont divisées par groupes de huit ou neuf photos ; les éventuelles une à quatre photos restantes forment aussi une planche, sans imposer une page dédiée. Si ces dernières ont des formats incompatibles pour une rangée, elles restent en séquence sur cette planche. Les compositions de trois photos alternent entre une pleine largeur suivie de deux côte à côte et deux côte à côte suivies d'une pleine largeur. L'ordre des images peut varier à l'intérieur d'une planche pour rapprocher les formats voisins, uniquement dans une séquence consécutive ; le texte garde son ordre. Dans tous les montages, les photos alignées sont recadrées au format majoritaire de la composition, en réunissant les formats proches à 5 % près. En cas d'égalité, le premier format rencontré est retenu. Le recadrage est centré et réalisé dans le PDF, sans déformation, réencodage ni modification des fichiers images. Chaque rangée conserve des cadres de mêmes dimensions. Les images seules, y compris celles occupantant une rangée pleine largeur, gardent leurs proportions. Les paires des montages 1 + 2, 2 + 1, 2 + 2 et 2 + 1 + 2 respectent les deux colonnes de texte et leur gouttière de 6 mm ; seules les grandes images la traversent. La réduction en hauteur porte sur les images, sans réduire la gouttière ni les légendes. Dans une composition à trois images, la paire garde sa largeur maximale et l'image isolée reçoit la hauteur restante. Si la paire seule ne tient pas, l'ensemble est réduit proportionnellement. La disposition de départ varie entre carnets. Le placement d'une planche laisse au moins huit lignes de texte par colonne ; sinon, elle occupe une page dédiée, recomposée sur toute la hauteur disponible. Les deux colonnes effectivement visibles sont mesurées avant d'en réduire la hauteur, sans compter les photos des pages ultérieures. Le contrôle utilise le tassement réel de LuaLaTeX, y compris le resserrement local d'interlignage autorisé ; une hauteur naturelle trop grande ne suffit pas à rejeter la planche. Une illustration en colonne qui bloque le texte sous une planche peut être reportée dans la file des planches, avec sa légende, sans changer l'ordre du texte. Si le texte reste insécable, la planche est reportée sans débordement dans les marges. Toutes les légendes sont centrées sous les images et portent la date complète de la journée ; le titre d'une journée sans texte est omis. Un pourcentage en fin de légende, par exemple `80%`, règle la largeur d'une image seule ou de l'image pleine largeur d'une composition à trois. Les images sont converties en JPEG dans le cache du profil, identifié par leur hash ; les originaux ne sont pas modifiés. Les images JPEG, PNG, WebP et AVIF lisibles par Pillow sont prises en charge. Les dimensions et marges du profil restent appliquées ; sans valeurs explicites, le carnet utilise le format 209,55 × 279,4 mm, des marges intérieure/extérieure de 22/16 mm et haute/basse de 22/16 mm.

`tools/export_pdf.py` partage la sélection des billets, les profils, Pandoc, LuaLaTeX, les caches, les volumes et les couvertures. `tools/pdf_compact.py` compose le layout compact ; `tools/pdf_carnet.py` compose le carnet illustré ; `tools/pdf_carnet.lua` ajuste les illustrations d'une colonne à partir des boîtes mesurées par LuaLaTeX. `tools/pdf_export.py` reste le point d'entrée de `pdf.sh`.

Exemple de profil autonome, à lancer avec `./pdf.sh pdp_color` :

```yaml
pdp_color:
  layout: carnet
  include: [carnets]
  exclude: []
  title: "Carnets"
  justification: true
```

Le filtre `include` reste indépendant du layout. Dans le vault tcrouzet, le tag utilisé est `carnets`, au pluriel.

En layout `compact`, le numéro de page apparaît en bas des colonnes, centré dans l'entrecolonne, en tenant compte des marges en miroir. Le bas du chiffre reste à l'intérieur de la zone de texte, au-dessus de la marge basse définie dans le YAML. Chaque volume se termine par un achevé d'imprimer centré sur toute la page, en bas de la dernière page paire, sans folio. Des pages sont ajoutées si nécessaire pour réserver ce bas de page sans empiéter sur les colonnes du texte ; les pages blanches ajoutées n'affichent pas de folio non plus. L'achevé indique la date locale de génération, sans heure ni fuseau, et le nombre de signes arrondi au dixième de million, par exemple « 8,5 millions de signes ». Ce total compte le texte normalisé en Unicode NFC des seuls articles inclus, titres et dates compris, espaces compris ; il exclut les sauts de ligne, les balises et marques de mise en page, les URL des QR, les numéros de page, la garde et l'achevé lui-même. L'achevé et les pages ajoutées sont inclus dans la pagination et dans le plafond si `limit: true`.

LaTeX met les matrices des QR en cache dans `_temp/pdf-<site>/archive.aux`, partagé entre les volumes. Les QR des autres volumes sont conservés. Un changement de format ou de marges réutilise les QR dont l'URL et les paramètres d'encodage sont inchangés ; seule la composition doit être refaite. Le premier calcul des QR est plus long que leur réutilisation.

### Synchroniser le miroir Markdown

```sh
./sync_md.sh tcrouzet
./sync_md.sh 727
```

Cette commande utilise `export_github_md`, recopie les Markdown publiés et
supprime ceux qui ne le sont plus. Elle est utile même si la base ne signale
aucune modification.

### Assets statiques

Si `static_folder: "static"` est défini, chaque `gen.py` synchronise
`vault/static/` vers `export/static/` : les fichiers nouveaux ou modifiés sont
copiés et ceux supprimés de la source sont retirés de la cible.

## Import WordPress (historique)

`tools/wp_export.py` et ses paramètres `WP_DB_*`, `OLD_IMG_DIR`, `IMG_SUB_DIR`
et `EXCLUDE` ne servent qu’à une migration historique depuis WordPress. Ils
sont conservés en bas du modèle de configuration pour reproduire une ancienne
importation, mais ne sont nécessaires ni à l’édition Markdown, ni à la
génération quotidienne, ni aux synchronisations.

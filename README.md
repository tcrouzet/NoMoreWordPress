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
├── page/                  pages (dossier déclaré dans `pages`)
│   └── access.md
├── books/                 livres (type spécifique)
│   └── mon-livre.md
├── routes/                routes (type spécifique)
│   └── g727.md
├── _i/                    images partagées ou placées à la racine du vault
├── static/                fichiers copiés tels quels vers export/static/
└── comments/              commentaires associés (si `vault_comments` est défini)
```

### Comment un fichier est classé

Le chemin relatif du fichier détermine son type :

| Emplacement | Type généré | Comportement |
| --- | --- | --- |
| `AAAA/MM/fichier.md` | billet (`type: 0`) | URL datée, indexé dans le journal si publié. |
| Racine du vault (`contact.md`, `727.md`, etc.) | page (`type: 1`) | URL de page ou `permalink` du front matter ; publication seulement avec un tag date. |
| Un dossier listé dans `pages` | page (`type: 1`) | Page non horodatée en interne, mais non publiée sans tag date. |
| `books/` | livre (`type: 2`) | Gabarit et index bibliographique éventuels. |
| `routes/` | route (`type: 4`) | Gabarit et rubriques de routes. |
| `home.md` | accueil | Page spéciale de la configuration. |
| `footer.md` | contenu global | Non affiché comme article ; alimente le footer et le menu configuré. |

Un dossier doit être ajouté à `pages` lorsqu’il contient des fichiers qui
doivent être classés comme pages plutôt que comme billets. Les fichiers à la
racine sont déjà reconnus comme pages ; il n’est donc pas nécessaire de les
ajouter à `pages`. Le nom et le chemin peuvent être différents de l’URL finale :
utiliser `permalink` dans le front matter pour imposer une URL précise.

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
| `pages` | Dossiers dont les Markdown deviennent des pages non horodatées. |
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
permalink: /ma-page/
date: 2026-09-26T06:00:00Z
header_button: Inscription
header_link: https://example.org/inscription
poster: 1
comments: false
---
```

Champs courants : `layout`, `title`, `description`, `metatitle`,
`metadescription`, `permalink`, `date`, `end_date`, `header_title`,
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

Les pages suivent la même règle de publication : elles doivent aussi porter un
tag date pour être publiées. Leur classement interne dépend ensuite du dossier
ou de leur `permalink`.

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
./pdf.sh tcrouzet
./pdf.sh 727
./pdf.sh cover          # seulement les couvertures de tcrouzet
./pdf.sh 727 cover      # seulement les couvertures de 727
```

Pandoc et LuaLaTeX doivent être installés (TeX Live/MacTeX complet). L'export lit la base existante en lecture seule via `get_blog_posts()`, reprend ses URL et classe les articles du plus ancien au plus récent. Les pages, livres et articles marqués `private` ou `invisible` sont exclus. La liste `pdf_exclude`, à la racine du YAML du site, exclut aussi tout article portant l'un des tags indiqués, même si ce n'est pas son premier tag. Ces exclusions concernent uniquement le PDF. L'export ne régénère ni ne publie le site.

Sans limite, le résultat est `_output/<site>.pdf`, accompagné d'un index `_output/<site>.csv` avec les URL et les pages de début et de fin. Avec la limite activée, la commande génère `_output/<site>-volume-1.pdf`, puis les volumes suivants jusqu'à épuisement des articles, chacun avec son index CSV. Elle affiche leur nombre de pages et leur dernier article. Les anciens fichiers d'export ne sont pas supprimés.

Le mode `cover` ne recompose pas les intérieurs, ne touche pas aux CSV et ne lit pas la base SQLite. Il utilise les PDF déjà présents dans `_output/`, dont LuaTeX relit le nombre réel de pages, et leurs index CSV pour retrouver les années. Avec `pdf.limit: true`, il traite les fichiers `<site>-volume-N.pdf` existants ; sinon `<site>.pdf`. Les PDF intérieurs et leurs CSV doivent donc déjà exister. Ce mode convient aux changements de couleur, de débord ou de présentation de la couverture ; un changement du format intérieur exige d'abord une génération complète.

Le format se règle dans la section `pdf` de `sites/<site>.yml`. Toutes les dimensions sont en millimètres ; les marges intérieure et extérieure sont en miroir. Les clés `top-magin` et `bottom-magin` sont conservées telles quelles.

```yaml
pdf_exclude:
  - "digest"

pdf:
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
  cover: # facultatif : couverture broché séparée, dimensions en mm
    spine-per-page: 0.05969 # par page du PDF, pas par feuille
    bleed: 3.175
    safe-margin: 3.175
    margin: 10 # retrait supplémentaire du texte de première, ajouté à safe-margin
    spine-safe-margin: 1.5875
    color: "F7F4B1" # couleur de première/quatrième et du texte sur le dos
    spine-color: "0" # noir ; sinon 6 chiffres hexadécimaux sans #
    spine-overlay: 10 # débord du fond du dos, en mm de chaque côté
```

Le PDF intérieur commence par une page de garde blanche, textes centrés : `pdf.title`, `pdf.author` et années du premier et du dernier article effectivement inclus, sans mention du numéro de volume. Sans ces deux champs, le titre et l'auteur du site sont repris. Le texte de `pdf.copyright` apparaît en bas de cette page ; à défaut, le copyright reprend l'auteur et l'année de génération. Le verso reste entièrement blanc. Ces deux pages n'affichent pas de numéro mais sont comptées : le texte et les positions de l'index CSV commencent donc page 3.

Avec `pdf.type: paperback` et `pdf.cover`, chaque intérieur reçoit une couverture dépliée séparée : `_output/<site>-cover.pdf` ou `_output/<site>-volume-N-cover.pdf`. Une seule page, quatrième à gauche, dos au centre et première à droite, sans traits de coupe imprimés. Le gabarit `tools/pdf_cover.tex` affiche le titre, les années des articles inclus et l'auteur. La quatrième reste vierge. `color` définit la couleur de première/quatrième et celle du texte sur le dos ; `spine-color` celle du fond du dos. Ces couleurs utilisent 6 chiffres hexadécimaux sans `#` ; `"0"` signifie noir. Sans ces paramètres, le jaune `FFD500` et le noir sont conservés. Sans `pdf.cover`, aucune couverture n'est générée ; cette formule n'est pas appliquée aux autres reliures.

Le dos vaut `nombre réel de pages du PDF intérieur × spine-per-page`, garde, pages blanches et achevé compris. La largeur totale vaut `2 × page_width + dos + 2 × bleed` ; la hauteur vaut `page_height + 2 × bleed`. `spine-overlay` étend le fond du dos sur la première et la quatrième, de chaque côté, sans changer l'épaisseur physique du dos ni les dimensions de la planche ; sa valeur par défaut est 0. Le texte de première reçoit un retrait de `safe-margin + margin` depuis la bande débordante et la coupe extérieure ; `margin` vaut 0 par défaut. Son centrage horizontal porte sur la zone imprimée colorée, hors fond perdu et hors débord du dos. Le titre conserve sa position verticale ; les dates sont à mi-distance du titre et du nom de l'auteur. `spine-safe-margin` réserve le retrait de chaque côté du titre de tranche, indépendamment de `margin`. Ce titre s'agrandit ou se réduit sans déformation pour occuper au maximum 80 % de la zone sûre du dos en largeur et en longueur ; si les deux marges occupent toute la largeur du dos, son titre est omis et l'export le signale. Les coefficients sont à adapter au papier et aux consignes de l'imprimeur.

`limit: false` exporte tout le blog, même au-delà de `max-pages`. Avec `limit: true`, chaque volume respecte le plafond, garde et verso compris, et se termine si possible sur la dernière année entière qui y tient. Le volume suivant reprend au premier article non inclus, sans omission ni doublon. L'année est celle de la date de publication enregistrée en base. Si aucune année entière ne tient, le volume conserve les articles complets tenant dans le plafond et le signale. Si le premier article et les deux pages liminaires dépassent à eux seuls la limite, l'export s'arrête avec une erreur et le PDF précédent reste intact. Sans section `pdf`, le format initial 209,55 × 279,4 mm est conservé, sans limite.

Le gabarit `tools/pdf_export.tex` conserve les deux colonnes, Barlow Condensed 7/7,5 points et les QR de 15 mm. `pdf.justification: true` justifie les paragraphes ; `false` (valeur par défaut) conserve l'alignement à gauche. La césure automatique est désactivée dans les deux cas pour faciliter l'OCR. Les listes numérotées utilisent des étiquettes à largeur naturelle pour garder les numéros dans la colonne, même à plusieurs chiffres. Les italiques et les gras italiques utilisent leurs vraies fontes Barlow Condensed. Les balises HTML `<sup>` et `<sub>` sont conservées par Pandoc pour les exposants et les indices. Les libellés des liens sont soulignés ; leurs adresses ne sont pas ajoutées au texte. Les images sont omises, les légendes déjà présentes dans le texte sont conservées. Les polices de secours Noto, DejaVu et Harano Aji servent uniquement aux caractères absents de Barlow. Les fichiers intermédiaires restent dans `_temp/pdf-<site>/` ; les bibliothèques Python PDF ne sont pas nécessaires.

Le numéro de page apparaît en bas des colonnes, centré dans l'entrecolonne, en tenant compte des marges en miroir. Chaque volume se termine par un achevé d'imprimer centré sur toute la page, en bas de la dernière page paire, sans folio. Des pages sont ajoutées si nécessaire pour réserver ce bas de page sans empiéter sur les colonnes du texte ; les pages blanches ajoutées n'affichent pas de folio non plus. L'achevé indique la date locale de génération, sans heure ni fuseau, et le nombre de signes arrondi au dixième de million, par exemple « 8,5 millions de signes ». Ce total compte le texte normalisé en Unicode NFC des seuls articles inclus, titres et dates compris, espaces compris ; il exclut les sauts de ligne, les balises et marques de mise en page, les URL des QR, les numéros de page, la garde et l'achevé lui-même. L'achevé et les pages ajoutées sont inclus dans la pagination et dans le plafond si `limit: true`.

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

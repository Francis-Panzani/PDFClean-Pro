# PDFClean Pro

PDFClean Pro analyse les documents PDF et réduit leurs espaces blancs verticaux.
Ce guide décrit les commandes de la version 0.1.0.

## Installation

Avec Python 3.12 ou plus récent, ouvre un terminal dans le dossier du programme
et lance la commande suivante.

```bat
python -m pip install -e .
```

## Commandes

| Commande | Rôle |
| --- | --- |
| `pdfclean analyse "document.pdf"` | Affiche dans le terminal le nombre d’en-têtes, de pieds de page et de numéros de page détectés, ainsi que le détail des titres et des fonds repérés. |
| `pdfclean space "document.pdf"` | Réduit les espaces blancs verticaux et crée `document_space.pdf` dans le dossier du PDF d’entrée. La pagination peut changer. |
| `pdfclean space "document.pdf" --output "document_compact.pdf"` | Compacte le PDF et utilise le nom ou le chemin indiqué pour la sortie. |
| `pdfclean info` | Affiche les informations sur l’application. |

Utilise des guillemets autour des noms ou chemins contenant des espaces.

Pendant le compactage, `space` indique la page du PDF d’origine en cours de
traitement, par exemple `Page source 12/530`. Pendant l’analyse du PDF, puis
pendant son enregistrement, il affiche le temps écoulé, par exemple
`Enregistrement du PDF… 2 min 05 s`. L’enregistrement passe par un fichier
provisoire, placé dans le dossier du PDF de sortie et supprimé à la fin.

## Options

| Option | Où l’utiliser | Effet |
| --- | --- | --- |
| `-h`, `--help` | Après `pdfclean` ou après une commande | Affiche l’aide générale ou l’aide de la commande. |
| `-V`, `--version` | Après `pdfclean` | Affiche le numéro de version. |
| `--output "fichier.pdf"` | Avec `space` | Définit le chemin du PDF de sortie. Sans cette option, le nom d’entrée reçoit le suffixe `_space` avant `.pdf`. |

## Réglages

Les réglages de `space` se trouvent dans `src/pdfclean/config.py`. Avec une
installation par `pip install -e .`, une valeur modifiée sert dès la commande
suivante.

| Réglage | Valeur par défaut | Effet |
| --- | --- | --- |
| `space_max_blank_lines` | `4.0` | Les espaces d’une même page du PDF d’origine, entre deux paragraphes ou sous un titre, sont conservés jusqu’à ce nombre de lignes vides. Un espace plus grand est réduit à ce nombre de lignes. |
| `space_lines_after_frame` | `1.0` | Nombre minimal de lignes vides sous chaque cadre, ou sous la ligne de texte qui dépasse du cadre. `0` : aucun minimum. |
| `space_lines_before_title` | `1.0` | Nombre minimal de lignes vides au-dessus de chaque titre, sauf en haut de page. `0` : aucun minimum. |

Une ligne vide a la hauteur d’une ligne du texte courant. Le texte qui passe
d’une page du PDF d’origine à la suivante est recollé avec l’interligne
habituel du document : les marges du bas et du haut de page disparaissent.
Quand une phrase s’arrête sur une ligne courte en bas d’une page et reprend
en haut de la suivante par une minuscule, les mots de la page suivante
complètent la ligne courte et la fin du paragraphe est redécoupée. Les mots
sont déplacés tels quels, sans recréer le texte ; un paragraphe avec une
image, un dessin, un titre ou une autre taille de texte que le texte courant
n’est pas redécoupé. Un
cadre est un contour visible, sans fond, au moins aussi large que la moitié de
la page : les cellules des tableaux et les filets ne sont pas concernés. Quand
un titre suit directement un cadre, une seule ligne vide les sépare.

## Exemples

Cette commande compacte `moncours_space.pdf` dans un nouveau fichier.

```bat
pdfclean space "moncours_space.pdf" --output "moncours_compact.pdf"
```

Cette commande enregistre le résultat de l’analyse dans un fichier texte.

```bat
pdfclean analyse "moncours_space.pdf" > "analyse.txt"
```

L’aide est disponible pour chaque commande.

```bat
pdfclean --help
pdfclean analyse --help
pdfclean space --help
pdfclean info --help
```

## Interface graphique

Double-cliquer sur `Lancer-PDFClean.bat`, sélectionner le PDF avec
« Parcourir… », puis cliquer sur « Traiter le PDF ».
La sortie proposée est `nom_spaceless.pdf` dans le dossier du PDF source.
Le chemin reste modifiable et le PDF source est conservé.
L'interface utilise le moteur de cette version corrigée.
Le lanceur utilise l'environnement `.venv` local ou celui du dossier parent.
Le lanceur utilise le Python principal de cet environnement si `pypdf`
n'est pas disponible dans l'environnement virtuel.

L'interface affiche la page source en cours (`Page source X/Y`), puis
« Enregistrement du PDF… ». Pendant l'analyse initiale, elle indique
« Analyse du PDF… ». Il n'y a pas d'animation de progression.
La croix de la fenêtre arrête le traitement et ferme le programme.

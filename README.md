# MicroScope Studio

Application Windows pour observer, photographier, filmer et annoter ce que voit un
microscope USB — et mesurer les températures d'une caméra thermique UVC (KIPRIM MT160).

![Aperçu de la fenêtre](docs/apercu_fenetre.png)

## Ce que fait l'application

- **Vue en direct** du microscope USB, en grand, avec zoom (molette), déplacement
  (glisser) et **plein écran** sur le grand écran (F11).
- **Photos horodatées** (date et heure incrustées dans l'image + fichier de
  métadonnées jumeau).
- **Vidéos** horodatées, avec durée incrustée pendant l'enregistrement.
- **Annotations** sur les photos : crayon, lignes, flèches, rectangles, ellipses,
  textes, plus un **commentaire** écrit. L'original n'est jamais modifié.
- **Galerie** : relire, commenter, annoter, ouvrir ou supprimer les captures.
- **Deux thèmes**, sombre et clair, commutables à chaud depuis le menu
  **Affichage → Thème** et mémorisés d'une session à l'autre.
- **Caméra thermique** : image colorisée (palettes), mesure au curseur, au centre,
  minimum, maximum, moyenne d'une zone, points de mesure, export de la matrice de
  températures en CSV.
- **Calibration** de la thermique en deux points, pour obtenir de vrais °C même
  quand la caméra ne transmet qu'un niveau proportionnel.
- **Diagnostic thermique** : décrit précisément le flux brut d'un périphérique
  (format, plage de valeurs, interprétation) pour comprendre un modèle inconnu.

## Démarrer

### Version déjà compilée

1. Ouvrir le dossier `dist\MicroScope Studio\`.
2. Double-cliquer sur **`MicroScope Studio.exe`**.
   Le dossier `dist` peut être copié où vous voulez ; tout est dedans.

### Depuis les sources (développement)

```bat
python -m pip install --user -r requirements.txt
python microscope_studio.py
```

ou double-cliquer sur `lancer.bat` (installe les dépendances manquantes puis lance).

### Fabriquer l'exécutable

```bat
construire_exe.bat
```

L'exécutable apparaît dans `dist\MicroScope Studio\`. Le script réinstalle
PyInstaller, régénère l'icône et recompile.

### Fabriquer l'installeur

```bat
fabriquer_installeur.bat
```

Le résultat est `dist\MicroScope Studio Setup 1.5.0.exe` : un seul fichier à
transmettre ou à copier, qui installe l'application sans droits administrateur
dans `%LOCALAPPDATA%\Programs\MicroScope Studio`, en français, avec un raccourci
dans le menu Démarrer (et sur le Bureau si on le demande) et un désinstalleur
visible dans **Paramètres → Applications**. La désinstallation ne touche pas aux
photos, vidéos ni aux réglages : ils restent dans le dossier des captures
(`Pictures\Microscope` par défaut) et dans `%APPDATA%\MicroScopeStudio`.

Le script cherche Inno Setup sur la machine et, s'il manque, il indique la
commande d'installation ; il fabrique aussi l'exécutable s'il n'existe pas
encore. Le script de compilation s'appelle `installateur.iss` : la version, le
nom de l'application et les raccourcis s'y modifient directement.

Prérequis (une seule fois) :

```bat
winget install --id JRSoftware.InnoSetup --exact
```

## Prise en main

1. Brancher le microscope, puis cliquer sur **Rafraîchir les caméras**.
2. Choisir le microscope dans la liste **Microscope**. Le choix est mémorisé :
   les fois suivantes, la connexion est automatique.
3. Brancher la caméra thermique et la choisir dans la liste **Thermique**
   (elle reste facultative).
4. Travailler : `F2` photo, `F3` vidéo, `Ctrl+E` annoter, `Ctrl+G` galerie.

| Raccourci | Action |
|---|---|
| `F2` | Photo horodatée |
| `F3` | Démarrer / arrêter la vidéo |
| `F4` | Photo thermique (PNG + CSV de mesures) |
| `Ctrl+E` | Annoter la dernière photo |
| `Ctrl+G` | Galerie |
| `F11` | Plein écran (Échap pour revenir) |
| `F1` | Aide dans l'application |
| `Ctrl+Q` | Quitter |

## Apparence

Le menu **Affichage → Thème** propose deux thèmes : **Sombre** (par défaut) et
**Clair**. Le changement est immédiat, sans redémarrage, et le choix est retenu
dans les réglages.

![Thème clair](docs/apercu_fenetre_clair.png)

Chaque thème a sa feuille de style (`app/ui/theme_sombre.qss`,
`app/ui/theme_clair.qss`) et sa palette (`app/ui/theme.py`) : les zones dessinées
à la main — image, surimpressions, barre de couleurs, curseur, points de mesure —
suivent le thème actif.

## Où sont rangées les captures

Par défaut : `C:\Users\<vous>\Pictures\Microscope\`, avec un sous-dossier par jour.

```text
Images\Microscope\
└─ 2025-03-14\
   ├─ micro_2025-03-14_09-12-03.jpg      photo (horodatage incrusté)
   ├─ micro_2025-03-14_09-12-03.json     métadonnées : appareil, réglages, commentaire
   ├─ micro_2025-03-14_09-12-03_annote.jpg   version annotée
   ├─ therm_2025-03-14_09-15-40.png      capture thermique colorisée
   ├─ therm_2025-03-14_09-15-40_mesure.csv   matrice des températures, en °C
   ├─ therm_2025-03-14_09-15-40.json     min / max / centre, palette, échelle
   ├─ video_2025-03-14_09-20-11.mp4
   └─ video_2025-03-14_09-20-11.json     durée, images par seconde, appareil
```

Le dossier se change dans **Réglages**.

## Caméra thermique : ce qu'il faut savoir

Une caméra thermique UVC bon marché ne fournit pas d'API : elle diffuse une image
dont les pixels portent la mesure. L'application reconnaît les formats suivants :

| Encodage | Signification | Mesures en °C |
|---|---|---|
| `empilé · K×64` | mesure 16 bits petit-boutiste dans une trame YUY2, échelle kelvin ×64 | Oui, directement |
| `empilé · K×100` | même structure, échelle centi-kelvin | Oui, directement |
| `Y16 · K×100` | 16 bits, kelvin ×100 | Oui, directement |
| `Y16 · K×64` | 16 bits, kelvin ×64 | Oui, directement |
| `YUY2 · 16 bits` | mesure répartie sur l'octet de luminance et la chrominance | Après calibration |
| `8 bits` | simple niveau 0-255, sans échelle absolue | Après calibration |

Le mode **Automatique** identifie la structure du flux et l'échelle à partir des
valeurs observées. Si la caméra ne transmet pas d'échelle absolue, l'affichage
indique **« niveau »** et non des °C : c'est exactement ce que corrige la
calibration deux points.

### Cas du KIPRIM MT160 (vérifié sur le matériel)

Le MT160 se présente comme une webcam UVC diffusant **« YUY2 160×240 à 25 i/s »**.
Ce que l'appareil envoie réellement :

- 240 lignes de 320 octets, soit **76 800 octets** par trame ;
- la moitié haute du tampon est du **bourrage** (octets hauts à `0x80`) ;
- les **120 lignes basses** contiennent l'image 160×120, chaque pixel étant un
  entier 16 bits petit-boutiste : octet bas dans la luminance, octet haut dans la
  chrominance ;
- l'échelle est **kelvin × 64** : `T (°C) = valeur / 64 − 273,15`.

L'appareil ne s'ouvre **qu'en Media Foundation** (DirectShow échoue sur cet index),
ce que l'application essaie en premier. Il reste aussi **muet environ 3 secondes**
après l'ouverture (obturateur interne) : les trames uniformes sont ignorées et
l'écran affiche « Démarrage du capteur thermique ».

Résultat mesuré sur une scène de bureau : 26,9 à 33,2 °C, ce qui est cohérent.
Si l'image te paraît retournée ou en miroir, signale-le : l'orientation se règle
en une ligne.

### Quand elle marche sur un PC et pas sur un autre

Quand la thermique ne répond pas, l'application **écrit automatiquement** un
rapport dans `Pictures\Microscope\_diagnostic\thermique_<date>.txt` et propose
d'ouvrir le dossier : il contient la liste des caméras vues par Windows, les
essais d'ouverture (index et backend) et ce que chaque flux contient vraiment.
C'est la pièce à transmettre en cas de panne.


Windows numérote les caméras **séparément pour DirectShow et pour Media
Foundation**, et cet ordre dépend de l'historique des branchements de la machine.
La thermique peut donc être « 2 » sur un PC et « 4 » sur un autre, ou porter le
même numéro qu'une autre caméra sur l'autre backend. Le nom ne suffit pas non
plus : beaucoup de modules s'appellent tous « USB Camera ».

L'application ne se fie donc plus au numéro : elle ouvre les caméras à tour de
rôle et regarde **ce qu'elles diffusent**. Un flux reconnu comme porteur de
mesures (16 bits, ou tampon empilé avec moitié de bourrage) est accepté ; une
image couleur est écartée et la recherche continue. La caméra et le backend qui
ont fonctionné sont mémorisés pour les démarrages suivants.

Deux outils dans le menu **Caméra** :

- **Rechercher la caméra thermique** : libère le microscope, essaie toutes les
  caméras sur les deux backends et garde celle qui transmet des mesures ;
- **Diagnostic thermique…**, bouton **Analyser toutes les caméras** : décrit pour
  chaque périphérique ce qu'il diffuse réellement (signature, forme, valeurs) et
  permet d'enregistrer le rapport dans `Pictures\Microscope\_diagnostic`.

### Flux « empiré » : image coupée en deux

Certains modules diffusent une trame de 160x240 alors que l'image utile fait
160x120 : l'autre moitié contient le tampon de mesure brut ou du bourrage.
L'application garde automatiquement la moitié qui ressemble à une image ; le
choix **Cadre** du panneau thermique permet de forcer *Moitié haute*, *Moitié
basse* ou *Entier* si le pilote range les choses autrement.

### Rotation, recadrage et contraste

Le panneau thermique propose trois réglages, mémorisés :

- **Cadre** : quelle moitié d'un flux empilé 160x240 afficher (*Auto*, *Moitié
  haute*, *Moitié basse*, *Entier*) ;
- **Rotation** : 0°, 90°, 180° ou 270° — l'image et les mesures tournent
  ensemble, les points de mesure sont effacés ;
- **Contraste** : renforce le contraste local (CLAHE). Utile quand le pilote
  écrase la dynamique du flux.

Les images agrandies (thermique 160x120) sont désormais rendues **en plus proche
voisin** : les pixels restent nets au lieu d'être lissés. Les images réduites
(microscope 1280x720) gardent le lissage, qui leur est favorable.

### Zoom

Chaque vue a ses boutons : **−**, le facteur (**100 %** pour ajuster), **+**.
La molette zoome, le glisser-déplacer déplace, le double-clic ajuste. Au menu
**Affichage** : *Zoom avant* (Ctrl++), *Zoom arrière* (Ctrl+-), *Ajuster*
(Ctrl+0) pour le microscope.

### Calibrer en deux points

1. Visez une surface dont la température est connue (verre d'eau glacée, eau
   bouillante, thermomètre posé à côté de la cible).
2. Cliquez sur **Calibrer**, puis sur la zone dans l'image thermique.
3. Saisissez la température réelle.
4. Recommencez avec une seconde cible nettement plus chaude, puis
   **Appliquer la calibration**.

La loi `T = a × niveau + b` est mémorisée pour cet appareil et appliquée à chaque
démarrage. Elle est aussi enregistrée dans les métadonnées des captures, et le
fichier CSV contient les températures corrigées.

### Identifier un modèle inconnu

**Caméra → Diagnostic thermique** ouvre le périphérique en brut et affiche :
résolution, type de données, minimum / maximum / médiane, et l'interprétation
probable. Le bouton d'enregistrement écrit un rapport texte, un JSON et quelques
trames brutes (`.npy`) dans `Images\Microscope\_diagnostic\`.

C'est ce rapport qui a permis d'établir le format du **KIPRIM MT160** décrit plus
haut. Le diagnostic libère automatiquement la caméra, l'analyse, puis la
reconnecte : on peut donc le lancer sans fermer l'application.

## Structure du code

```text
Microscope/
├─ app/
│  ├─ main.py              point d'entrée (--smoke, --selftest)
│  ├─ assets/              icône
│  ├─ core/
│  │  ├─ devices.py        énumération des caméras UVC (sans les ouvrir)
│  │  ├─ discovery.py      reconnaissance d'une caméra par ce qu'elle diffuse
│  │  ├─ capture.py        thread de capture du microscope
│  │  ├─ thermal.py        décodage, palettes, calibration, diagnostics
│  │  ├─ recorder.py       enregistrement vidéo
│  │  ├─ library.py        rangement, métadonnées, commentaires
│  │  ├─ overlay.py        horodatage incrusté
│  │  ├─ imageio.py        lecture/écriture tolérante aux chemins accentués
│  │  └─ settings.py       réglages persistants
│  └─ ui/
│     ├─ main_window.py    fenêtre principale
│     ├─ image_view.py     affichage, zoom, surimpressions, barre de couleurs
│     ├─ annotator.py      éditeur d'annotations et de commentaires
│     ├─ gallery.py        galerie
│     ├─ dialogs.py        réglages, calibration, diagnostic, aide
│     ├─ theme.py          thèmes : palettes et couleurs des vues
│     ├─ theme_sombre.qss  feuille de style sombre
│     └─ theme_clair.qss   feuille de style clair
├─ tools/                  tests et outils (voir plus bas)
├─ lancer.bat              lancement en développement
├─ construire_exe.bat      fabrication de l'exécutable
├─ fabriquer_installeur.bat  fabrication du programme d'installation
├─ installateur.iss        script Inno Setup (version, raccourcis)
└─ microscope_studio.py    point d'entrée de l'exécutable
```

Les réglages sont dans `%APPDATA%\MicroScopeStudio\settings.json`.

## Tests et vérifications

```bat
python tools\autotest.py      :: noyau : photos, vidéos, thermique, calibration
python tools\uitest.py        :: interface : annotations, galerie, réglages
python tools\screenshot.py docs clair   :: rendu des fenêtres, thème de départ
python app\main.py --selftest     :: rapport d'environnement et de caméras
```

`--selftest` écrit aussi le rapport dans le dossier des captures
(`Pictures\Microscope\_diagnostic\autotest.txt`), ce qui permet de vérifier
l'exécutable (qui n'a pas de console).

## Dépannage

| Symptôme | À vérifier |
|---|---|
| Aucune caméra listée | Câble USB, puis **Rafraîchir les caméras**. L'énumération passe par DirectShow et ne bloque jamais. |
| « La caméra ne répond pas » | Elle est utilisée par une autre application (Teams, Zoom, Appareil photo, navigateur) ou bloquée par les paramètres de confidentialité Windows. |
| Image trop sombre / trop claire | **Réglages pilote** ouvre les réglages DirectShow (exposition, gain, balance des blancs). |
| Vidéo qui ne s'ouvre pas dans un lecteur | Choisir un autre codec dans les réglages, ou lire avec VLC. |
| Températures absurdes | Lancer **Diagnostic thermique**, puis forcer l'encodage dans les réglages, ou calibrer en deux points. |

## Limites connues

- Pas d'enregistrement audio (le microscope n'a pas de micro, et la thermique
  n'en a pas non plus).
- Une caméra dont le pilote se bloque suspend son flux : l'application reste
  utilisable et le signale, mais ne peut pas forcer le pilote à répondre.
- La justesse absolue des mesures thermiques dépend du capteur : sans calibration,
  considérez les valeurs comme relatives.

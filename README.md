# Save Desktop Flatpak — dépôt personnel, mis à jour automatiquement

Ce dépôt est un **fork personnel** de
[vikdevelop/SaveDesktop](https://github.com/vikdevelop/SaveDesktop)
(GPL-3.0-or-later), publié comme **dépôt Flatpak personnel signé** sur GitHub
Pages sous l'identifiant `io.github.ysolo.SaveDesktop`.

Il n'est **pas officiel** et n'est **pas publié sur Flathub** ; la version
officielle reste disponible sous l'identifiant `io.github.vikdevelop.SaveDesktop`.

## Pourquoi ce dépôt existe

Save Desktop officiel sauvegarde correctement les thèmes, polices, extensions
et réglages dconf, mais bute sur trois points précis de cette installation :

- **Flatpaks incomplets à la restauration** : la liste ne contient que des
  identifiants d'applications et l'import réinstalle tout depuis Flathub.
  Les applications venant de dépôts Flatpak personnalisés (Chipload, Concat,
  CrealityPrint, Encrust, InkCut, OpenCode, OpenDesign, PdfCraft, Pinokio,
  SolidCraft, Soundscaper, Svelpix, UVtools, VectorCraft…) échouent, les
  applications installées depuis un bundle local (Gerberino) sont perdues, et
  certaines références comme `org.electronjs.Electron2.BaseApp` ne se
  réinstallent pas par leur identifiant seul.
- **Fond d'écran absent de l'archive** : GNOME peut référencer une image hors
  de `~/.local/share/backgrounds` (ici `~/.config/background`). Seul le réglage
  dconf est sauvegardé ; l'image n'est pas copiée et le fond disparaît sur un
  autre PC.
- **Conflit d'identifiant** : publier le fork avec l'identifiant Flathub
  `io.github.vikdevelop.SaveDesktop` rendrait les mises à jour ambiguës.

Ce fork corrige ces trois points, suit automatiquement `upstream/main` et
publie son propre dépôt Flatpak signé.

## Installation

```bash
flatpak remote-add --user --if-not-exists savedesktop \
  https://y-solo.github.io/savedesktop-flatpak/savedesktop.flatpakrepo
flatpak install --user savedesktop io.github.ysolo.SaveDesktop
```

Le fork cohabite avec la version Flathub (autre identifiant). Si l'ancienne
version officielle n'est plus utile :

```bash
flatpak uninstall --user --delete-data io.github.vikdevelop.SaveDesktop
```

> Le fork utilise un nouvel identifiant : ses propres préférences Save Desktop
> (sauvegarde périodique, etc.) repartent des valeurs par défaut. Les archives
> `.sdar` / `.sd.zip` existantes restent lisibles et importables.

## Différences avec Save Desktop

### Flatpaks : plan de restauration complet

En plus des listes historiques `Flatpak_Apps/installed_flatpaks.sh` et
`Flatpak_Apps/installed_user_flatpaks.sh` (toujours générées pour rester
compatible avec les anciennes archives), la sauvegarde écrit
`Flatpak_Apps/flatpaks.json` :

```json
{
  "schema": 1,
  "generator": "io.github.ysolo.SaveDesktop",
  "apps": [
    {
      "id": "io.github.ysolo.Concat",
      "arch": "x86_64",
      "branch": "master",
      "installation": "user",
      "origin": "concat",
      "ref": "app/io.github.ysolo.Concat/x86_64/master",
      "bundle": null
    }
  ],
  "remotes": {
    "user": [
      { "name": "concat", "url": "https://Y-Solo.github.io/concat-flatpak/", "prio": 1 }
    ],
    "system": []
  }
}
```

- **Dépôts personnalisés** : les remotes utilisateur/système sont enregistrés
  avec URL, priorité et options (`no-gpg-verify`, `no-enumerate`, `disabled`,
  `filtered`), ainsi que leurs clés GPG (`~/.local/share/flatpak/repo/*.trustedkeys.gpg`
  copiées dans `Flatpak_Apps/keys/`). L'import ré-ajoute les remotes utilisateur
  manquants avec leur clé avant d'installer les applications ; pour les anciennes
  archives sans clé, il utilise le fichier `<remote>.flatpakrepo` du dépôt.
- **Référence exacte** : chaque application est installée depuis son dépôt
  d'origine avec son `ref` complet (`app/<id>/<arch>/<branche>`), ce qui couvre
  aussi `org.electronjs.Electron2.BaseApp` et les branches non stables. Un
  repli sur Flathub est tenté si le dépôt d'origine échoue.
- **Bundles locaux** : une application dont le dépôt d'origine n'a pas d'URL
  (ex. `gerberino-origin`) est exportée en `.flatpak` dans
  `Flatpak_Apps/bundles/` avec `flatpak build-bundle`, puis réinstallée depuis
  ce bundle sur la nouvelle machine.
- **Données utilisateur** : `Flatpak_Apps/flatpak-apps-data.tgz` reste géré
  comme avant (hors caches, applications décochées exclues), tout comme les
  options « Conserver les applications et données existantes » et la
  désinstallation des applications absentes de l'archive.
- **Steam** : les jeux et fichiers clients/runtime de
  `~/.var/app/com.valvesoftware.Steam` ne sont jamais copiés (sinon l'archive
  dépasse plusieurs centaines de Go). Seuls les données de compte et éléments
  utiles sont conservés : `config/` (hors `htmlcache`), `userdata/`,
  `steamapps/appmanifest_*.acf`, `steamapps/libraryfolders.vdf`, `local.vdf`
  et les sauvegardes hors Steam comme `Zomboid/`. Steam retélécharge jeux et
  runtime à la première utilisation sur la machine cible ; les exclusions sont
  calculées dynamiquement pour couvrir les futures versions de Steam.
  Une bascule dans l'interface (*Éléments à inclure* → *Applications Flatpak* →
  **Exclure les jeux Steam des données utilisateur**) permet de désactiver
  cette exclusion (clé GSettings `exclude-steam-games`, active par défaut).

Le plan est lu par `flatpaks_installer.py` lancé au premier login après
l'import ; les anciennes archives sans `flatpaks.json` retombent sur les
listes `installed_*.sh`.

### Fonds d'écran référencés par dconf

Pendant la sauvegarde, les valeurs `picture-uri`, `picture-uri-dark` et
`picture-filename` de `dconf-settings.ini` sont analysées. Si l'image existe
hors de `~/.local/share/backgrounds` et `~/.local/share/wallpapers` (par exemple
`~/.config/background` ou `~/Images/fond.jpg`), elle est copiée dans
`General/backgrounds/` sous un nom sûr, puis les URI dconf sont réécrites vers
`~/.local/share/backgrounds/<nom>` (le chemin est adapté au nom d'utilisateur
de la machine cible par Save Desktop). Les images système (`/usr/share/...`)
sont ignorées pour ne pas alourdir l'archive.

### Restauration sur un autre compte utilisateur

Les chemins `/home/<ancien_utilisateur>` (ou `/var/home/...`) sont réécrits
vers le home du compte cible dans `dconf-settings.ini`, `bookmarks` et les
autres fichiers texte de configuration (`.xml`, `.ini`, `.conf`, `.cfg`,
`.desktop`, `.json`, `.vdf`, `.xbel`), sans toucher aux fichiers binaires.
Les favoris Nautilus (`~/.config/gtk-3.0/bookmarks`) sont **fusionnés** avec
ceux déjà présents sur la machine cible au lieu de les écraser : les dossiers
favoris du compte cible sont conservés, ceux de l'archive sont ajoutés avec le
bon home.

### Identité et permissions

- Identifiant `io.github.ysolo.SaveDesktop`, icône, fichier `.desktop`,
  métadonnées AppStream et schéma GSettings renommés en conséquence.
- Manifeste : accès `--filesystem=home` (lecture des fonds d'écran hors
  `~/.local/share`), `~/.local/share/flatpak:ro`, `/var/lib/flatpak:ro`,
  `~/.var/app:ro` et `--talk-name=org.freedesktop.Flatpak` pour interroger le
  Flatpak de l'hôte via `flatpak-spawn --host`.
- L'interface et les textes restent ceux de Save Desktop ; l'application
  s'affiche simplement comme **Save Desktop**.

## Utilisation

- Lancer **Save Desktop** depuis le menu des applications, ou
  `flatpak run io.github.ysolo.SaveDesktop`.
- Données / cache du fork : `~/.var/app/io.github.ysolo.SaveDesktop/`.
- Mise à jour manuelle : `flatpak update --user io.github.ysolo.SaveDesktop`.
- Mises à jour automatiques : `uupd` sur Bluefin (`flatpak update --user`),
  comme les autres Flatpaks utilisateur.
- Tests locaux :

  ```bash
  python3 -m unittest discover -s tests
  ```

## Chaîne de confiance

| Élément | Qui le contrôle / ce qui est vérifié |
|---|---|
| Code amont | Dépôt `vikdevelop/SaveDesktop`, branche `main` (GPL-3.0-or-later), synchronisé automatiquement. |
| Modifications du fork | Commits de ce dépôt : `src/core/flatpak_backup.py`, `src/core/wallpapers.py`, `src/core/flatpaks_installer.py`, `src/core/de_config.py`, `src/gui/window.py`, renommage d'identifiant et manifeste. |
| Construction Flatpak | GitHub Actions (`publish.yml`), runtime `org.gnome.Platform` 51, manifeste `io.github.ysolo.SaveDesktop.json`. |
| Signature du dépôt | Clé GPG dédiée, **clé privée uniquement dans les secrets Actions** (`GPG_PRIVATE_KEY`, `GPG_KEY_ID`) ; clé publique dans `savedesktop.flatpakrepo`. |
| Hébergement | GitHub Pages pour ce dépôt (`https://y-solo.github.io/savedesktop-flatpak/`). |

Ce que cela ne garantit pas :

- le fork n'est pas affilié à vikdevelop ; en cas de changement important en
  amont, la synchronisation peut ouvrir une issue de conflit et le workflow
  échoue avant publication (l'ancienne version reste servie) ;
- les applications Flatpak restaurées proviennent de leurs dépôts d'origine
  (Flathub ou dépôts personnalisés Y-Solo) et de leurs clés GPG respectives ;
- les bundles locaux exportés dans une archive contiennent le code de
  l'application telle qu'installée sur la machine source.

## Synchronisation avec upstream

Le workflow `Build and publish Save Desktop Flatpak` s'exécute :

- à chaque push sur `main` ;
- tous les jours à 04:17 UTC ;
- manuellement (*Actions* → *Run workflow*, option `sync_upstream`).

Lors des exécutions planifiées ou manuelles avec `sync_upstream`, il fusionne
`vikdevelop/SaveDesktop:main` dans ce dépôt, pousse le résultat, construit le
Flatpak signé, met à jour le dépôt GitHub Pages et publie l'artefact
`SaveDesktop-flatpak`. En cas de conflit, il ouvre une issue « Conflit de
synchronisation avec upstream » et s'arrête sans publier. Le fichier
`README.md` de ce fork est conservé lors de la fusion (le README amont est
disponible dans `README.upstream.md`).

## Réparer / revenir en arrière

1. **Relancer le build** : *Actions* → *Build and publish Save Desktop Flatpak*
   → *Run workflow* (décocher `sync_upstream` pour reconstruire sans fusionner
   l'amont).
2. **Revenir à un commit antérieur** : `git revert <commit>` ou
   `git checkout <commit> -- <fichiers>` puis pousser sur `main`.
3. **Vérifier localement** :

   ```bash
   flatpak run --user --command=sh io.github.ysolo.SaveDesktop -c \
     'flatpak-spawn --host flatpak list --app --columns=application | wc -l'
   ```

4. **Reconstruire en local** (nécessite `flatpak-builder`) :

   ```bash
   flatpak install --user --noninteractive -y flathub \
     org.gnome.Platform/x86_64/51 org.gnome.Sdk/x86_64/51
   flatpak-builder --user --force-clean --disable-rofiles-fuse \
     --repo=repo build-dir io.github.ysolo.SaveDesktop.json
   ```

## Désinstallation

```bash
flatpak uninstall --user --delete-data io.github.ysolo.SaveDesktop
flatpak remote-delete --user savedesktop
```

## Notes de version

- Base amont : `vikdevelop/SaveDesktop` branche `main` (version 4.2,
  `7d866fbb`, 30/12/2026), synchronisée automatiquement par le workflow.
- Identifiant Flatpak : `io.github.ysolo.SaveDesktop`.
- Licence : GPL-3.0-or-later (voir `LICENSE`).

# QS Collecte : serveur durci sous Debian 13

Ce dépôt permet de reconstruire, vérifier et restaurer le serveur QS Collecte dans son état durci. Il contient le code applicatif corrigé, les configurations et les scripts. Aucun secret n'y figure : la phrase de secours LUKS, le fichier clé, la copie de l'en-tête LUKS et les sauvegardes restent hors du dépôt (voir `.gitignore`).

Le rapport de passation explique les choix. Ce fichier donne les commandes.

## Contenu

| Chemin | Rôle |
|---|---|
| `app/` | Code fourni avec trois correctifs (voir « Écarts avec le code fourni ») et ses tests unitaires |
| `config/systemd/` | Unités durcies `qs-depot` et `qs-archive`, chargement des règles Audit après le montage du volume, minuteries de vérification (empreintes SHA-256 et AIDE) |
| `config/apparmor/` | Profils AppArmor `qs-depot`, `qs-archive` et `qs-analyst`, en mode bloquant (enforce) |
| `config/sudoers/qs-collecte` | Règles sudo des trois groupes d'administration : `qs-exploitation`, `qs-securite`, `qs-sysadmins` |
| `config/sysctl/`, `config/audit/`, `config/aide/`, `config/journald/` | Réglages du noyau, traçabilité, contrôle d'intégrité, conservation des journaux |
| `config/bin/` | `qs-analyst` (outil des analystes, racine d'archive imposée) et `qs-verif-archives` (vérification quotidienne) |
| `config/default/qs-collecte` | Variables d'environnement communes aux services |
| `scripts/volume.sh` | Second disque : partition GPT, chiffrement LUKS2, système ext4, montage sur `/srv/qs-archives`. **Efface le disque.** |
| `scripts/deploy.sh` | Déploiement complet et rejouable. S'arrête si AIDE détecte une modification faite hors procédure. |
| `scripts/check.sh` | Recette : 60 contrôles positifs et négatifs |
| `scripts/sauvegarde.sh`, `scripts/restauration.sh` | Sauvegarde cohérente avec inventaire contrôlé (installée en `/usr/local/sbin/qs-sauvegarde`), restauration sans écrasement avec vérification pièce par pièce |
| `scripts/preuves.sh` | Collecte des preuves texte de l'état livré (`avant`) ou de l'état durci (`apres`) |
| `preuves/` | Sorties des scripts et des tests, captures d'écran citées par le rapport (voir `preuves/LISEZMOI.md`) |

## Modèle de droits

| Compte ou groupe | Rôle | Accès |
|---|---|---|
| technicien | collecte et dépose les pièces | **aucun compte sur le serveur** : dépose par le site web (`POST /pieces`), reçoit le numéro et l'empreinte, ne lit rien |
| `qs-depot` (compte système sans shell) | reçoit les pièces sur `127.0.0.1:8080` | écrit dans `spool/temporaire` et `spool/attente`, aucun accès aux archives |
| `qs-archive` (compte système sans shell) | range les pièces dans les archives | consomme le spool, seul compte qui écrit les archives |
| `qs-spool` | échange entre dépôt et archivage | `qs-depot`, `qs-archive` |
| `qs-analystes` | analystes | lecture seule des objets et des manifestes avec `qs-analyst`, aucune commande sudo |
| `qs-exploitation` | exploitation courante | sudo à arguments figés : redémarrage, état et journaux des deux services, sauvegarde (`qs-sauvegarde`) |
| `qs-securite` | contrôle et enquête | sudo à arguments figés, en lecture seule : contrôle AIDE, recherches Audit (`qs_*`), refus AppArmor, journaux des vérifications, relecture des sessions des administrateurs |
| `qs-sysadmins` | administration système | sudo complet avec mot de passe, chaque session enregistrée (`sudoreplay`) : déploiement, restauration, LUKS, comptes |

Les groupes d'administration vont du moins au plus privilégié. `qs-exploitation` et `qs-securite` n'ont accès au contenu d'aucune pièce. `qs-sysadmins` est root, mais chaque session est enregistrée et relisible par `qs-securite`. Chaque lecture d'un original est aussi tracée par Audit (`qs_lecture`). Le groupe Debian `sudo` reste vide : tout accès root complet passe par `qs-sysadmins`.

```
/srv/qs-archives                    root:root               0755   volume LUKS2 monté nodev,nosuid,noexec
├── spool/                          root:qs-spool           0750
│   ├── temporaire/                 qs-depot:qs-spool       2710   contient .verrou-archive (qs-archive, 0600)
│   ├── attente/                    qs-depot:qs-spool       2770
│   ├── traitement/  rejets/        qs-archive:qs-archive   0700
├── sauvegardes/  quarantaine/      root:root               0700   invisibles pour les services
└── qs-collecte/archive/            qs-archive:qs-analystes 2750
    ├── objets/<2 caractères>/<sha256>                      0640
    └── dossiers/P-<numéro>.json                            0640
```

Le chiffre `2` devant un mode est le bit setgid : un fichier créé dans le répertoire prend le groupe du répertoire. C'est lui qui donne le groupe `qs-analystes` aux pièces archivées sans que `qs-archive` soit membre de ce groupe.

## Prérequis

Debian 13 avec systemd et AppArmor actifs, un second disque vierge d'au moins 1 Gio, un compte qui a sudo.

```sh
sudo apt update
sudo apt install -y acl apparmor-utils auditd aide cryptsetup systemd-cryptsetup curl git python3 sudo
git clone https://github.com/gattaba8/qs-collecte2.git && cd qs-collecte2
```

`systemd-cryptsetup` est indispensable : sans lui, Debian 13 ignore `/etc/crypttab` au démarrage.

## Cas 1 : installer sur un serveur neuf

```sh
lsblk -o NAME,SIZE,TYPE,MOUNTPOINTS                      # repérer le disque vierge, par exemple /dev/vdb
sudo scripts/volume.sh /dev/vdb --je-confirme-effacer    # la phrase de secours est demandée trois fois
sudo reboot                                              # le volume doit se rouvrir seul
findmnt /srv/qs-archives                                 # SOURCE : /dev/mapper/qs_archives
```

Sur une image cloud-init, retirer le sudo sans mot de passe **avant** le premier déploiement. Sinon la base AIDE enregistre ce fichier et son retrait bloquera le déploiement suivant.

```sh
sudo passwd "$USER"                                      # d'abord un mot de passe, sinon plus aucun sudo
sudo rm -f /etc/sudoers.d/90-cloud-init-users
sudo -k; sudo true                                       # dans un second terminal : le mot de passe est demandé
```

Puis :

```sh
sudo scripts/deploy.sh
sudo adduser analyste1 && sudo adduser analyste1 qs-analystes
sudo adduser exploit1  && sudo adduser exploit1 qs-exploitation
sudo adduser secu1     && sudo adduser secu1 qs-securite
sudo adduser "$USER" qs-sysadmins                        # le compte d'installation devient administrateur système
```

Ouvrir une nouvelle connexion SSH, en gardant l'ancienne ouverte par sécurité : les groupes sont lus à la connexion. Dans la nouvelle :

```sh
id -nG | grep -w qs-sysadmins                            # le groupe est bien là
sudo deluser "$USER" sudo                                # le root complet passe désormais par qs-sysadmins, enregistré
sudo scripts/check.sh analyste1 exploit1 secu1           # attendu : « Bilan : 60 OK, 0 KO »
sudo reboot
sudo scripts/check.sh analyste1 exploit1 secu1           # encore 60 OK après redémarrage
```

Cette procédure a été rejouée sur une Debian 13 neuve : `preuves/qs-collecte2/journal-cas1.txt`.

## Cas 2 : migrer le serveur livré

Le serveur livré a été installé par `install.sh` avec le compte unique `qs-collecte`, le spool dans `/var/spool/qs-collecte` et les archives en clair dans `/srv/qs-archives`.

```sh
sudo systemctl stop qs-depot                             # plus de nouveaux dépôts
sudo ls /var/spool/qs-collecte/attente /var/spool/qs-collecte/traitement   # attendre qu'ils soient vides
sudo systemctl stop qs-archive
sudo mv /srv/qs-archives /srv/qs-archives.avant-luks
sudo scripts/volume.sh /dev/vdb --je-confirme-effacer
findmnt /srv/qs-archives                                 # obligatoire : sinon la copie irait sur le disque système
sudo cp -a /srv/qs-archives.avant-luks/qs-collecte /srv/qs-archives/
sudo reboot
```

Retirer ensuite le sudo sans mot de passe, lancer `sudo scripts/deploy.sh`, créer les comptes humains et passer le compte d'installation dans `qs-sysadmins`, exactement comme au cas 1. Le premier passage de `deploy.sh` convertit les pièces migrées (`qs-collecte` en `0600` vers `qs-archive:qs-analystes` en `0640`) et signale que `qs-collecte` possède encore des fichiers. Après vérification des pièces :

```sh
sudo -iu analyste1 qs-analyst lister                     # les pièces migrées sont là
sudo find /var/spool/qs-collecte -type f -name 'P-*'     # doit être vide (sinon copier dans /srv/qs-archives/quarantaine)
sudo rm -rf /var/spool/qs-collecte /srv/qs-archives.avant-luks
sudo scripts/deploy.sh                                   # affiche « qs-collecte supprimé. »
sudo scripts/check.sh analyste1 exploit1 secu1           # attendu : « Bilan : 60 OK, 0 KO »
sudo reboot
sudo scripts/check.sh analyste1 exploit1 secu1           # encore 60 OK après redémarrage
```

Cette procédure a été rejouée sur une copie du serveur livré : `preuves/qs-collecte2/journal.txt`.

## Après le premier déploiement

- Copier `/root/qs_archives-header.img` hors du serveur puis l'effacer du serveur (`sudo shred -u /root/qs_archives-header.img`). Ranger la phrase de secours dans un coffre.
- Toute modification d'un fichier surveillé par AIDE (`/etc/sudoers.d`, unités, profils, `crypttab`) faite entre deux déploiements bloque le déploiement suivant. C'est voulu. Examiner l'écart avec `sudo aide --config=/etc/aide/qs-collecte.conf --check` puis relancer avec `sudo scripts/deploy.sh --accepter-ecarts-aide` s'il est légitime.

## Exploitation courante

```sh
# Déposer une pièce (technicien, par le site web : il n'a aucun compte sur le serveur)
curl --fail-with-body --data-binary @piece.bin -H 'Content-Type: application/octet-stream' http://127.0.0.1:8080/pieces
# Analyser : lire, vérifier, exporter (membre de qs-analystes, sans sudo)
qs-analyst lister
qs-analyst verifier NUMERO
qs-analyst exporter NUMERO ~/piece.bin
# Exploiter (membre de qs-exploitation)
sudo systemctl restart qs-depot.service
sudo journalctl --no-pager -u qs-depot.service -u qs-archive.service
sudo qs-sauvegarde
# Contrôler (membre de qs-securite)
sudo aide --config=/etc/aide/qs-collecte.conf --check
sudo ausearch -i -k qs_lecture                           # qui a lu quel original
sudo grep -F DENIED /var/log/audit/audit.log             # refus AppArmor
sudo sudoreplay -l                                       # sessions des administrateurs système
sudo sudoreplay IDENTIFIANT                              # rejouer l'une d'elles (6 caractères, colonne TSID)
```

Le site écoute sur `127.0.0.1` seulement, comme dans le serveur livré. L'ouvrir aux techniciens passera par un proxy HTTPS authentifié, avec des identifiants propres au site et non des comptes du serveur.

Un numéro reçu prouve la réception, pas l'archivage. Tant que le manifeste n'est pas écrit, `qs-analyst lire NUMERO` répond « Pièce introuvable ». Regarder alors `spool/attente` (en attente), `spool/rejets` (enveloppe invalide) et le journal de `qs-archive`.

## Diagnostic

Ces commandes demandent un membre de `qs-sysadmins`. Celles marquées « sécurité » sont aussi ouvertes à `qs-securite`, avec exactement ces arguments. Un membre de `qs-exploitation` redémarre et lit les journaux des services : au-delà, il signale le problème.

| Symptôme | Commandes |
|---|---|
| service arrêté | `systemctl status qs-depot qs-archive qs-archives-audit`, puis `sudo journalctl -u qs-archive -b`. `qs-archive` ne démarre pas sans les règles Audit des archives. |
| volume non monté | `systemctl status systemd-cryptsetup@qs_archives.service`, `findmnt /srv/qs-archives`. Le serveur démarre quand même (`nofail`) mais les services restent arrêtés, exprès. |
| « Contrôle de démarrage refusé » | droits modifiés sur le spool ou les archives : `sudo journalctl -u qs-depot -b`, puis `sudo scripts/deploy.sh` |
| refus AppArmor | `sudo grep -F DENIED /var/log/audit/audit.log \| tail` (sécurité). Avec auditd, ces refus ne sont pas dans `journalctl -k` et `ausearch -m AVC` (version 4.0.2) ne les trouve pas. |
| appel système refusé sans trace | le filtre seccomp renvoie `EPERM` sans journaliser. `sudo systemctl edit qs-archive`, ajouter `[Service]` puis `SystemCallErrorNumber=` (vide : le processus est tué et l'appel journalisé), reproduire, `sudo ausearch -m SECCOMP -i`, puis `sudo systemctl revert qs-archive`. |
| service tué | limite de ressources atteinte : `systemctl show qs-depot -p Result -p MemoryCurrent -p MemoryMax` |
| modification d'un composant | `sudo aide --config=/etc/aide/qs-collecte.conf --check`, puis `sudo ausearch -i -k qs_conf` (ou `qs_code`, `qs_mac`, `qs_sudo`, `qs_comptes`) (sécurité) |
| pièce altérée | `sudo journalctl --no-pager -u qs-verif-archives.service -u qs-aide.service` (lignes `ALERTE`), `sudo ausearch -i -k qs_archive` (sécurité) |

## Sauvegarde et restauration

**Sauvegarder.** `sudo qs-sauvegarde` (membre de `qs-exploitation` ou de `qs-sysadmins`) suspend le service d'archivage le temps de la copie (les dépôts continuent et attendent dans le spool). Il écrit trois fichiers dans `/srv/qs-archives/sauvegardes` : l'archive `.tar.gz`, l'inventaire `.inventaire.txt` (numéro et empreinte de chaque pièce) et le fichier de contrôle `.sha256`. Ce répertoire est sur le volume chiffré et réservé à root : il ne protège pas de la perte du disque. Un administrateur système copie les trois fichiers hors du serveur, de préférence chiffrés pour une clé publique dont la clé privée n'est pas sur le serveur (`age -r` ou `gpg -e`).

**Pièce perdue ou altérée.** Déplacer l'objet altéré dans `/srv/qs-archives/quarantaine/` pour garder la trace, puis :

```sh
F=$(sudo sh -c 'ls -1 /srv/qs-archives/sauvegardes/qs-archives-*.tar.gz' | tail -1)
sudo scripts/restauration.sh "$F"
```

L'extraction n'écrase jamais un fichier présent. Chaque pièce de l'inventaire est revérifiée. Les trois fichiers doivent être côte à côte et déchiffrés.

**En-tête LUKS abîmé.** `sudo cryptsetup luksHeaderRestore /dev/vdb1 --header-backup-file qs_archives-header.img`

**Fichier clé perdu.** Ouvrir avec la phrase de secours (`sudo cryptsetup open /dev/vdb1 qs_archives`), recréer un fichier clé (étape 3 ci-dessous), puis retirer l'ancien emplacement de clé avec `sudo cryptsetup luksKillSlot /dev/vdb1 <numéro>` (`luksDump` affiche les emplacements).

**Disque système perdu, disque des archives intact.** Ne pas relancer `volume.sh`, il efface le disque.

1. Installer Debian 13, les paquets des prérequis, cloner ce dépôt.
2. Ouvrir le volume avec la phrase de secours : `sudo cryptsetup open /dev/vdb1 qs_archives`.
3. Recréer un fichier clé :
   ```sh
   sudo install -d -m 0700 /etc/cryptsetup-keys.d
   sudo sh -c 'umask 077; dd if=/dev/urandom of=/etc/cryptsetup-keys.d/qs_archives.key bs=64 count=1'
   sudo chmod 0400 /etc/cryptsetup-keys.d/qs_archives.key
   sudo cryptsetup luksAddKey /dev/vdb1 /etc/cryptsetup-keys.d/qs_archives.key
   ```
   Retirer ensuite l'emplacement de l'ancien fichier clé avec `luksKillSlot`.
4. Recréer les deux lignes de démarrage :
   - `/etc/crypttab` : `qs_archives UUID=<résultat de cryptsetup luksUUID /dev/vdb1> /etc/cryptsetup-keys.d/qs_archives.key luks,nofail`
   - `/etc/fstab` : `/dev/mapper/qs_archives /srv/qs-archives ext4 defaults,nodev,nosuid,noexec,nofail 0 2`
5. `sudo mkdir -p /srv/qs-archives && sudo systemctl daemon-reload && sudo mount /srv/qs-archives`
6. `sudo scripts/deploy.sh`. Il recrée les comptes de service et les groupes, puis réapplique les droits par nom (les identifiants numériques peuvent changer).
7. Recréer les comptes humains et leurs groupes comme au cas 1, redémarrer, puis `sudo scripts/check.sh analyste1 exploit1 secu1`.

**Disque des archives perdu, système intact.** Retirer les lignes `qs_archives` de `/etc/crypttab` et `/etc/fstab` (sinon `volume.sh` refuse), lancer `sudo scripts/volume.sh /dev/vdX --je-confirme-effacer`, redémarrer, copier les trois fichiers de sauvegarde sur le serveur, puis `sudo scripts/restauration.sh <fichier>.tar.gz --accepter-ecarts-aide`. L'option est transmise à `deploy.sh` : AIDE voit légitimement les nouvelles lignes de `crypttab` et `fstab`.

**Les deux disques perdus.** Reconstruire le serveur comme au cas 1 (Debian 13, prérequis, `volume.sh` sur le disque neuf, `deploy.sh`, comptes humains), copier les trois fichiers de la sauvegarde externe sur le serveur, puis lancer `sudo scripts/restauration.sh <fichier>.tar.gz` et `sudo scripts/check.sh analyste1 exploit1 secu1`.

**Limite du chiffrement.** Le fichier clé est sur le disque système pour que le serveur redémarre seul. LUKS protège donc contre la perte ou le vol du seul disque des archives. Quelqu'un qui obtient les deux disques, ou l'image complète de la machine virtuelle, peut l'ouvrir. L'évolution prévue est un déverrouillage par le réseau avec Clevis et Tang.

## Écarts avec le code fourni

1. Modes de création : `collecte.py` crée ses fichiers en `0640` au lieu de `0600`. `archivage.py` crée ses fichiers en `0640` et ses répertoires en `0750` au lieu de `0600` et `0700`. Sans cela, le compte d'archivage ne peut pas lire les enveloppes du compte de dépôt ni les analystes lire les archives : c'est ce qui imposait le compte unique.
2. `controle_demarrage.py` vérifie la nouvelle politique de droits selon un rôle (`depot` ou `archive`) : le dépôt ne contrôle plus les archives, auxquelles il n'a plus accès. Les archives appartiennent au groupe `qs-analystes`. Tests adaptés, un test ajouté.
3. `depot.py` et `archivage.py` écrivent une ligne de journal par pièce (`depot: recu` avec le numéro et l'empreinte, `archive: … archivee`, `rejetee` ou `echec temporaire`).

Tests unitaires, à lancer sur le serveur Debian : `PYTHONDONTWRITEBYTECODE=1 python3 -m unittest discover -s app/tests` (26 tests). Sur macOS, cinq tests du contrôle de démarrage échouent : le dossier temporaire y passe par le lien symbolique `/var`, que ce contrôle refuse par conception.

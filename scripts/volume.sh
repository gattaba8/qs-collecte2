#!/bin/sh
# Prépare le disque des archives : GPT, LUKS2, ext4, montage sur /srv/qs-archives, ouverture au démarrage par fichier clé.
# DESTRUCTIF : efface le disque donné. Usage : sudo scripts/volume.sh /dev/vdX --je-confirme-effacer
set -eu

NOM=qs_archives
POINT=/srv/qs-archives
CLE=/etc/cryptsetup-keys.d/$NOM.key

fail() { printf 'Erreur: %s\n' "$*" >&2; exit 1; }

[ "$(id -u)" -eq 0 ] || fail "à lancer avec sudo."
[ "$#" -eq 2 ] && [ "$2" = "--je-confirme-effacer" ] || fail "usage: $0 /dev/vdX --je-confirme-effacer"
DISQUE=$1
[ -b "$DISQUE" ] || fail "$DISQUE n'est pas un disque."
[ "$(lsblk -dno TYPE "$DISQUE")" = disk ] || fail "$DISQUE n'est pas un disque entier."
# Refus si une partition du disque est montée : protège le disque système.
if lsblk -nro MOUNTPOINTS "$DISQUE" | grep -q .; then fail "$DISQUE porte un système monté : refus."; fi
grep -q "^$NOM " /etc/crypttab 2>/dev/null && fail "$NOM existe déjà dans /etc/crypttab."
[ -e "/dev/mapper/$NOM" ] && fail "$NOM est déjà ouvert : sudo cryptsetup close $NOM avant de relancer."

case "$DISQUE" in *[0-9]) PART=${DISQUE}p1 ;; *) PART=${DISQUE}1 ;; esac

echo "== Partition GPT unique sur $DISQUE"
printf 'label: gpt\n,,L\n' | sfdisk --wipe always --quiet "$DISQUE"
udevadm settle

echo "== LUKS2 : saisis la PHRASE DE SECOURS (à conserver hors du serveur)"
cryptsetup luksFormat --type luks2 --batch-mode --verify-passphrase "$PART"

echo "== Fichier clé pour l'ouverture automatique au démarrage"
install -d -o root -g root -m 0700 /etc/cryptsetup-keys.d
( umask 077; dd if=/dev/urandom of="$CLE" bs=64 count=1 status=none )
chmod 0400 "$CLE"
echo "   Saisis encore la phrase de secours pour autoriser ce nouveau keyslot :"
cryptsetup luksAddKey "$PART" "$CLE"

UUID=$(cryptsetup luksUUID "$PART")
cryptsetup open --key-file "$CLE" "$PART" "$NOM"

echo "== Système de fichiers et montage"
mkfs.ext4 -q -L "$NOM" "/dev/mapper/$NOM"
install -d -o root -g root -m 0755 "$POINT"
# crypttab et fstab sont écrits en dernier : après un échec, le script reste rejouable.
# nofail : sans le volume, la machine démarre quand même et SSH répond.
printf '%s UUID=%s %s luks,nofail\n' "$NOM" "$UUID" "$CLE" >> /etc/crypttab
grep -q "^/dev/mapper/$NOM " /etc/fstab ||
    printf '/dev/mapper/%s %s ext4 defaults,nodev,nosuid,noexec,nofail 0 2\n' "$NOM" "$POINT" >> /etc/fstab
systemctl daemon-reload
mount "$POINT"
chown root:root "$POINT"; chmod 0755 "$POINT"
findmnt --verify --tab-file /etc/fstab >/dev/null || fail "findmnt --verify signale une erreur dans /etc/fstab."

echo "== Sauvegarde de l'en-tête LUKS (secret : à copier hors du serveur)"
cryptsetup luksHeaderBackup "$PART" --header-backup-file "/root/$NOM-header.img"
chmod 0600 "/root/$NOM-header.img"

cryptsetup status "$NOM"
findmnt "$POINT"
echo "Volume prêt. Teste un redémarrage avant d'aller plus loin."

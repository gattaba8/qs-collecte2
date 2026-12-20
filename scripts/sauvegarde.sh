#!/bin/sh
# Sauvegarde cohérente des pièces archivées (objets et manifestes).
# Usage : sudo scripts/sauvegarde.sh [destination]   (défaut : /srv/qs-archives/sauvegardes, sur le volume chiffré)
# Ne protège pas de la perte du volume : copier ensuite la sauvegarde hors du serveur (README).
set -eu
umask 077
DEST=${1:-/srv/qs-archives/sauvegardes}
[ "$(id -u)" -eq 0 ] || { echo "à lancer avec sudo" >&2; exit 2; }
install -d -o root -g root -m 0700 "$DEST"
NOM=qs-archives-$(date -u +%Y%m%dT%H%M%SZ)
# Archivage suspendu pendant la copie : aucune pièce à moitié publiée. Le dépôt continue.
systemctl stop qs-archive.service
trap 'rm -f "$DEST/$NOM.tar.gz.part"; systemctl start qs-archive.service' EXIT
# dash n'exécute le piège EXIT sur un signal que si ce signal est lui-même piégé :
# l'archivage est ainsi relancé même après un Ctrl-C ou une coupure SSH.
trap 'exit 130' INT TERM HUP
# Nom provisoire : une copie interrompue ne ressemble jamais à une sauvegarde.
tar --acls --xattrs --numeric-owner -C /srv/qs-archives -czf "$DEST/$NOM.tar.gz.part" qs-collecte
mv "$DEST/$NOM.tar.gz.part" "$DEST/$NOM.tar.gz"
# root est confiné par le profil qs-analyst : on liste avec l'identité minimale d'un analyste.
setpriv --reuid=nobody --regid=qs-analystes --clear-groups -- \
    /usr/local/bin/qs-analyst lister > "$DEST/$NOM.inventaire.txt"
# Empreintes, pas signature : elles détectent une corruption accidentelle, pas une falsification.
( cd "$DEST" && sha256sum "$NOM.tar.gz" "$NOM.inventaire.txt" > "$NOM.sha256" )
# qs-analyst lister ignore un manifeste illisible : l'inventaire doit compter autant de pièces que l'archive.
N_INV=$(wc -l < "$DEST/$NOM.inventaire.txt")
N_TAR=$(tar -tzf "$DEST/$NOM.tar.gz" | grep -c '/dossiers/P-[^/]*\.json$' || true)
echo "Sauvegarde : $DEST/$NOM.tar.gz ($N_INV pièce(s) inventoriée(s), $N_TAR manifeste(s) dans l'archive)"
[ "$N_INV" -eq "$N_TAR" ] || { echo "ALERTE : inventaire incomplet, examiner les manifestes avant de s'y fier." >&2; exit 1; }

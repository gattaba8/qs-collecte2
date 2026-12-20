#!/bin/sh
# Restaure les pièces sans jamais écraser un original présent, réapplique les droits puis vérifie chaque pièce.
# Usage : sudo scripts/restauration.sh <sauvegarde.tar.gz> [--accepter-ecarts-aide]
# Les fichiers .sha256 et .inventaire.txt doivent être à côté, en clair : déchiffrer d'abord la copie externe.
set -eu
umask 077
REPO=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd -P)
SAUV=${1:?usage: $0 fichier.tar.gz [--accepter-ecarts-aide]}
OPTION=${2:-}
case "$OPTION" in ""|--accepter-ecarts-aide) ;; *) echo "option inconnue : $OPTION" >&2; exit 2 ;; esac
BASE=${SAUV%.tar.gz}
[ "$(id -u)" -eq 0 ] || { echo "à lancer avec sudo" >&2; exit 2; }
[ -f "$SAUV" ] || { echo "sauvegarde introuvable : $SAUV" >&2; exit 2; }
# Un inventaire vide afficherait « Restauration vérifiée » sans rien avoir vérifié.
[ -s "$BASE.inventaire.txt" ] || { echo "inventaire absent ou vide : $BASE.inventaire.txt" >&2; exit 2; }
echo "== Intégrité de la sauvegarde"
( cd "$(dirname "$SAUV")" && sha256sum -c "$(basename "$BASE").sha256" )
echo "== Extraction (fichiers existants conservés : --skip-old-files)"
systemctl stop qs-depot.service qs-archive.service
tar --acls --xattrs --numeric-owner --skip-old-files -C /srv/qs-archives -xzf "$SAUV"
echo "== Remise en conformité des droits et redémarrage"
# Sur un écart AIDE, deploy.sh s'arrête services arrêtés : examiner, puis relancer ce script avec
# --accepter-ecarts-aide. L'extraction déjà faite n'écrase rien (--skip-old-files).
sh "$REPO/scripts/deploy.sh" ${OPTION:+"$OPTION"}
echo "== Vérification de chaque pièce de l'inventaire"
ERR=0
LECTEUR="setpriv --reuid=nobody --regid=qs-analystes --clear-groups --"
while read -r numero sha _; do
    if $LECTEUR /usr/local/bin/qs-analyst verifier "$numero" >/dev/null 2>&1 \
       && $LECTEUR /usr/local/bin/qs-analyst lire "$numero" | grep -q "\"sha256\": \"$sha\""; then
        echo "  OK  $numero"
    else
        echo "  KO  $numero"; ERR=$((ERR + 1))
    fi
done < "$BASE.inventaire.txt"
N=$(wc -l < "$BASE.inventaire.txt")
[ "$ERR" -eq 0 ] && echo "Restauration vérifiée : $N pièce(s)." || { echo "$ERR pièce(s) en échec."; exit 1; }

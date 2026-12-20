#!/bin/sh
# Déploie ou redéploie QS Collecte durci. Rejouable sans effet de bord.
# Usage : sudo scripts/deploy.sh [--accepter-ecarts-aide]
# S'arrête si AIDE voit un composant modifié hors procédure : examiner l'écart, puis relancer avec l'option.
set -eu

REPO=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd -P)
C=$REPO/config
APP_SRC=$REPO/app
# controle_demarrage.py exige ce marqueur exact dans chaque répertoire géré.
MARQUEUR='# Managed by qs-collecte/install.sh'
VOLUME=/srv/qs-archives
S=$VOLUME/spool
A=$VOLUME/qs-collecte
SOURCES="collecte.py depot.py frontend.py archivage.py archive.py analyst.py controle_demarrage.py"

ACCEPTER_AIDE=no
[ "${1:-}" = "--accepter-ecarts-aide" ] && ACCEPTER_AIDE=yes
AIDE_CONF=/etc/aide/qs-collecte.conf
AIDE_DB=/var/lib/aide/qs-collecte.db

fail() { printf 'Erreur: %s\n' "$*" >&2; exit 1; }
etape() { printf '\n== %s\n' "$*"; }
marqueur() { printf '%s\n' "$MARQUEUR" > "$1/.qs-collecte-managed"; chown root:root "$1/.qs-collecte-managed"; chmod 0644 "$1/.qs-collecte-managed"; }

etape "Pré-requis"
[ "$(id -u)" -eq 0 ] || fail "à lancer avec sudo."
for c in python3 apparmor_parser aa-enabled auditctl augenrules aide visudo sysctl findmnt; do
    command -v "$c" >/dev/null 2>&1 || fail "commande absente: $c (voir README : apt install)"
done
aa-enabled -q || fail "AppArmor n'est pas actif."
findmnt -no SOURCE "$VOLUME" | grep -qx "/dev/mapper/qs_archives" || fail "$VOLUME n'est pas le volume chiffré qs_archives (scripts/volume.sh)."

etape "AIDE : le serveur est-il encore dans l'état du dernier déploiement ?"
if [ -f "$AIDE_DB" ] && [ -f "$AIDE_CONF" ]; then
    if aide --config="$AIDE_CONF" --check >/dev/null 2>&1; then
        echo "aucun écart."
    elif [ "$ACCEPTER_AIDE" = yes ]; then
        echo "écart(s) constaté(s) et accepté(s) (--accepter-ecarts-aide) : base précédente copiée en $AIDE_DB.prev (jusqu'au prochain déploiement)"
    else
        aide --config="$AIDE_CONF" --check | sed -n '1,40p'
        fail "AIDE signale une modification hors procédure. Examiner, puis relancer avec --accepter-ecarts-aide."
    fi
else
    echo "premier déploiement : pas encore de base AIDE."
fi

etape "Comptes et groupes (moindre privilège : un compte par rôle)"
for g in qs-spool qs-analystes; do getent group "$g" >/dev/null || addgroup --system --quiet "$g"; done
# Groupes humains d'administration, du moins au plus privilégié (règles : config/sudoers/qs-collecte).
for g in qs-exploitation qs-securite qs-sysadmins; do getent group "$g" >/dev/null || addgroup --quiet "$g"; done
for u in qs-depot qs-archive; do
    getent passwd "$u" >/dev/null || adduser --system --group --home /nonexistent --no-create-home \
        --shell /usr/sbin/nologin --quiet "$u"
done
usermod -aG qs-spool qs-depot
usermod -aG qs-spool qs-archive
# Grâce au setgid des répertoires, qs-archive crée ses fichiers avec le groupe qs-analystes sans en être membre.
id -nG qs-archive | tr ' ' '\n' | grep -qx qs-analystes && gpasswd -d qs-archive qs-analystes >/dev/null

etape "Arrêt des services pendant la mise à jour"
systemctl stop qs-depot.service qs-archive.service 2>/dev/null || true

etape "Code applicatif (root:root, lecture seule pour les services)"
install -d -o root -g root -m 0755 /opt/qs-collecte /opt/qs-collecte/app
marqueur /opt/qs-collecte
for f in $SOURCES; do install -o root -g root -m 0644 "$APP_SRC/$f" "/opt/qs-collecte/app/$f"; done
rm -rf /opt/qs-collecte/app/__pycache__

etape "Arborescence des données sur le volume chiffré"
install -d -o root -g qs-spool -m 0750 "$S"
marqueur "$S"
install -d -o qs-depot -g qs-spool -m 2710 "$S/temporaire"
install -d -o qs-depot -g qs-spool -m 2770 "$S/attente"
install -d -o qs-archive -g qs-archive -m 0700 "$S/traitement" "$S/rejets"
[ -e "$S/temporaire/.verrou-archive" ] || : > "$S/temporaire/.verrou-archive"
chown qs-archive:qs-archive "$S/temporaire/.verrou-archive"; chmod 0600 "$S/temporaire/.verrou-archive"
install -d -o root -g root -m 0755 "$A"
marqueur "$A"
# Sauvegardes et quarantaine : sur le volume chiffré, jamais en clair sur le disque système.
install -d -o root -g root -m 0700 "$VOLUME/sauvegardes" "$VOLUME/quarantaine"
install -d -o qs-archive -g qs-analystes -m 2750 "$A/archive" "$A/archive/objets" "$A/archive/dossiers"
find "$A/archive" -mindepth 1 -type d -exec chown qs-archive:qs-analystes {} + -exec chmod 2750 {} +
find "$A/archive" -type f -exec chown qs-archive:qs-analystes {} + -exec chmod 0640 {} +
find "$S/attente" "$S/traitement" "$S/rejets" -type f -name 'P-*.json' \
    -exec chown qs-depot:qs-spool {} + -exec chmod 0640 {} +

etape "Configuration, outils et unités"
install -o root -g root -m 0644 "$C/default/qs-collecte" /etc/default/qs-collecte
install -o root -g root -m 0755 "$C/bin/qs-analyst" /usr/local/bin/qs-analyst
install -o root -g root -m 0755 "$C/bin/qs-verif-archives" /usr/local/sbin/qs-verif-archives
# Copie root:root de la sauvegarde : la règle sudo de qs-exploitation ne peut pas viser un fichier du dépôt Git.
install -o root -g root -m 0755 "$REPO/scripts/sauvegarde.sh" /usr/local/sbin/qs-sauvegarde
for u in "$C"/systemd/*; do install -o root -g root -m 0644 "$u" "/etc/systemd/system/$(basename "$u")"; done

etape "AppArmor : chargement des profils en mode enforce"
for p in qs-depot qs-archive qs-analyst; do
    install -o root -g root -m 0644 "$C/apparmor/$p" "/etc/apparmor.d/$p"
    apparmor_parser -r -W "/etc/apparmor.d/$p"
done

etape "sudo : règles des trois groupes d'administration, validées par visudo avant installation"
visudo -cqf "$C/sudoers/qs-collecte" || fail "règle sudo invalide."
install -o root -g root -m 0440 "$C/sudoers/qs-collecte" /etc/sudoers.d/qs-collecte

etape "Noyau : sysctl"
install -o root -g root -m 0644 "$C/sysctl/90-qs-durcissement.conf" /etc/sysctl.d/90-qs-durcissement.conf
sysctl -q -p /etc/sysctl.d/90-qs-durcissement.conf

etape "Journaux : journald persistant et règles Audit"
install -d -o root -g root -m 0755 /etc/systemd/journald.conf.d
install -o root -g root -m 0644 "$C/journald/90-qs.conf" /etc/systemd/journald.conf.d/90-qs.conf
systemctl restart systemd-journald
install -o root -g root -m 0640 "$C/audit/qs-collecte.rules" /etc/audit/rules.d/qs-collecte.rules
install -o root -g root -m 0600 "$C/audit/qs-archives.rules" /etc/audit/qs-archives.rules
augenrules --load >/dev/null

etape "Retrait de l'ancien compte partagé qs-collecte (s'il ne possède plus rien)"
if getent passwd qs-collecte >/dev/null; then
    if [ -z "$(find / "$VOLUME" -xdev \( -user qs-collecte -o -group qs-collecte \) -print -quit 2>/dev/null)" ]; then
        deluser --system --quiet qs-collecte
        getent group qs-collecte >/dev/null && delgroup --system --quiet qs-collecte
        echo "qs-collecte supprimé."
    else
        echo "ATTENTION : des fichiers appartiennent encore à qs-collecte (voir README, migration)."
    fi
fi

etape "Démarrage"
systemctl daemon-reload
systemctl enable --quiet qs-archives-audit.service qs-archive.service qs-depot.service \
    qs-verif-archives.timer qs-aide.timer
systemctl restart qs-archives-audit.service
systemctl restart qs-archive.service qs-depot.service
systemctl start qs-verif-archives.timer qs-aide.timer
sleep 2
for s in qs-archive qs-depot; do
    systemctl is-active --quiet "$s.service" || fail "$s n'est pas actif : journalctl -u $s -b"
done

etape "AIDE : nouvelle référence (le déploiement est un changement autorisé)"
install -d -o root -g root -m 0700 /var/lib/aide
install -o root -g root -m 0600 "$C/aide/qs-collecte.conf" "$AIDE_CONF"
[ -f "$AIDE_DB" ] && install -o root -g root -m 0600 "$AIDE_DB" "$AIDE_DB.prev"
# Repartir d'un fichier vide : un échec de --init ne doit jamais réinstaller une ancienne base.
rm -f "$AIDE_DB.new"
aide --config="$AIDE_CONF" --init >/dev/null 2>&1 || [ -s "$AIDE_DB.new" ] || fail "aide --init a échoué (configuration ?)."
install -o root -g root -m 0600 "$AIDE_DB.new" "$AIDE_DB"
aide --config="$AIDE_CONF" --check >/dev/null || fail "AIDE signale un écart juste après l'init."

echo
echo "Déploiement terminé. Lance maintenant : sudo scripts/check.sh"

#!/bin/sh
# Recette : tests positifs (le service marche) et négatifs (les refus attendus).
# Usage : sudo scripts/check.sh [analyste] [exploitant] [controleur] [sysadmin]
#   défauts : analyste1, exploit1, secu1 et le compte qui lance sudo (membre de qs-sysadmins).
set -u

ANALYSTE=${1:-analyste1}
EXPLOIT=${2:-exploit1}
CONTROLE=${3:-secu1}
SYSADMIN=${4:-${SUDO_USER:-}}
A=/srv/qs-archives/qs-collecte/archive
PORT=8080
OK=0; KO=0
TMP=$(mktemp -d); trap 'rm -rf "$TMP"' EXIT

ok() { OK=$((OK + 1)); printf '  [OK] %s\n' "$*"; }
ko() { KO=$((KO + 1)); printf '  [KO] %s\n' "$*"; }
attendu_ok() { d=$1; shift; if "$@" >/dev/null 2>&1; then ok "$d"; else ko "$d"; fi; }
attendu_refus() { d=$1; shift; if "$@" >/dev/null 2>&1; then ko "$d (n'a PAS été refusé)"; else ok "$d"; fi; }

[ "$(id -u)" -eq 0 ] || { echo "à lancer avec sudo"; exit 2; }
id "$ANALYSTE" >/dev/null 2>&1 || { echo "compte analyste $ANALYSTE absent (voir README)"; exit 2; }

echo "== 1. Socle : volume chiffré, services, profils"
attendu_ok "volume /srv/qs-archives = mapping LUKS qs_archives" sh -c 'findmnt -no SOURCE /srv/qs-archives | grep -qx /dev/mapper/qs_archives'
attendu_ok "qs-depot actif" systemctl is-active --quiet qs-depot.service
attendu_ok "qs-archive actif" systemctl is-active --quiet qs-archive.service
attendu_ok "qs-depot activé au démarrage" systemctl is-enabled --quiet qs-depot.service
attendu_ok "qs-archive activé au démarrage" systemctl is-enabled --quiet qs-archive.service
PID_D=$(systemctl show -p MainPID --value qs-depot.service)
PID_A=$(systemctl show -p MainPID --value qs-archive.service)
attendu_ok "qs-depot tourne sous qs-depot" sh -c "ps -o user= -p $PID_D | grep -qx qs-depot"
attendu_ok "qs-archive tourne sous qs-archive" sh -c "ps -o user= -p $PID_A | grep -qx qs-archive"
attendu_ok "profil AppArmor qs-depot appliqué (enforce)" grep -qx 'qs-depot (enforce)' "/proc/$PID_D/attr/apparmor/current"
attendu_ok "profil AppArmor qs-archive appliqué (enforce)" grep -qx 'qs-archive (enforce)' "/proc/$PID_A/attr/apparmor/current"
attendu_ok "aucune capability effective (dépôt)" grep -qE '^CapEff:\s+0+$' "/proc/$PID_D/status"
attendu_ok "NoNewPrivs actif (dépôt)" grep -qE '^NoNewPrivs:\s+1$' "/proc/$PID_D/status"
attendu_ok "ancien compte partagé qs-collecte supprimé" sh -c '! getent passwd qs-collecte'
attendu_refus "qs-archive n'est pas membre de qs-analystes (inutile grâce au setgid)" sh -c 'id -nG qs-archive | tr " " "\n" | grep -qx qs-analystes'

echo "== 2. Parcours nominal : dépôt -> archivage -> vérification -> export"
attendu_ok "GET /health" curl -sf "http://127.0.0.1:$PORT/health"
head -c 4096 /dev/urandom > "$TMP/piece.bin"
ATTENDU=$(sha256sum "$TMP/piece.bin" | cut -d' ' -f1)
REPONSE=$(curl -s --fail-with-body --data-binary @"$TMP/piece.bin" \
    -H 'Content-Type: application/octet-stream' "http://127.0.0.1:$PORT/pieces")
NUMERO=$(printf '%s' "$REPONSE" | python3 -c 'import json,sys; print(json.load(sys.stdin)["numero"])' 2>/dev/null)
RECU=$(printf '%s' "$REPONSE" | python3 -c 'import json,sys; print(json.load(sys.stdin)["sha256"])' 2>/dev/null)
if [ -n "$NUMERO" ] && [ "$RECU" = "$ATTENDU" ]; then ok "dépôt 201, numéro $NUMERO, SHA-256 identique"; else ko "dépôt : réponse $REPONSE"; fi
i=0; until [ -f "$A/dossiers/$NUMERO.json" ] || [ $i -ge 20 ]; do sleep 1; i=$((i + 1)); done
attendu_ok "manifeste archivé en moins de 20 s" test -f "$A/dossiers/$NUMERO.json"
attendu_ok "analyste : verifier" sudo -iu "$ANALYSTE" qs-analyst verifier "$NUMERO"
EXPORT=$(getent passwd "$ANALYSTE" | cut -d: -f6)/export-check-$NUMERO.bin
attendu_ok "analyste : exporter dans son répertoire personnel" sudo -iu "$ANALYSTE" qs-analyst exporter "$NUMERO" "$EXPORT"
attendu_ok "export identique à l'original (SHA-256)" sh -c "sha256sum '$EXPORT' | grep -q '^$ATTENDU '"
rm -f "$EXPORT"
attendu_ok "journal du dépôt contient le numéro" sh -c "journalctl -u qs-depot.service --no-pager | grep -q 'recu $NUMERO'"
attendu_ok "journal de l'archivage contient le numéro" sh -c "journalctl -u qs-archive.service --no-pager | grep -q '$NUMERO archivee'"
attendu_ok "événement Audit de création dans les archives (clé qs_archive)" sh -c "ausearch --input-logs -k qs_archive -ts today 2>/dev/null | grep -q '$NUMERO'"

# Garde-fou : sans objet, les tests de refus de la partie 3 réussiraient « pour rien ».
OBJET=$(find "$A/objets" -type f -name "$ATTENDU" 2>/dev/null | head -1)
if [ -n "$OBJET" ]; then ok "objet archivé présent : objets/…/$ATTENDU"; else ko "objet archivé introuvable : les refus de la partie 3 ne prouvent rien"; OBJET=/objet-introuvable; fi
echo "== 3. Le dépôt ne peut ni modifier ni supprimer un original archivé"
attendu_refus "DAC : qs-depot ne peut pas lire l'objet" sudo -u qs-depot cat "$OBJET"
attendu_refus "DAC : qs-depot ne peut pas supprimer l'objet" sudo -u qs-depot rm -f "$OBJET"
attendu_refus "DAC : qs-depot ne peut pas créer de manifeste" sudo -u qs-depot sh -c "echo faux > $A/dossiers/P-faux.json"
attendu_refus "systemd : archives invisibles dans le namespace du dépôt" nsenter -t "$PID_D" -m -- ls "$A/objets"
attendu_refus "AppArmor : même root, sous le profil qs-depot, ne peut pas écrire" \
    aa-exec -p qs-depot -- /usr/bin/python3 -c "open('$A/dossiers/P-faux.json', 'w')"
attendu_refus "AppArmor : même root, sous le profil qs-depot, ne peut pas supprimer" \
    aa-exec -p qs-depot -- /usr/bin/python3 -c "import os; os.unlink('$OBJET')"
attendu_ok "l'objet est toujours intègre après ces tentatives" sh -c "sha256sum '$OBJET' | grep -q '^$ATTENDU '"

echo "== 4. Autres refus attendus"
attendu_refus "analyste : modification directe d'un original" sudo -u "$ANALYSTE" sh -c "echo x >> '$OBJET'"
attendu_refus "analyste : export hors de son répertoire (garde-fou AppArmor de qs-analyst)" sudo -iu "$ANALYSTE" qs-analyst exporter "$NUMERO" /tmp/fuite.bin
attendu_refus "compte quelconque (nobody) : lecture des archives" sudo -u nobody ls "$A/objets"
attendu_refus "qs-depot : pas de shell de connexion" sh -c "getent passwd qs-depot | grep -qv nologin"
attendu_ok "worker sans réseau (seule l'interface lo)" sh -c "[ \$(nsenter -t $PID_A -n ip -o link | wc -l) -eq 1 ]"
# En root dans l'espace de noms du dépôt : seul ProtectSystem=strict peut refuser.
attendu_refus "dépôt : /etc en lecture seule dans son namespace (ProtectSystem, même root)" nsenter -t "$PID_D" -m -- touch /etc/qs-test
rm -f /etc/qs-test
attendu_refus "dépôt : écoute réseau hors 127.0.0.1" sh -c "ss -ltnH 'sport = :$PORT' | grep -v '127.0.0.1:$PORT' | grep -q ."

echo "== 5. sudo : trois groupes d'administration"
# « sudo -l -U compte commande », lancé en root, interroge la politique sans rien exécuter : 0 si autorisé, 1 sinon.
# « sudo -n » ne prouverait rien : il échoue aussi pour une commande autorisée, faute de mot de passe.
membre() { id -nG "$1" 2>/dev/null | tr ' ' '\n' | grep -qx "$2"; }
if membre "$EXPLOIT" qs-exploitation; then
    attendu_ok "exploitation ($EXPLOIT) : restart qs-depot autorisé" sudo -l -U "$EXPLOIT" /usr/bin/systemctl restart qs-depot.service
    attendu_refus "exploitation : autre service refusé" sudo -l -U "$EXPLOIT" /usr/bin/systemctl restart ssh.service
    attendu_refus "exploitation : journalctl avec pager refusé" sudo -l -U "$EXPLOIT" /usr/bin/journalctl -u qs-depot.service
    attendu_refus "exploitation : shell root refusé" sudo -l -U "$EXPLOIT" /bin/sh -c id
    attendu_ok "exploitation : sauvegarde autorisée" sudo -l -U "$EXPLOIT" /usr/local/sbin/qs-sauvegarde
    attendu_refus "exploitation : sauvegarde vers une autre destination refusée" sudo -l -U "$EXPLOIT" /usr/local/sbin/qs-sauvegarde /tmp
    attendu_refus "exploitation : contrôle AIDE refusé (réservé à qs-securite)" sudo -l -U "$EXPLOIT" /usr/bin/aide --config=/etc/aide/qs-collecte.conf --check
else
    ko "$EXPLOIT absent ou hors de qs-exploitation : 7 tests non faits (sudo scripts/check.sh <analyste> <exploitant> <controleur>)"
fi
if membre "$CONTROLE" qs-securite; then
    attendu_ok "sécurité ($CONTROLE) : contrôle AIDE autorisé" sudo -l -U "$CONTROLE" /usr/bin/aide --config=/etc/aide/qs-collecte.conf --check
    attendu_ok "sécurité : recherche Audit des lectures de pièces autorisée" sudo -l -U "$CONTROLE" /usr/sbin/ausearch -i -k qs_lecture
    attendu_ok "sécurité : relecture des sessions des administrateurs autorisée" sudo -l -U "$CONTROLE" /usr/bin/sudoreplay -l
    attendu_refus "sécurité : redémarrage d'un service refusé" sudo -l -U "$CONTROLE" /usr/bin/systemctl restart qs-depot.service
    attendu_refus "sécurité : shell root refusé" sudo -l -U "$CONTROLE" /bin/sh -c id
else
    ko "$CONTROLE absent ou hors de qs-securite : 5 tests non faits"
fi
attendu_refus "analyste : aucune commande sudo" sudo -l -U "$ANALYSTE" /usr/local/bin/qs-analyst lister
if [ -n "$SYSADMIN" ] && membre "$SYSADMIN" qs-sysadmins; then
    attendu_ok "sysadmin ($SYSADMIN) : root complet par qs-sysadmins, session enregistrée (log_output)" sh -c \
        "sudo -l -U '$SYSADMIN' | grep -q log_output && sudo -l -U '$SYSADMIN' | grep -q '(ALL : ALL) ALL'"
else
    ko "sysadmin '$SYSADMIN' absent ou hors de qs-sysadmins (lancer check.sh avec sudo depuis ce compte)"
fi
attendu_ok "groupe sudo vide : le root complet passe uniquement par qs-sysadmins" sh -c '[ -z "$(getent group sudo | cut -d: -f4)" ]'
attendu_ok "règles sudo syntaxiquement valides" visudo -cq
attendu_refus "aucune règle NOPASSWD active (sudo sans mot de passe)" sh -c "grep -rhs '^[^#]*NOPASSWD' /etc/sudoers /etc/sudoers.d | grep -q ."

echo "== 6. Noyau, intégrité, journaux"
attendu_ok "sysctl : les 30 réglages de 90-qs-durcissement.conf sont en vigueur" sh -c \
    'n=0; for kv in $(grep -E "^[a-z]" /etc/sysctl.d/90-qs-durcissement.conf | tr -d " "); do
         [ "$(sysctl -n "${kv%%=*}")" = "${kv#*=}" ] || exit 1; n=$((n + 1)); done; [ "$n" -eq 30 ]'
attendu_ok "AIDE : aucun écart sur les composants" aide --config=/etc/aide/qs-collecte.conf --check
attendu_ok "vérification SHA-256 de toutes les pièces" systemctl start qs-verif-archives.service
attendu_ok "journald : persistant, rétention 1 an, plafond 500M (90-qs.conf)" sh -c \
    'F=/etc/systemd/journald.conf.d/90-qs.conf; test -d /var/log/journal && grep -qx "Storage=persistent" $F && grep -qx "MaxRetentionSec=1year" $F && grep -qx "SystemMaxUse=500M" $F'
attendu_ok "règles Audit des archives chargées" sh -c 'auditctl -l | grep -q -- "-k qs_archive"'
attendu_ok "fichier clé LUKS root:root 0400" sh -c '[ "$(stat -c %U:%G:%a /etc/cryptsetup-keys.d/qs_archives.key)" = root:root:400 ]'

echo
echo "Bilan : $OK OK, $KO KO"
[ "$KO" -eq 0 ]

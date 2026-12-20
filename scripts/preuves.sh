#!/bin/sh
# Collecte les preuves texte de l'audit (avant) ou du durcissement (apres).
# Usage : sudo scripts/preuves.sh avant|apres [dossier] [analyste]
set -u
PHASE=${1:-}
case "$PHASE" in avant|apres) ;; *) echo "usage: $0 avant|apres [dossier]" >&2; exit 2 ;; esac
[ "$(id -u)" -eq 0 ] || { echo "à lancer avec sudo" >&2; exit 1; }
OUT=${2:-preuves/$PHASE}
ANALYSTE=${3:-analyste1}
mkdir -p "$OUT"
ARCH=/srv/qs-archives/qs-collecte/archive
REPO=$(CDPATH= cd -- "$(dirname -- "$0")/.." && pwd -P)

VUS=" "
p() {
  f="$OUT/$1"; shift
  case "$VUS" in *" $f "*) ;; *) : > "$f"; VUS="$VUS$f " ;; esac
  { printf '$ %s\n' "$*"; sh -c "$*" 2>&1; printf '\n'; } >> "$f"
}

pid() { systemctl show -p MainPID --value "$1"; }

T=$(mktemp -d); trap 'rm -rf "$T"' EXIT; chmod 0755 "$T"
printf 'piece temoin preuves.sh %s %s\n' "$PHASE" "$(date -Is)" > "$T/temoin.txt"
SHA=$(sha256sum "$T/temoin.txt" | cut -d' ' -f1)
p 00-parcours-nominal.txt 'curl -s http://127.0.0.1:8080/health'
p 00-parcours-nominal.txt "sha256sum $T/temoin.txt"
p 00-parcours-nominal.txt "curl -s --data-binary @$T/temoin.txt -H 'Content-Type: application/octet-stream' http://127.0.0.1:8080/pieces | tee $T/reponse.json"
NUMERO=$(python3 -c 'import json,sys; print(json.load(open(sys.argv[1]))["numero"])' "$T/reponse.json" 2>/dev/null)
i=0; until [ -z "$NUMERO" ] || [ -f "$ARCH/dossiers/$NUMERO.json" ] || [ $i -ge 20 ]; do sleep 1; i=$((i + 1)); done
p 00-parcours-nominal.txt "ls -l $ARCH/dossiers/$NUMERO.json; find $ARCH/objets -name $SHA -printf '%M %u:%g %p\n'"
if id "$ANALYSTE" >/dev/null 2>&1 && command -v qs-analyst >/dev/null 2>&1; then
  p 00-parcours-nominal.txt "sudo -iu $ANALYSTE qs-analyst verifier $NUMERO"
elif id qs-collecte >/dev/null 2>&1 && command -v qs-analyst >/dev/null 2>&1; then
  p 00-parcours-nominal.txt "sudo -u qs-collecte qs-analyst verifier $NUMERO"
else
  p 00-parcours-nominal.txt "echo '(pas de compte $ANALYSTE ou pas de qs-analyst : vérification analyste non jouée)'"
fi

p 01-systeme.txt 'date -Is; hostname; . /etc/os-release; echo "$PRETTY_NAME (debian_version $(cat /etc/debian_version))"; uname -r'
p 01-systeme.txt 'lsblk -o NAME,SIZE,TYPE,FSTYPE,MOUNTPOINTS'
p 01-systeme.txt 'findmnt /srv/qs-archives || echo "(pas un point de montage : dossier du disque système)"'
p 01-systeme.txt 'cryptsetup status qs_archives 2>&1 | head -8'
p 01-systeme.txt 'cat /etc/crypttab; grep qs-archives /etc/fstab'

p 02-unites.txt 'systemctl cat qs-depot.service qs-archive.service'
p 03-identites.txt 'systemctl is-active qs-depot qs-archive; systemctl is-enabled qs-depot qs-archive'
p 03-identites.txt 'systemctl show qs-depot qs-archive -p Id -p User -p Group -p SupplementaryGroups -p AppArmorProfile'
for s in qs-depot qs-archive; do
  p 03-identites.txt "ps -o user,group,pid,cmd -p $(pid $s); grep -E '^(Uid|Gid|Groups|CapEff|CapBnd|NoNewPrivs|Seccomp):' /proc/$(pid $s)/status; cat /proc/$(pid $s)/attr/apparmor/current"
done
p 03-identites.txt 'getent passwd qs-collecte qs-depot qs-archive; getent group qs-collecte qs-spool qs-analystes qs-exploitation qs-securite qs-sysadmins sudo'

p 04-droits.txt 'find /var/spool/qs-collecte /srv/qs-archives /opt/qs-collecte -maxdepth 4 -printf "%M %u:%g %p\n" 2>/dev/null | grep -v __pycache__'
p 04-droits.txt "namei -l $ARCH/objets"
p 04-droits.txt 'getfacl -Rps /srv/qs-archives /var/spool/qs-collecte 2>/dev/null; echo "(vide = aucune ACL étendue)"'
p 04-droits.txt 'find / -xdev -type f -perm /6000 -printf "%m %u:%g %p\n" 2>/dev/null'
p 04-droits.txt 'getcap -r / 2>/dev/null; echo "(fin getcap)"'

P=$(pid qs-depot)
p 05-depot-vs-archives.txt "nsenter -t $P -m -- findmnt -o TARGET,SOURCE,OPTIONS | grep -E \"TARGET|qs-\""
p 05-depot-vs-archives.txt "nsenter -t $P -m -- ls $ARCH/dossiers 2>&1 | head -3"
U=$(ps -o user= -p "$P")
p 05-depot-vs-archives.txt "setpriv --reuid=$U --regid=\$(id -g $U) --init-groups touch $ARCH/dossiers/P-faux.json && echo \"RÉSULTAT : le compte du dépôt ($U) PEUT créer un manifeste\" || echo \"RÉSULTAT : le compte du dépôt ($U) ne peut PAS créer de manifeste\""
O=$(find $ARCH/objets -type f -name "$SHA" 2>/dev/null | head -1)
[ -n "$O" ] || O=$(find $ARCH/objets -type f | head -1)
p 05-depot-vs-archives.txt "setpriv --reuid=$U --regid=\$(id -g $U) --init-groups sh -c 'test -w $O' && echo \"RÉSULTAT : le compte du dépôt PEUT modifier l'original $O\" || echo \"RÉSULTAT : le compte du dépôt ne peut PAS modifier $O\""
if [ "$PHASE" = apres ]; then
  p 05-depot-vs-archives.txt "aa-exec -p qs-depot -- python3 -c \"open('$ARCH/dossiers/P-faux.json','w')\""
  case "$O" in *"$SHA") ;; *) echo "pièce témoin non archivée : essai de suppression sauté" >&2; O= ;; esac
  if [ -n "$O" ]; then
    p 05-depot-vs-archives.txt "aa-exec -p qs-depot -- rm -f $O"
    p 05-depot-vs-archives.txt "ls -l $O; sha256sum $O   # attendu : $SHA"
  fi
  p 05-depot-vs-archives.txt "setpriv --reuid=qs-archive --regid=qs-archive --init-groups aa-exec -p qs-depot -- touch $ARCH/dossiers/P-faux.json"
  p 05-depot-vs-archives.txt "grep 'apparmor=\"DENIED\"' /var/log/audit/audit.log | grep 'profile=\"qs-depot\"' | grep '/srv/qs-archives/' | tail -4"
  p 05-depot-vs-archives.txt "grep 'apparmor=\"DENIED\"' /var/log/audit/audit.log | grep 'profile=\"qs-depot\"' | grep 'operation=\"capable\"' | tail -2"
  p 05-depot-vs-archives.txt "ls $ARCH/dossiers | grep -c faux || true"
fi
rm -f $ARCH/dossiers/P-faux.json

for s in qs-depot qs-archive; do p 06-score-$s.txt "systemd-analyze security $s.service --no-pager"; done
p 06-scores-resume.txt 'for s in qs-depot qs-archive; do printf "%s : " $s; systemd-analyze security $s.service --no-pager | tail -1; done'

p 07-apparmor.txt 'aa-status | grep -E "profiles are|qs-" || echo "(aucun profil qs)"'
p 08-sudo.txt 'ls -l /etc/sudoers.d/; cat /etc/sudoers.d/* 2>/dev/null'
COMPTES=$(for g in qs-exploitation qs-securite qs-sysadmins sudo; do getent group "$g" | cut -d: -f4 | tr , '\n'; done; getent passwd 1000 | cut -d: -f1)
for u in $(printf '%s\n' $COMPTES | awk 'NF && !vu[$0]++'); do p 08-sudo.txt "sudo -l -U $u"; done
p 09-reseau.txt 'ss -ltnp'

p 10-sysctl.txt "sysctl \$(grep -E '^[a-z]' $REPO/config/sysctl/90-qs-durcissement.conf | cut -d= -f1 | tr -d ' ') 2>&1"

p 11-journaux.txt 'journalctl --header 2>/dev/null | grep -m1 "File path" ; ls -d /var/log/journal/* 2>/dev/null || echo "(journal volatil)"'
p 11-journaux.txt 'journalctl -u qs-depot -u qs-archive --no-pager -n 12 -o short-iso'
p 11-journaux.txt 'auditctl -l'
p 11-journaux.txt 'systemctl list-timers --all --no-pager | grep -E "qs-|NEXT" || echo "(aucun timer qs)"'
p 11-journaux.txt 'ls -l /var/lib/aide/ 2>/dev/null || echo "(pas de base AIDE)"'
p 11-journaux.txt 'cat /usr/local/bin/qs-analyst'

echo "Preuves écrites dans $OUT :"
ls -1 "$OUT"

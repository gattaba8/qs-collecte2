"""Consommation sûre du spool et archivage vérifiable."""

from __future__ import annotations

import argparse
import base64
import binascii
import fcntl
import hashlib
import json
import os
from pathlib import Path
import secrets
import time

from collecte import NUMERO_RE, SCHEMA, preparer_spool, synchroniser_repertoire

TAILLE_ENVELOPPE_MAX_DEFAUT = 15 * 1024 * 1024


class EnveloppeInvalide(ValueError):
    pass


def _sha256_fichier(chemin: Path, taille_attendue: int) -> str:
    if chemin.stat().st_size != taille_attendue:
        return ""
    condensat = hashlib.sha256()
    avec = 0
    with chemin.open("rb") as fichier:
        while avec < taille_attendue:
            bloc = fichier.read(min(64 * 1024, taille_attendue - avec))
            if not bloc:
                break
            condensat.update(bloc)
            avec += len(bloc)
        if avec != taille_attendue or fichier.read(1):
            return ""
    return condensat.hexdigest()


def _charger_enveloppe(chemin: Path, taille_maximale: int) -> tuple[dict, bytes]:
    if chemin.stat().st_size > taille_maximale:
        raise EnveloppeInvalide("Enveloppe trop volumineuse")
    try:
        enveloppe = json.loads(chemin.read_text(encoding="utf-8"))
    except (json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise EnveloppeInvalide("JSON invalide") from exc
    if not isinstance(enveloppe, dict) or enveloppe.get("schema") != SCHEMA:
        raise EnveloppeInvalide("Schéma invalide")
    numero = enveloppe.get("numero")
    sha256 = enveloppe.get("sha256")
    taille = enveloppe.get("taille")
    if not isinstance(numero, str) or not NUMERO_RE.fullmatch(numero):
        raise EnveloppeInvalide("Numéro invalide")
    if not isinstance(sha256, str) or len(sha256) != 64:
        raise EnveloppeInvalide("Condensat invalide")
    try:
        int(sha256, 16)
    except ValueError as exc:
        raise EnveloppeInvalide("Condensat invalide") from exc
    if not isinstance(taille, int) or isinstance(taille, bool) or taille < 1:
        raise EnveloppeInvalide("Taille invalide")
    contenu_base64 = enveloppe.get("contenu_base64")
    if not isinstance(contenu_base64, str):
        raise EnveloppeInvalide("Contenu absent")
    try:
        contenu = base64.b64decode(contenu_base64, validate=True)
    except (binascii.Error, ValueError) as exc:
        raise EnveloppeInvalide("Contenu base64 invalide") from exc
    if len(contenu) != taille:
        raise EnveloppeInvalide("Taille incohérente")
    if hashlib.sha256(contenu).hexdigest() != sha256:
        raise EnveloppeInvalide("Échec du contrôle d'intégrité")
    return enveloppe, contenu


def _publier_sans_ecraser(destination: Path, contenu: bytes) -> bool:
    """Publie par lien atomique. Retourne False si la destination existe."""
    destination.parent.mkdir(parents=True, exist_ok=True, mode=0o750)
    temporaire = destination.parent / f".{destination.name}.{secrets.token_hex(8)}.tmp"
    descripteur = os.open(temporaire, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o640)
    try:
        with os.fdopen(descripteur, "wb", closefd=True) as fichier:
            fichier.write(contenu)
            fichier.flush()
            os.fsync(fichier.fileno())
        try:
            os.link(temporaire, destination)
        except FileExistsError:
            return False
        synchroniser_repertoire(destination.parent)
        return True
    finally:
        try:
            temporaire.unlink()
        except FileNotFoundError:
            pass


def _archiver(chemin: Path, archive: Path, taille_enveloppe_max: int) -> None:
    enveloppe, contenu = _charger_enveloppe(chemin, taille_enveloppe_max)
    sha256 = enveloppe["sha256"]
    numero = enveloppe["numero"]
    objet = archive / "objets" / sha256[:2] / sha256
    cree = _publier_sans_ecraser(objet, contenu)
    if not cree:
        try:
            condensat_existant = _sha256_fichier(objet, len(contenu))
        except OSError:
            raise
        if condensat_existant != sha256:
            raise OSError("Un objet existant ne correspond pas à son condensat.")

    manifeste = {
        "schema": "qs-collecte-archive-v1",
        "numero": numero,
        "sha256": sha256,
        "taille": enveloppe["taille"],
        "type_contenu": enveloppe.get("type_contenu", "application/octet-stream"),
        "recu_le": enveloppe.get("recu_le"),
        "objet": str(Path("objets") / sha256[:2] / sha256),
    }
    donnees = json.dumps(manifeste, ensure_ascii=False, sort_keys=True, indent=2).encode("utf-8") + b"\n"
    chemin_manifeste = archive / "dossiers" / f"{numero}.json"
    manifeste_cree = _publier_sans_ecraser(chemin_manifeste, donnees)
    if not manifeste_cree:
        try:
            existant = json.loads(chemin_manifeste.read_text(encoding="utf-8"))
        except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
            raise OSError("Le manifeste existant est illisible.") from exc
        if existant != manifeste:
            raise OSError("Le numéro existe déjà avec un manifeste différent.")


def _deplacer_rejet(chemin: Path, spool: Path) -> None:
    destination = spool / "rejets" / chemin.name
    if destination.exists():
        destination = spool / "rejets" / f"{chemin.stem}-{secrets.token_hex(4)}.json"
    os.replace(chemin, destination)
    synchroniser_repertoire(destination.parent)


def _remettre_en_attente(chemin: Path, spool: Path) -> None:
    destination = spool / "attente" / chemin.name
    if destination.exists():
        destination = spool / "attente" / f"{chemin.stem}-{secrets.token_hex(4)}.json"
    os.replace(chemin, destination)
    synchroniser_repertoire(destination.parent)


def traiter_disponibles(
    spool: Path, archive: Path, taille_enveloppe_max: int = TAILLE_ENVELOPPE_MAX_DEFAUT
) -> dict[str, int]:
    spool = Path(spool)
    archive = Path(archive)
    preparer_spool(spool)
    bilan = {"archives": 0, "rejets": 0, "echecs": 0}
    verrou = spool / "temporaire" / ".verrou-archive"
    with verrou.open("a+b") as fichier_verrou:
        try:
            fcntl.flock(fichier_verrou, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as exc:
            raise RuntimeError("Un autre worker d'archivage est actif.") from exc

        attentes_initiales = sorted((spool / "attente").glob("*.json"))

        def traiter(chemin: Path) -> None:
            try:
                _archiver(chemin, archive, taille_enveloppe_max)
            except EnveloppeInvalide as exc:
                _deplacer_rejet(chemin, spool)
                bilan["rejets"] += 1
                print(f"archive: {chemin.stem} rejetee ({exc})", flush=True)
            except OSError as exc:
                _remettre_en_attente(chemin, spool)
                bilan["echecs"] += 1
                print(f"archive: {chemin.stem} echec temporaire ({exc})", flush=True)
            else:
                chemin.unlink()
                synchroniser_repertoire(chemin.parent)
                bilan["archives"] += 1
                print(f"archive: {chemin.stem} archivee", flush=True)

        # Les reliquats d'un arrêt brutal sont résolus avant toute nouvelle
        # revendication, afin de ne jamais écraser un fichier homonyme.
        for chemin in sorted((spool / "traitement").glob("*.json")):
            traiter(chemin)

        for attente in attentes_initiales:
            revendique = spool / "traitement" / attente.name
            if revendique.exists():
                continue
            try:
                os.rename(attente, revendique)
            except FileNotFoundError:
                continue
            traiter(revendique)
    return bilan


def main() -> int:
    analyseur = argparse.ArgumentParser(description="Archive les pièces déposées dans le spool local.")
    analyseur.add_argument("--une-fois", action="store_true", help="traite le stock présent puis quitte")
    analyseur.add_argument("--delai", type=float, default=2.0, help="délai entre deux passages")
    arguments = analyseur.parse_args()
    if arguments.delai < 0.1:
        analyseur.error("--delai doit être supérieur ou égal à 0,1 seconde")
    spool = Path(os.environ.get("QS_SPOOL", "./spool")).resolve()
    archive = Path(os.environ.get("QS_ARCHIVE", "./archives")).resolve()
    taille_max = int(os.environ.get("QS_MAX_ENVELOPE_BYTES", TAILLE_ENVELOPPE_MAX_DEFAUT))
    while True:
        bilan = traiter_disponibles(spool, archive, taille_max)
        if arguments.une_fois:
            print(json.dumps(bilan, ensure_ascii=False))
            return 0 if bilan["echecs"] == 0 else 1
        time.sleep(arguments.delai)


if __name__ == "__main__":
    raise SystemExit(main())

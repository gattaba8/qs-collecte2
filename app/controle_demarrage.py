#!/usr/bin/env python3
"""Contrôles défensifs des chemins installés avant le démarrage des services."""

from __future__ import annotations

import grp
import os
import pwd
import stat
import sys
from pathlib import Path

MARQUEUR = "# Managed by qs-collecte/install.sh"
SOURCES = (
    "collecte.py",
    "depot.py",
    "frontend.py",
    "archivage.py",
    "archive.py",
    "analyst.py",
    "controle_demarrage.py",
)


class ControleInvalide(RuntimeError):
    """État installé incompatible avec les garanties attendues."""


def _mode(chemin: Path) -> int:
    return stat.S_IMODE(chemin.lstat().st_mode)


def _sans_lien_symbolique(chemin: Path) -> None:
    if not chemin.is_absolute():
        raise ControleInvalide(f"chemin non absolu: {chemin}")
    courant = Path("/")
    for partie in chemin.parts[1:]:
        courant /= partie
        try:
            attributs = courant.lstat()
        except FileNotFoundError as exc:
            raise ControleInvalide(f"chemin absent: {courant}") from exc
        if stat.S_ISLNK(attributs.st_mode):
            raise ControleInvalide(f"lien symbolique interdit: {courant}")


def _repertoire(
    chemin: Path, *, proprietaire: int, groupe: int, mode: int
) -> None:
    _sans_lien_symbolique(chemin)
    attributs = chemin.lstat()
    if not stat.S_ISDIR(attributs.st_mode):
        raise ControleInvalide(f"répertoire attendu: {chemin}")
    if attributs.st_uid != proprietaire or attributs.st_gid != groupe:
        raise ControleInvalide(f"propriétaire ou groupe inattendu: {chemin}")
    if stat.S_IMODE(attributs.st_mode) != mode:
        raise ControleInvalide(
            f"permissions inattendues sur {chemin}: {_mode(chemin):04o}, attendu {mode:04o}"
        )


def _parents_fiables(chemin: Path) -> None:
    """Exige une chaîne root non modifiable jusqu'au répertoire fourni."""
    _sans_lien_symbolique(chemin)
    courant = Path("/")
    for partie in chemin.parts[1:]:
        courant /= partie
        attributs = courant.lstat()
        permissions = stat.S_IMODE(attributs.st_mode)
        if not stat.S_ISDIR(attributs.st_mode):
            raise ControleInvalide(f"parent non répertoire: {courant}")
        if attributs.st_uid != 0 or permissions & 0o022:
            raise ControleInvalide(f"parent non fiable: {courant}")
        if not permissions & 0o001:
            raise ControleInvalide(f"parent non traversable par le service: {courant}")


def _fichier_root(
    chemin: Path, *, executable: bool = False, uid_root: int = 0
) -> None:
    _sans_lien_symbolique(chemin)
    attributs = chemin.lstat()
    if not stat.S_ISREG(attributs.st_mode):
        raise ControleInvalide(f"fichier ordinaire attendu: {chemin}")
    if attributs.st_uid != uid_root:
        raise ControleInvalide(f"fichier non détenu par root: {chemin}")
    permissions = stat.S_IMODE(attributs.st_mode)
    if permissions & 0o022:
        raise ControleInvalide(f"fichier modifiable par groupe/autres: {chemin}")
    if executable and not permissions & 0o100:
        raise ControleInvalide(f"fichier non exécutable par root: {chemin}")


def _marqueur(racine: Path, *, uid_root: int = 0) -> None:
    chemin = racine / ".qs-collecte-managed"
    _fichier_root(chemin, uid_root=uid_root)
    lignes = chemin.read_text(encoding="utf-8").splitlines()[:2]
    if MARQUEUR not in lignes:
        raise ControleInvalide(f"marqueur de gestion invalide: {chemin}")


def verifier_installation(
    spool: Path,
    archive: Path,
    application: Path,
    *,
    uid_depot: int,
    uid_archive: int,
    gid_spool: int,
    gid_archive: int,
    gid_analystes: int,
    uid_root: int = 0,
    gid_root: int = 0,
    role: str = "archive",
    verifier_parents: bool = True,
) -> None:
    """Vérifie la politique de droits durcie.

    role="depot"   : spool et code seulement (le dépôt n'a aucun accès aux archives) ;
    role="archive" : spool, archives et code.
    """
    if role not in ("depot", "archive"):
        raise ControleInvalide(f"rôle inconnu: {role}")
    spool = Path(spool)
    archive = Path(archive)
    application = Path(application)

    if archive.name != "archive":
        raise ControleInvalide(f"racine d'archive inattendue: {archive}")

    # Spool : partagé entre dépôt (écrit) et archivage (consomme) via le groupe qs-spool.
    if verifier_parents:
        _parents_fiables(spool.parent)
    _repertoire(spool, proprietaire=uid_root, groupe=gid_spool, mode=0o750)
    _marqueur(spool, uid_root=uid_root)
    _repertoire(spool / "temporaire", proprietaire=uid_depot, groupe=gid_spool, mode=0o2710)
    _repertoire(spool / "attente", proprietaire=uid_depot, groupe=gid_spool, mode=0o2770)
    for nom in ("traitement", "rejets"):
        _repertoire(spool / nom, proprietaire=uid_archive, groupe=gid_archive, mode=0o700)

    # Archives : écrites par qs-archive seul, lisibles par le groupe qs-analystes.
    if role == "archive":
        racine_archive = archive.parent
        if verifier_parents:
            _parents_fiables(racine_archive.parent)
        _repertoire(racine_archive, proprietaire=uid_root, groupe=gid_root, mode=0o755)
        _marqueur(racine_archive, uid_root=uid_root)
        _repertoire(archive, proprietaire=uid_archive, groupe=gid_analystes, mode=0o2750)
        for nom in ("objets", "dossiers"):
            _repertoire(archive / nom, proprietaire=uid_archive, groupe=gid_analystes, mode=0o2750)

    _repertoire(application, proprietaire=uid_root, groupe=gid_root, mode=0o755)
    if verifier_parents:
        _parents_fiables(application.parent)
    _marqueur(application.parent, uid_root=uid_root)
    for nom in SOURCES:
        _fichier_root(application / nom, uid_root=uid_root)


def main() -> int:
    if len(sys.argv) != 2 or sys.argv[1] not in ("depot", "archive"):
        print(f"Usage: {sys.argv[0]} depot|archive", file=sys.stderr)
        return 2
    try:
        spool = Path(os.environ["QS_SPOOL"])
        archive = Path(os.environ["QS_ARCHIVE"])
        verifier_installation(
            spool,
            archive,
            Path(__file__).parent,
            uid_depot=pwd.getpwnam("qs-depot").pw_uid,
            uid_archive=pwd.getpwnam("qs-archive").pw_uid,
            gid_spool=grp.getgrnam("qs-spool").gr_gid,
            gid_archive=grp.getgrnam("qs-archive").gr_gid,
            gid_analystes=grp.getgrnam("qs-analystes").gr_gid,
            role=sys.argv[1],
        )
    except (ControleInvalide, KeyError, OSError, UnicodeError) as exc:
        print(f"Contrôle de démarrage refusé: {exc}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

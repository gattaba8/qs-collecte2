"""Création atomique des enveloppes de pièces à conviction."""

from __future__ import annotations

import base64
from datetime import datetime, timezone
import hashlib
import json
import os
from pathlib import Path
import re
import secrets
from typing import Iterable

SCHEMA = "qs-collecte-envelope-v1"
NUMERO_RE = re.compile(r"^P-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{16}$")


class DepotRefuse(ValueError):
    """Le contenu reçu ne respecte pas le contrat de dépôt."""


def preparer_spool(spool: Path) -> None:
    for nom in ("attente", "traitement", "rejets", "temporaire"):
        (spool / nom).mkdir(parents=True, exist_ok=True, mode=0o700)


def synchroniser_repertoire(chemin: Path) -> None:
    descripteur = os.open(chemin, os.O_RDONLY | getattr(os, "O_DIRECTORY", 0))
    try:
        os.fsync(descripteur)
    finally:
        os.close(descripteur)


def nouveau_numero() -> str:
    instant = datetime.now(timezone.utc).strftime("%Y%m%dT%H%M%SZ")
    return f"P-{instant}-{secrets.token_hex(8)}"


def _ecrire_tout(fichier, donnees: bytes) -> None:
    fichier.write(donnees)


def deposer_flux(
    spool: Path,
    morceaux: Iterable[bytes],
    taille_annoncee: int,
    type_contenu: str,
    taille_maximale: int,
) -> dict[str, str]:
    """Écrit une unique enveloppe JSON, publiée atomiquement sans écrasement."""
    spool = Path(spool)
    preparer_spool(spool)
    if taille_annoncee <= 0:
        raise DepotRefuse("La pièce est vide.")
    if taille_annoncee > taille_maximale:
        raise DepotRefuse("La pièce dépasse la taille autorisée.")

    numero = nouveau_numero()
    temporaire = spool / "temporaire" / f".{numero}.{secrets.token_hex(8)}.tmp"
    destination = spool / "attente" / f"{numero}.json"
    condensat = hashlib.sha256()
    recus = 0
    reste_base64 = b""

    descripteur = os.open(temporaire, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o640)
    try:
        with os.fdopen(descripteur, "wb", closefd=True) as fichier:
            _ecrire_tout(fichier, b'{"schema":"' + SCHEMA.encode("ascii") + b'","contenu_base64":"')
            for morceau in morceaux:
                if not isinstance(morceau, bytes):
                    raise DepotRefuse("Le flux contient des données invalides.")
                recus += len(morceau)
                if recus > taille_annoncee or recus > taille_maximale:
                    raise DepotRefuse("Le flux reçu dépasse la taille annoncée.")
                condensat.update(morceau)
                a_encoder = reste_base64 + morceau
                longueur = (len(a_encoder) // 3) * 3
                if longueur:
                    _ecrire_tout(fichier, base64.b64encode(a_encoder[:longueur]))
                reste_base64 = a_encoder[longueur:]
            if recus != taille_annoncee:
                raise DepotRefuse("Le flux reçu est incomplet.")
            if reste_base64:
                _ecrire_tout(fichier, base64.b64encode(reste_base64))
            suffixe = {
                "numero": numero,
                "sha256": condensat.hexdigest(),
                "taille": recus,
                "type_contenu": (type_contenu or "application/octet-stream")[:255],
                "recu_le": datetime.now(timezone.utc).isoformat(timespec="seconds"),
            }
            _ecrire_tout(fichier, b'",' + json.dumps(suffixe, ensure_ascii=False, separators=(",", ":"))[1:].encode("utf-8"))
            fichier.flush()
            os.fsync(fichier.fileno())
        try:
            os.link(temporaire, destination)
        except FileExistsError as exc:
            raise DepotRefuse("Le numéro de dépôt existe déjà.") from exc
        synchroniser_repertoire(destination.parent)
        temporaire.unlink()
        synchroniser_repertoire(temporaire.parent)
    except Exception:
        try:
            temporaire.unlink()
        except FileNotFoundError:
            pass
        raise

    return {"numero": numero, "sha256": condensat.hexdigest()}

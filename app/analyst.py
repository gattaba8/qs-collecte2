#!/usr/bin/env python3
"""Consultation et export vérifié des archives de collecte."""

from __future__ import annotations

import argparse
import hashlib
import json
import os
from pathlib import Path
import sys

from collecte import NUMERO_RE


class ArchiveInvalide(ValueError):
    pass


def charger_manifeste(archive: Path, numero: str) -> dict:
    if not NUMERO_RE.fullmatch(numero):
        raise ArchiveInvalide("Numéro de pièce invalide.")
    chemin = archive / "dossiers" / f"{numero}.json"
    try:
        document = json.loads(chemin.read_text(encoding="utf-8"))
    except FileNotFoundError as exc:
        raise ArchiveInvalide("Pièce introuvable.") from exc
    except (OSError, json.JSONDecodeError, UnicodeDecodeError) as exc:
        raise ArchiveInvalide("Manifeste illisible.") from exc
    sha256 = document.get("sha256")
    if (
        document.get("schema") != "qs-collecte-archive-v1"
        or document.get("numero") != numero
        or not isinstance(sha256, str)
        or len(sha256) != 64
    ):
        raise ArchiveInvalide("Manifeste incohérent.")
    try:
        int(sha256, 16)
    except ValueError as exc:
        raise ArchiveInvalide("Condensat invalide.") from exc
    attendu = str(Path("objets") / sha256[:2] / sha256)
    if document.get("objet") != attendu:
        raise ArchiveInvalide("Référence d'objet invalide.")
    return document


def chemin_objet(archive: Path, manifeste: dict) -> Path:
    sha256 = manifeste["sha256"]
    return archive / "objets" / sha256[:2] / sha256


def verifier(archive: Path, manifeste: dict) -> None:
    objet = chemin_objet(archive, manifeste)
    try:
        taille = objet.stat().st_size
        condensat = hashlib.sha256()
        avec = 0
        with objet.open("rb") as fichier:
            while bloc := fichier.read(64 * 1024):
                condensat.update(bloc)
                avec += len(bloc)
    except OSError as exc:
        raise ArchiveInvalide("Objet archivé illisible.") from exc
    if taille != manifeste.get("taille") or avec != taille or condensat.hexdigest() != manifeste["sha256"]:
        raise ArchiveInvalide("L'objet archivé n'est pas intègre.")


def lister(archive: Path) -> list[dict]:
    dossiers = archive / "dossiers"
    if not dossiers.exists():
        return []
    resultats = []
    for chemin in sorted(dossiers.glob("P-*.json")):
        numero = chemin.stem
        try:
            resultats.append(charger_manifeste(archive, numero))
        except ArchiveInvalide:
            continue
    return resultats


def exporter(archive: Path, manifeste: dict, destination: Path) -> None:
    verifier(archive, manifeste)
    source = chemin_objet(archive, manifeste)
    destination.parent.mkdir(parents=True, exist_ok=True)
    try:
        descripteur = os.open(destination, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError as exc:
        raise ArchiveInvalide("La destination existe déjà.") from exc
    try:
        with os.fdopen(descripteur, "wb", closefd=True) as sortie, source.open("rb") as entree:
            while True:
                bloc = entree.read(64 * 1024)
                if not bloc:
                    break
                sortie.write(bloc)
            sortie.flush()
            os.fsync(sortie.fileno())
    except Exception:
        try:
            destination.unlink()
        except FileNotFoundError:
            pass
        raise


def construire_analyseur() -> argparse.ArgumentParser:
    analyseur = argparse.ArgumentParser(description="Consulte et vérifie les pièces archivées.")
    sous_commandes = analyseur.add_subparsers(dest="commande", required=True)
    liste = sous_commandes.add_parser("lister", help="liste les pièces archivées")
    liste.add_argument("--json", action="store_true", help="produit un tableau JSON")
    lire = sous_commandes.add_parser("lire", help="affiche le manifeste d'une pièce")
    lire.add_argument("numero")
    controle = sous_commandes.add_parser("verifier", help="vérifie le contenu d'une pièce")
    controle.add_argument("numero")
    export = sous_commandes.add_parser("exporter", help="exporte une copie après vérification")
    export.add_argument("numero")
    export.add_argument("destination", type=Path)
    return analyseur


def main() -> int:
    arguments = construire_analyseur().parse_args()
    archive = Path(os.environ.get("QS_ARCHIVE", "./archives")).resolve()
    try:
        if arguments.commande == "lister":
            documents = lister(archive)
            if arguments.json:
                print(json.dumps(documents, ensure_ascii=False, indent=2))
            else:
                for document in documents:
                    print(f"{document['numero']}  {document['sha256']}  {document['taille']} octets")
        else:
            manifeste = charger_manifeste(archive, arguments.numero)
            if arguments.commande == "lire":
                print(json.dumps(manifeste, ensure_ascii=False, indent=2, sort_keys=True))
            elif arguments.commande == "verifier":
                verifier(archive, manifeste)
                print(f"{arguments.numero} : pièce intègre")
            elif arguments.commande == "exporter":
                exporter(archive, manifeste, arguments.destination)
                print(f"Copie exportée vers {arguments.destination}")
    except ArchiveInvalide as exc:
        print(f"Erreur : {exc}", file=sys.stderr)
        return 2
    except OSError as exc:
        print(f"Erreur de stockage : {exc}", file=sys.stderr)
        return 3
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

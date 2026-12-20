#!/usr/bin/env python3
"""Service HTTP local de dépôt de pièces numériques."""

from __future__ import annotations

from http.server import BaseHTTPRequestHandler, HTTPServer
import json
import os
from pathlib import Path
import sys
from urllib.parse import urlsplit

from collecte import DepotRefuse, deposer_flux
from frontend import page_accueil, ressource

TAILLE_MAXIMALE_DEFAUT = 10 * 1024 * 1024


def _entier_environnement(nom: str, valeur_defaut: int, minimum: int, maximum: int) -> int:
    texte = os.environ.get(nom, str(valeur_defaut))
    try:
        valeur = int(texte)
    except ValueError as exc:
        raise SystemExit(f"{nom} doit être un entier.") from exc
    if not minimum <= valeur <= maximum:
        raise SystemExit(f"{nom} doit être compris entre {minimum} et {maximum}.")
    return valeur


def creer_gestionnaire(spool: Path, taille_maximale: int):
    class GestionnaireDepot(BaseHTTPRequestHandler):
        server_version = "CollecteLocale"
        sys_version = ""
        protocol_version = "HTTP/1.1"

        def log_message(self, format_, *arguments):
            sys.stderr.write("depot: " + (format_ % arguments) + "\n")

        def _json(self, statut: int, document: dict) -> None:
            corps = json.dumps(document, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
            self._reponse(statut, "application/json; charset=utf-8", corps)

        def _reponse(
            self,
            statut: int,
            type_contenu: str,
            corps: bytes,
            entetes: dict[str, str] | None = None,
        ) -> None:
            self.send_response(statut)
            self.send_header("Content-Type", type_contenu)
            self.send_header("Content-Length", str(len(corps)))
            self.send_header("Cache-Control", "no-store")
            self.send_header("X-Content-Type-Options", "nosniff")
            self.send_header("Referrer-Policy", "no-referrer")
            if entetes:
                for nom, valeur in entetes.items():
                    self.send_header(nom, valeur)
            self.send_header("Connection", "close")
            self.end_headers()
            self.wfile.write(corps)
            self.close_connection = True

        def do_GET(self):
            chemin = self.path.split("?", 1)[0]
            if chemin in ("/", "/depot"):
                self._reponse(
                    200,
                    "text/html; charset=utf-8",
                    page_accueil(taille_maximale),
                    {
                        "Content-Security-Policy": (
                            "default-src 'none'; base-uri 'none'; form-action 'none'; "
                            "frame-ancestors 'none'; img-src 'self'; font-src 'self'; "
                            "style-src 'self'; script-src 'self'; connect-src 'self'"
                        ),
                        "X-Frame-Options": "DENY",
                        "Permissions-Policy": (
                            "camera=(), microphone=(), geolocation=(), payment=(), usb=()"
                        ),
                    },
                )
            elif chemin.startswith("/assets/"):
                element = ressource(chemin)
                if element is None:
                    self._json(404, {"erreur": "ressource_introuvable"})
                else:
                    type_contenu, corps = element
                    self._reponse(200, type_contenu, corps)
            elif chemin == "/health":
                self._json(200, {"etat": "disponible"})
            elif chemin == "/pieces":
                self._json(405, {"erreur": "methode_non_autorisee"})
            else:
                self._json(404, {"erreur": "ressource_introuvable"})

        def do_POST(self):
            if self.path != "/pieces":
                self._json(404, {"erreur": "ressource_introuvable"})
                return
            origine = self.headers.get("Origin")
            site_source = self.headers.get("Sec-Fetch-Site", "").lower()
            hote_requete = self.headers.get("Host", "")
            if site_source == "cross-site" or (
                origine and urlsplit(origine).netloc != hote_requete
            ):
                self._json(403, {"erreur": "origine_non_autorisee"})
                return
            if self.headers.get("Transfer-Encoding"):
                self._json(400, {"erreur": "encodage_transfert_non_accepte"})
                return
            texte_longueur = self.headers.get("Content-Length")
            if texte_longueur is None:
                self._json(411, {"erreur": "longueur_requise"})
                return
            try:
                longueur = int(texte_longueur)
            except ValueError:
                self._json(400, {"erreur": "longueur_invalide"})
                return
            if longueur <= 0:
                self._json(400, {"erreur": "piece_vide"})
                return
            if longueur > taille_maximale:
                self._json(413, {"erreur": "piece_trop_volumineuse"})
                return

            def morceaux():
                restant = longueur
                while restant:
                    morceau = self.rfile.read(min(restant, 64 * 1024))
                    if not morceau:
                        break
                    restant -= len(morceau)
                    yield morceau

            try:
                resultat = deposer_flux(
                    spool,
                    morceaux(),
                    longueur,
                    self.headers.get_content_type(),
                    taille_maximale,
                )
            except DepotRefuse:
                self._json(400, {"erreur": "piece_invalide"})
            except OSError:
                self._json(503, {"erreur": "stockage_indisponible"})
            else:
                sys.stderr.write(
                    f"depot: recu {resultat['numero']} sha256={resultat['sha256']}\n"
                )
                self._json(201, resultat)

        def do_PUT(self):
            self._json(405, {"erreur": "methode_non_autorisee"})

        def do_DELETE(self):
            self._json(405, {"erreur": "methode_non_autorisee"})

    return GestionnaireDepot


def creer_serveur(hote: str, port: int, spool: Path, taille_maximale: int) -> HTTPServer:
    return HTTPServer((hote, port), creer_gestionnaire(Path(spool), taille_maximale))


def main() -> int:
    spool = Path(os.environ.get("QS_SPOOL", "./spool")).resolve()
    port = _entier_environnement("QS_PORT", 8080, 1, 65535)
    taille_maximale = _entier_environnement(
        "QS_MAX_BYTES", TAILLE_MAXIMALE_DEFAUT, 1, 1024 * 1024 * 1024
    )
    serveur = creer_serveur("127.0.0.1", port, spool, taille_maximale)
    print(f"Dépôt disponible sur http://127.0.0.1:{port}", flush=True)
    try:
        serveur.serve_forever()
    except KeyboardInterrupt:
        pass
    finally:
        serveur.server_close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())

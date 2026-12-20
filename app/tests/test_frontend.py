import http.client
import json
from pathlib import Path
import shutil
import sys
import tempfile
import threading
import unittest

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))


class TestsPortailDepot(unittest.TestCase):
    def setUp(self):
        import depot

        self.racine = Path(tempfile.mkdtemp(prefix="qs-portail-test-"))
        self.spool = self.racine / "spool"
        self.serveur = depot.creer_serveur("127.0.0.1", 0, self.spool, 1024)
        self.fil = threading.Thread(target=self.serveur.serve_forever, daemon=True)
        self.fil.start()
        self.port = self.serveur.server_address[1]

    def tearDown(self):
        self.serveur.shutdown()
        self.serveur.server_close()
        self.fil.join(timeout=2)
        shutil.rmtree(self.racine)

    def requete(self, methode, chemin, corps=None, entetes=None):
        connexion = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
        connexion.request(methode, chemin, body=corps, headers=entetes or {})
        reponse = connexion.getresponse()
        donnees = reponse.read()
        entetes_reponse = dict(reponse.getheaders())
        connexion.close()
        return reponse.status, entetes_reponse, donnees

    def test_accueil_est_un_portail_francais_autonome_et_securise(self):
        statut, entetes, corps = self.requete("GET", "/")
        texte = corps.decode("utf-8")

        self.assertEqual(statut, 200)
        self.assertEqual(entetes["Content-Type"], "text/html; charset=utf-8")
        self.assertEqual(entetes["Cache-Control"], "no-store")
        self.assertIn("default-src 'none'", entetes["Content-Security-Policy"])
        self.assertIn("connect-src 'self'", entetes["Content-Security-Policy"])
        self.assertEqual(entetes["Referrer-Policy"], "no-referrer")
        self.assertEqual(entetes["X-Frame-Options"], "DENY")
        self.assertIn('lang="fr"', texte)
        self.assertIn("Déposer une pièce", texte)
        self.assertIn("/assets/logo.png", texte)
        self.assertIn("/assets/portail.css", texte)
        self.assertIn("/assets/portail.js", texte)
        self.assertIn('data-max-bytes="1024"', texte)
        self.assertNotIn("https://", texte)
        self.assertNotIn("http://", texte)
        self.assertNotIn("telemetry", texte.lower())
        self.assertNotIn("analytics", texte.lower())

    def test_assets_embarques_sont_servis_sans_dependance_externe(self):
        attentes = {
            "/assets/logo.png": "image/png",
            "/assets/orbitron.woff2": "font/woff2",
            "/assets/inter.woff2": "font/woff2",
            "/assets/portail.css": "text/css; charset=utf-8",
            "/assets/portail.js": "text/javascript; charset=utf-8",
        }
        for chemin, type_attendu in attentes.items():
            with self.subTest(chemin=chemin):
                statut, entetes, corps = self.requete("GET", chemin)
                self.assertEqual(statut, 200)
                self.assertEqual(entetes["Content-Type"], type_attendu)
                self.assertGreater(len(corps), 100)
                self.assertEqual(entetes["X-Content-Type-Options"], "nosniff")
                if chemin.endswith((".css", ".js")):
                    texte = corps.decode("utf-8")
                    self.assertNotIn("https://", texte)
                    self.assertNotIn("http://", texte)

    def test_javascript_utilise_uniquement_le_depot_existant_et_prepare_le_recu(self):
        _, _, corps = self.requete("GET", "/assets/portail.js")
        script = corps.decode("utf-8")

        self.assertIn("POST", script)
        self.assertIn("/pieces", script)
        self.assertIn("numero", script)
        self.assertIn("sha256", script)
        self.assertIn("clipboard", script)
        self.assertIn("download", script)
        self.assertNotIn("/admin", script)
        self.assertNotIn("localStorage", script)
        self.assertNotIn("sessionStorage", script)

    def test_route_inconnue_ne_divulgue_aucune_donnee(self):
        statut, entetes, corps = self.requete("GET", "/pieces/P-secret")
        self.assertEqual(statut, 404)
        self.assertEqual(entetes["Content-Type"], "application/json; charset=utf-8")
        self.assertEqual(json.loads(corps), {"erreur": "ressource_introuvable"})

    def test_depot_depuis_le_portail_reste_un_corps_binaire_brut(self):
        contenu = b"preuve depuis navigateur"
        statut, _, corps = self.requete(
            "POST",
            "/pieces",
            contenu,
            {"Content-Type": "application/pdf", "Content-Length": str(len(contenu))},
        )
        resultat = json.loads(corps)

        self.assertEqual(statut, 201)
        self.assertRegex(resultat["numero"], r"^P-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{16}$")
        self.assertRegex(resultat["sha256"], r"^[0-9a-f]{64}$")
        self.assertEqual(len(list((self.spool / "attente").glob("*.json"))), 1)

    def test_un_site_tiers_ne_peut_pas_declencher_un_depot_navigateur(self):
        statut, _, corps = self.requete(
            "POST",
            "/pieces",
            b"depot force",
            {
                "Content-Type": "text/plain",
                "Origin": "https://site-tiers.invalid",
                "Sec-Fetch-Site": "cross-site",
            },
        )

        self.assertEqual(statut, 403)
        self.assertEqual(json.loads(corps), {"erreur": "origine_non_autorisee"})
        self.assertFalse(list((self.spool / "attente").glob("*.json")))


if __name__ == "__main__":
    unittest.main()

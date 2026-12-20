import base64
import hashlib
import http.client
import json
import os
from pathlib import Path
import shutil
import subprocess
import sys
import tempfile
import threading
import time
import unittest

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))


class EnvironnementTemporaire(unittest.TestCase):
    def setUp(self):
        self.racine = Path(tempfile.mkdtemp(prefix="qs-collecte-test-"))
        self.spool = self.racine / "spool"
        self.archive = self.racine / "archive"
        self.spool.mkdir()
        self.archive.mkdir()

    def tearDown(self):
        shutil.rmtree(self.racine)


class TestsEnveloppe(EnvironnementTemporaire):
    def test_creation_atomique_et_integrite_de_lenveloppe(self):
        import collecte

        contenu = b"preuve numerique\x00\xff"
        resultat = collecte.deposer_flux(
            self.spool, [contenu[:7], contenu[7:]], len(contenu), "application/octet-stream", 1024
        )

        fichiers = list((self.spool / "attente").glob("*.json"))
        self.assertEqual(len(fichiers), 1)
        self.assertEqual(resultat["sha256"], hashlib.sha256(contenu).hexdigest())
        enveloppe = json.loads(fichiers[0].read_text(encoding="utf-8"))
        self.assertEqual(base64.b64decode(enveloppe["contenu_base64"]), contenu)
        self.assertEqual(enveloppe["numero"], resultat["numero"])
        self.assertFalse(list((self.spool / "temporaire").iterdir()))

    def test_taille_annoncee_superieure_a_la_limite_refusee_sans_fichier(self):
        import collecte

        with self.assertRaises(collecte.DepotRefuse):
            collecte.deposer_flux(self.spool, [b"12345"], 5, "application/octet-stream", 4)
        self.assertFalse(list(self.spool.rglob("*.json")))

    def test_flux_tronque_refuse_sans_enveloppe(self):
        import collecte

        with self.assertRaises(collecte.DepotRefuse):
            collecte.deposer_flux(self.spool, [b"abc"], 4, "application/octet-stream", 10)
        self.assertFalse(list((self.spool / "attente").glob("*.json")))


class TestsArchivage(EnvironnementTemporaire):
    def _deposer(self, contenu=b"piece a archiver"):
        import collecte

        return collecte.deposer_flux(
            self.spool, [contenu], len(contenu), "application/octet-stream", 1024
        )

    def test_worker_archive_et_verifie_le_hash(self):
        import archivage

        depot = self._deposer()
        bilan = archivage.traiter_disponibles(self.spool, self.archive)

        self.assertEqual(bilan, {"archives": 1, "rejets": 0, "echecs": 0})
        manifeste = json.loads(
            (self.archive / "dossiers" / f"{depot['numero']}.json").read_text(encoding="utf-8")
        )
        objet = self.archive / manifeste["objet"]
        self.assertEqual(hashlib.sha256(objet.read_bytes()).hexdigest(), depot["sha256"])
        self.assertFalse(list((self.spool / "attente").iterdir()))
        self.assertFalse(list((self.spool / "traitement").iterdir()))

    def test_enveloppe_alteree_est_isolee_et_non_archivee(self):
        import archivage

        depot = self._deposer(b"original")
        chemin = next((self.spool / "attente").glob("*.json"))
        enveloppe = json.loads(chemin.read_text(encoding="utf-8"))
        enveloppe["contenu_base64"] = base64.b64encode(b"altere").decode("ascii")
        chemin.write_text(json.dumps(enveloppe), encoding="utf-8")

        bilan = archivage.traiter_disponibles(self.spool, self.archive)

        self.assertEqual(bilan["rejets"], 1)
        self.assertFalse((self.archive / "dossiers" / f"{depot['numero']}.json").exists())
        self.assertEqual(len(list((self.spool / "rejets").glob("*.json"))), 1)

    def test_reprise_idempotente_apres_objet_deja_present(self):
        import archivage

        contenu = b"reprise"
        depot = self._deposer(contenu)
        objet = self.archive / "objets" / depot["sha256"][:2] / depot["sha256"]
        objet.parent.mkdir(parents=True)
        objet.write_bytes(contenu)

        bilan = archivage.traiter_disponibles(self.spool, self.archive)

        self.assertEqual(bilan["archives"], 1)
        self.assertTrue((self.archive / "dossiers" / f"{depot['numero']}.json").is_file())

    def test_echec_transitoire_remet_lenveloppe_en_attente(self):
        import archivage

        self._deposer()
        archive_invalide = self.racine / "archive-fichier"
        archive_invalide.write_text("bloque", encoding="utf-8")

        bilan = archivage.traiter_disponibles(self.spool, archive_invalide)

        self.assertEqual(bilan["echecs"], 1)
        self.assertEqual(len(list((self.spool / "attente").glob("*.json"))), 1)
        self.assertFalse(list((self.spool / "traitement").glob("*.json")))

    def test_reprise_traite_un_reliquat_avant_un_fichier_homonyme(self):
        import archivage

        depot = self._deposer(b"valide")
        attente = next((self.spool / "attente").glob("*.json"))
        traitement = self.spool / "traitement"
        traitement.mkdir(exist_ok=True)
        (traitement / attente.name).write_text("{}", encoding="utf-8")

        bilan = archivage.traiter_disponibles(self.spool, self.archive)

        self.assertEqual(bilan["rejets"], 1)
        self.assertEqual(bilan["archives"], 1)
        self.assertTrue((self.archive / "dossiers" / f"{depot['numero']}.json").exists())


class TestsHTTP(EnvironnementTemporaire):
    def setUp(self):
        super().setUp()
        import depot

        self.serveur = depot.creer_serveur("127.0.0.1", 0, self.spool, 32)
        self.fil = threading.Thread(target=self.serveur.serve_forever, daemon=True)
        self.fil.start()
        self.port = self.serveur.server_address[1]

    def tearDown(self):
        self.serveur.shutdown()
        self.serveur.server_close()
        self.fil.join(timeout=2)
        super().tearDown()

    def requete(self, methode, chemin, corps=None, entetes=None):
        connexion = http.client.HTTPConnection("127.0.0.1", self.port, timeout=3)
        connexion.request(methode, chemin, body=corps, headers=entetes or {})
        reponse = connexion.getresponse()
        donnees = reponse.read()
        connexion.close()
        return reponse.status, dict(reponse.getheaders()), donnees

    def test_sante_et_depot_binaire(self):
        statut, _, corps = self.requete("GET", "/health")
        self.assertEqual(statut, 200)
        self.assertEqual(json.loads(corps), {"etat": "disponible"})

        contenu = bytes(range(16))
        statut, entetes, corps = self.requete(
            "POST", "/pieces", contenu, {"Content-Type": "application/octet-stream"}
        )
        resultat = json.loads(corps)
        self.assertEqual(statut, 201)
        self.assertEqual(entetes["Content-Type"], "application/json; charset=utf-8")
        self.assertEqual(resultat["sha256"], hashlib.sha256(contenu).hexdigest())
        self.assertRegex(resultat["numero"], r"^P-[0-9]{8}T[0-9]{6}Z-[0-9a-f]{16}$")

    def test_corps_trop_grand_est_refuse(self):
        statut, _, corps = self.requete("POST", "/pieces", b"x" * 33)
        self.assertEqual(statut, 413)
        self.assertEqual(json.loads(corps)["erreur"], "piece_trop_volumineuse")
        self.assertFalse(list((self.spool / "attente").glob("*.json")))

    def test_routes_et_methodes_non_prevues_sont_refusees(self):
        self.assertEqual(self.requete("GET", "/pieces")[0], 405)
        self.assertEqual(self.requete("POST", "/autre", b"")[0], 404)

    def test_depots_concurrents_obtiennent_des_numeros_uniques(self):
        resultats = []
        verrou = threading.Lock()

        def envoyer(index):
            statut, _, corps = self.requete("POST", "/pieces", f"piece-{index}".encode())
            with verrou:
                resultats.append((statut, json.loads(corps)["numero"]))

        fils = [threading.Thread(target=envoyer, args=(index,)) for index in range(12)]
        for fil in fils:
            fil.start()
        for fil in fils:
            fil.join(timeout=5)

        self.assertEqual(len(resultats), 12)
        self.assertTrue(all(statut == 201 for statut, _ in resultats))
        self.assertEqual(len({numero for _, numero in resultats}), 12)
        self.assertEqual(len(list((self.spool / "attente").glob("*.json"))), 12)


class TestsCLIAnalyste(EnvironnementTemporaire):
    def setUp(self):
        super().setUp()
        import archivage
        import collecte

        contenu = b"contenu exportable\x00"
        self.contenu = contenu
        self.depot = collecte.deposer_flux(
            self.spool, [contenu], len(contenu), "application/octet-stream", 1024
        )
        archivage.traiter_disponibles(self.spool, self.archive)

    def _cli(self, *arguments):
        env = os.environ.copy()
        env["QS_ARCHIVE"] = str(self.archive)
        return subprocess.run(
            [sys.executable, str(APP / "analyst.py"), *arguments],
            capture_output=True,
            text=True,
            env=env,
            timeout=5,
        )

    def test_lister_lire_et_verifier(self):
        liste = self._cli("lister", "--json")
        self.assertEqual(liste.returncode, 0, liste.stderr)
        self.assertEqual(json.loads(liste.stdout)[0]["numero"], self.depot["numero"])

        lecture = self._cli("lire", self.depot["numero"])
        self.assertEqual(lecture.returncode, 0, lecture.stderr)
        self.assertEqual(json.loads(lecture.stdout)["sha256"], self.depot["sha256"])

        verification = self._cli("verifier", self.depot["numero"])
        self.assertEqual(verification.returncode, 0, verification.stderr)
        self.assertIn("intègre", verification.stdout)

    def test_export_sans_ecrasement(self):
        destination = self.racine / "export.bin"
        premier = self._cli("exporter", self.depot["numero"], str(destination))
        second = self._cli("exporter", self.depot["numero"], str(destination))

        self.assertEqual(premier.returncode, 0, premier.stderr)
        self.assertEqual(destination.read_bytes(), self.contenu)
        self.assertNotEqual(second.returncode, 0)


if __name__ == "__main__":
    unittest.main()

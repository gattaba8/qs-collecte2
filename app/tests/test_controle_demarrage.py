import os
import sys
import tempfile
import unittest
from pathlib import Path

APP = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(APP))

from controle_demarrage import ControleInvalide, SOURCES, verifier_installation


class ControleDemarrageTests(unittest.TestCase):
    def setUp(self):
        self.temp = tempfile.TemporaryDirectory()
        self.addCleanup(self.temp.cleanup)
        self.root = Path(self.temp.name)
        self.uid = os.getuid()
        self.gid = os.getgid()
        self.spool = self.root / "spool"
        self.archive_root = self.root / "stockage" / "qs-collecte"
        self.archive = self.archive_root / "archive"
        self.install = self.root / "installation"
        self.app = self.install / "app"

        self._mkdir(self.spool, 0o750)
        self._marker(self.spool)
        self._mkdir(self.spool / "temporaire", 0o2710)
        self._mkdir(self.spool / "attente", 0o2770)
        for name in ("traitement", "rejets"):
            self._mkdir(self.spool / name, 0o700)

        self._mkdir(self.archive_root, 0o755)
        self._marker(self.archive_root)
        self._mkdir(self.archive, 0o2750)
        for name in ("objets", "dossiers"):
            self._mkdir(self.archive / name, 0o2750)

        self._mkdir(self.install, 0o755)
        self._marker(self.install)
        self._mkdir(self.app, 0o755)
        for name in SOURCES:
            path = self.app / name
            path.write_text("# source de test\n", encoding="utf-8")
            path.chmod(0o644)

    @staticmethod
    def _mkdir(path: Path, mode: int) -> None:
        path.mkdir(parents=True, exist_ok=True)
        path.chmod(mode)

    @staticmethod
    def _marker(path: Path) -> None:
        marker = path / ".qs-collecte-managed"
        marker.write_text("# Managed by qs-collecte/install.sh\n", encoding="utf-8")
        marker.chmod(0o644)

    def verifier(self) -> None:
        verifier_installation(
            self.spool,
            self.archive,
            self.app,
            uid_depot=self.uid,
            uid_archive=self.uid,
            gid_spool=self.gid,
            gid_archive=self.gid,
            gid_analystes=self.gid,
            uid_root=self.uid,
            gid_root=self.gid,
            verifier_parents=False,
        )

    def test_arborescence_attendue_acceptee(self):
        self.verifier()

    def test_lien_symbolique_refuse(self):
        cible = self.archive / "objets"
        cible.rmdir()
        cible.symlink_to(self.root)
        with self.assertRaisesRegex(ControleInvalide, "lien symbolique interdit"):
            self.verifier()

    def test_permissions_trop_larges_refusees(self):
        (self.spool / "traitement").chmod(0o770)
        with self.assertRaisesRegex(ControleInvalide, "permissions inattendues"):
            self.verifier()

    def test_marqueur_invalide_refuse(self):
        (self.archive_root / ".qs-collecte-managed").write_text(
            "tiers\n", encoding="utf-8"
        )
        with self.assertRaisesRegex(ControleInvalide, "marqueur de gestion invalide"):
            self.verifier()

    def test_role_depot_ignore_les_archives(self):
        # Le dépôt ne peut pas traverser les archives : son contrôle ne doit pas y aller.
        (self.archive / "objets").chmod(0o700)
        verifier_installation(
            self.spool, self.archive, self.app,
            uid_depot=self.uid, uid_archive=self.uid, gid_spool=self.gid,
            gid_archive=self.gid, gid_analystes=self.gid,
            uid_root=self.uid, gid_root=self.gid, role="depot", verifier_parents=False,
        )
        with self.assertRaisesRegex(ControleInvalide, "permissions inattendues"):
            self.verifier()

    def test_source_modifiable_refusee(self):
        (self.app / "depot.py").chmod(0o664)
        with self.assertRaisesRegex(ControleInvalide, "modifiable par groupe/autres"):
            self.verifier()


if __name__ == "__main__":
    unittest.main()

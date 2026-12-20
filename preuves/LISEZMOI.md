# Preuves : index et provenance

Toutes les sorties sont réelles. Sauf mention contraire, chaque fichier commence par la commande exécutée. Toutes viennent de copies neuves de la VM Debian 13, avec ce dépôt tel qu'il est rendu.

| Dossier ou fichier | Machine | Produit par |
|---|---|---|
| `avant/00` à `11` | copie neuve, serveur livré installé selon son README | `scripts/preuves.sh avant` |
| `apres/00` à `14`, `17` | copie neuve, celle de `qs-collecte2/journal.txt` | `preuves.sh apres` (`00` à `11`), volume LUKS après redémarrage (`12`), `check.sh` (`13`, puis `14` après redémarrage), différences avec le code livré (`17`) |
| `apres/15`, `16`, `19`, `20` | même copie que `avant/`, après le cas 2 du README | scénario de sauvegarde et restauration sur 16 pièces, démonstration AIDE, garde-fou AIDE de `deploy.sh`, démarrage sans fichier clé |
| `qs-collecte2/journal.txt` | copie neuve | cas 2 du README : état livré, migration, déploiement, comptes et groupes, recette, redémarrage, recette, commandes de `qs-securite` sous `noexec`, session enregistrée, sauvegarde, perte simulée, restauration |
| `qs-collecte2/journal-cas1.txt` | autre copie neuve | cas 1 du README : serveur neuf sans état livré, volume chiffré, redémarrage, déploiement, comptes et groupes, recette, redémarrage, recette |
| `captures/` | même copie que `qs-collecte2/journal.txt` | captures d'écran du terminal (session SSH) reproduites dans le rapport : `avant-*` sur le serveur livré, `apres-*` après déploiement et redémarrage |

Dans ces fichiers, les commandes sont lancées en root, sans mot de passe. `check.sh` y reçoit donc le compte administrateur système en quatrième argument, alors que le README le laisse déduire de `sudo`.

Les preuves contiennent des noms de comptes du labo (compte d'installation, `analyste1`, `exploit1`, `secu1`) et le nom d'hôte, mais aucun secret : ni mot de passe, ni phrase ou clé LUKS, ni en-tête, ni sauvegarde.

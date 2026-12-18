import tempfile
import unittest
from pathlib import Path

import journal_jeu as j

N = '<2025-12-18T16:44:22.640Z> [Notice] <SHUDEvent_OnNotification> Added notification "'
M = '" [8] to queue. New queue size: 1, MissionId: [{m}], ObjectiveId: [{o}] [Team_CoreGameplayFeatures][Missions][Comms]'
VIDE = "00000000-0000-0000-0000-000000000000"
A = "031f1661-f3cd-41eb-ab8d-e602677cb81e"
B = "d9d98eb0-c809-4b49-8fb5-56e066d95eb1"


def notif(texte, mission=VIDE, objectif=""):
    return N + texte + M.format(m=mission, o=objectif)


def lire(lignes):
    ctx = j.Contexte()
    lecteur = j.LecteurLignes(ctx)
    for l in lignes:
        lecteur(l)
    return ctx


class Notifications(unittest.TestCase):
    def test_juridiction_toutes_formulations(self):
        for texte, attendu in [("JURIDICTION : Hurston Dynamics: ", "Hurston Dynamics"),
                               ("Entrée dans la juridiction de Hors juridiction: ", "Hors juridiction"),
                               ("EntrÉ dans la juridiction : Hurston Dynamics: ", "Hurston Dynamics"),
                               ("Entrée dans la juridiction de Rough & Ready: ", "Rough & Ready"),
                               ("Entered Hurston Dynamics Jurisdiction: ", "Hurston Dynamics")]:
            self.assertEqual(lire([notif(texte)]).juridiction, attendu, texte)

    def test_armistice(self):
        for texte, attendu in [("VOUS ENTREZ EN ZONE D'ARMISTICE - COMBAT INTERDIT: ", True),
                               ("Entrée dans la zone d'armistice - armes désactivées: ", True),
                               ("Entree en zone d'armistice - Combat interdit: ", True),
                               ("Départ de la zone d'armistice - armes activées: ", False),
                               ("VOUS QUITTEZ LA ZONE D'ARMISTICE - PRUDENCE EST MÈRE DE SÛRETÉ: ", False),
                               ("Sortie de la zone d'armistice - Soyez prudent: ", False),
                               ("Leaving Armistice Zone - Caution Advised: ", False)]:
            self.assertIs(lire([notif(texte)]).armistice, attendu, texte)
        # Une violation d'armistice n'est pas un changement de zone.
        self.assertIsNone(lire([notif("OnyxGryphon a commis Violation de l'armistice contre vous")]).armistice)

    def test_contrat_objectifs_et_fin(self):
        ctx = lire([
            notif("Contrat accepté :  Débutant - Direct PLANÉTAIRE Très petit: ", A),
            notif("Nouvel objectif : Livrez 0/9 SCU de Quartz à Port spatial de Teasa: ", A, "drop_0"),
            notif("Nouvel objectif : Livrez 4/9 SCU de Quartz à Port spatial de Teasa: ", A, "drop_0"),
        ])
        c = ctx.contrat()
        self.assertEqual(c["titre"], "Débutant - Direct PLANÉTAIRE Très petit")
        self.assertEqual(c["objectif"], "Livrez 4/9 SCU de Quartz à Port spatial de Teasa")
        j.LecteurLignes(ctx)(notif("Objectif terminé : Livrez 9/9 SCU: ", A, "drop_0"))
        self.assertIsNone(ctx.contrat()["objectif"])
        j.LecteurLignes(ctx)(notif("CONTRAT TERMINÉ : Débutant - Direct PLANÉTAIRE Très petit: ", A))
        self.assertIsNone(ctx.contrat())

    def test_titre_avec_deux_points_et_balises(self):
        ctx = lire([notif("Nouvelle mission :  Mois Découverte RSI: Niv. jaune - Soutien au vaisseau <EM4>146 exp.</EM4>: ", A)])
        self.assertEqual(ctx.contrat()["titre"], "Mois Découverte RSI: Niv. jaune - Soutien au vaisseau 146 exp.")

    def test_fin_par_endmission_et_contrat_le_plus_recent(self):
        ctx = lire([notif("Contrat accepté : Premier: ", A), notif("Contrat accepté : Second: ", B)])
        self.assertEqual(ctx.contrat()["titre"], "Second")
        lire_aussi = j.LecteurLignes(ctx)
        lire_aussi("<2025-12-03T17:00:56.227Z> [Notice] <EndMission> Ending mission for player. "
                   f"MissionId[{B}] Player[x] PlayerId[1] CompletionType[Abandon] Reason[Player left]")
        self.assertEqual(ctx.contrat()["titre"], "Premier")

    def test_notification_sur_deux_lignes(self):
        ctx = lire([notif("Contrat accepté : Recyclage: ", A),
                    notif("Nouvel objectif : Aller à HUR-L2: ", A, "o1"),
                    N + "Objectif terminé : Localisation : HUR-L2 Faithful Dream Station",
                    '<2025-12-19T19:06:10.861Z> : " [114] to queue. New queue size: 1, '
                    f'MissionId: [{A}], ObjectiveId: [o1] [Team_CoreGameplayFeatures]',
                    '<2025-12-19T19:06:10.861Z>    "Objectif terminé : Localisation : HUR-L2 Faithful Dream Station'])
        self.assertIsNone(ctx.contrat()["objectif"])
        self.assertEqual(ctx.contrat()["titre"], "Recyclage")

    def test_crime_regroupe(self):
        ctx = lire([notif("Crime Commis : Agression: "), notif("NIVEAU DE CRIMESTAT AUGMENTÉ: ")])
        self.assertEqual(ctx.evenements, ["crime"])

    def test_retour_au_menu_efface(self):
        ctx = lire([notif("JURIDICTION : UEE: "), notif("Contrat accepté : X: ", A),
                    '<t> establisher="Game" gamerules="SC_Default" x', '<t> establisher="Game" gamerules="SC_Frontend" x'])
        self.assertIsNone(ctx.juridiction)
        self.assertIsNone(ctx.contrat())


class Blessures(unittest.TestCase):
    def test_formulations_reelles(self):
        cas = {
            "Blessure mineure détectée - Bras gauche - Traitement de niveau 3 requis: ": ("bras_g", "mineure", 3),
            "BLESSURE MINEURE DÉTECTÉE - TÊTE - TRAITEMENT DE NIVEAU 3 REQUIS: ": ("tete", "mineure", 3),
            "Blessure modérée détectée - Bras gauche - Traitement de niveau 2 requis: ": ("bras_g", "modérée", 2),
            "Blessure grave détectée - Jambe droite - Traitement de niveau 1 requis: ": ("jambe_d", "grave", 1),
            "Blessure LÉgÈre DÉtectÉe - Bras gauche - Traitement Niv. 3 requis: ": ("bras_g", "mineure", 3),
            "Minor Injury Detected - Left Leg - Tier 3 Treatment Required: ": ("jambe_g", "mineure", 3),
        }
        for texte, (zone, gravite, niveau) in cas.items():
            ctx = lire([notif(texte)])
            b = ctx.liste_blessures()[0]
            self.assertEqual((b["zone"], b["gravite"], b["niveau"]), (zone, gravite, niveau), texte)

    def test_pas_une_blessure(self):
        ctx = lire([notif("Crime Commis : Blessures corporelles graves: "),
                    notif("Warwyse a commis Blessures corporelles graves contre vous: ")])
        self.assertIsNone(ctx.liste_blessures())

    def test_aggravation_tri_et_annonce(self):
        ctx = lire([notif("Blessure mineure détectée - Torse - Traitement de niveau 3 requis: "),
                    notif("Blessure mineure détectée - Bras gauche - Traitement de niveau 3 requis: "),
                    notif("Blessure modérée détectée - Bras gauche - Traitement de niveau 2 requis: ")])
        self.assertEqual([(b["zone"], b["niveau"]) for b in ctx.liste_blessures()], [("bras_g", 2), ("torse", 3)])
        self.assertEqual([e[0] for e in ctx.evenements], ["blessure"] * 3)

    def test_lit_medical_et_menu_soignent(self):
        ctx = lire([notif("Blessure grave détectée - Torse - Traitement de niveau 1 requis: "),
                    notif("LIT MÉDICAL: Le lit a restauré votre santé et réinitialisé votre BDL. Utilisez l'onglet Traitement pour soigner les blessures (selon le niveau)")])
        self.assertIsNone(ctx.liste_blessures())
        ctx = lire([notif("Blessure grave détectée - Torse - Traitement de niveau 1 requis: "),
                    '<t> establisher="Game" gamerules="SC_Frontend" x'])
        self.assertIsNone(ctx.liste_blessures())

    def test_mort_efface(self):
        ctx = lire([notif("Blessure grave détectée - Torse - Traitement de niveau 1 requis: "),
                    "<2025-12-01T17:30:32.550Z> [Notice] <[ActorState] Dead> [ACTOR STATE][CSCActorControlStateDead::PrePhysicsUpdate] Actor 'x' [1] ejected from zone"])
        self.assertIsNone(ctx.liste_blessures())

    def test_conseil_lit_medical_ne_soigne_pas(self):
        ctx = lire([notif("Blessure grave détectée - Torse - Traitement de niveau 1 requis: "),
                    notif("DISPOSITIF MÉDICAL: Appliquer des médicaments pour atténuer les symptômes de la blessure")])
        self.assertEqual(len(ctx.liste_blessures()), 1)


class Fichier(unittest.TestCase):
    def test_suivi_du_log_et_amorce_silencieuse(self):
        with tempfile.TemporaryDirectory() as d:
            log = Path(d) / "Game.log"
            log.write_text(notif("JURIDICTION : ArcCorp: ") + "\n" + notif("Crime commis : Vol: ") + "\n", encoding="utf-8")
            jj = j.JournalJeu(lambda: d)
            jj.tour()
            self.assertEqual(jj.etat()["juridiction"], "ArcCorp")
            self.assertEqual(jj.evenements(), [])  # l'amorce n'annonce pas les vieux crimes
            with open(log, "a", encoding="utf-8") as f:
                f.write(notif("VOUS ENTREZ EN ZONE D'ARMISTICE - COMBAT INTERDIT: ") + "\n" + notif("CRIMESTAT: Vous avez gagné un niveau") + "\n")
            jj.tour()
            self.assertIs(jj.etat()["armistice"], True)
            self.assertEqual(jj.evenements(), ["crime"])
            self.assertEqual(jj.evenements(), [])
            # Nouveau lancement du jeu : fichier recréé, plus court.
            log.write_text(notif("JURIDICTION : UEE: ") + "\n", encoding="utf-8")
            jj.tour()
            self.assertEqual(jj.etat()["juridiction"], "UEE")
            self.assertIsNone(jj.etat()["armistice"])

    def test_completer_ne_remplace_pas_la_telemetrie(self):
        journal = {"juridiction": "UEE", "armistice": True, "contrat": {"titre": "X"}}
        r = j.completer({"perso": {"juridiction": "Hurston Dynamics", "armistice": None, "contrat": None}}, journal)
        self.assertEqual(r["perso"], {"juridiction": "Hurston Dynamics", "armistice": True, "contrat": {"titre": "X"}})
        self.assertEqual(j.completer({"perso": None}, journal), {"perso": None})


if __name__ == "__main__":
    unittest.main()

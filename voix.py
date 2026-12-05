"""Module vocal : voix Windows et voix en ligne, effets audio et lecture sans blocage.

Le texte annonce avec une voix en ligne est envoye a un service Microsoft via edge-tts.
Les voix Windows restent entierement locales.
"""
import asyncio
import hashlib
import shutil
import ssl
import tempfile
import threading
import wave
import winsound
from pathlib import Path

import numpy as np

from moteur import Aide

try:
    import aiohttp
    import edge_tts
except ImportError:
    edge_tts = None

DELAI_EN_LIGNE_S = 10
VOIX_EN_LIGNE = [
    ("fr-FR-DeniseNeural", "Denise", "fr-FR", "femme"),
    ("fr-FR-EloiseNeural", "Eloise", "fr-FR", "femme"),
    ("fr-FR-VivienneMultilingualNeural", "Vivienne", "fr-FR", "femme"),
    ("fr-CA-SylvieNeural", "Sylvie", "fr-CA", "femme"),
    ("fr-BE-CharlineNeural", "Charline", "fr-BE", "femme"),
    ("fr-CH-ArianeNeural", "Ariane", "fr-CH", "femme"),
    ("en-US-AvaMultilingualNeural", "Ava", "multilingue", "femme"),
    ("en-US-EmmaMultilingualNeural", "Emma", "multilingue", "femme"),
    ("de-DE-SeraphinaMultilingualNeural", "Seraphina", "multilingue", "femme"),
    ("fr-FR-HenriNeural", "Henri", "fr-FR", "homme"),
    ("fr-FR-RemyMultilingualNeural", "Rémy", "fr-FR", "homme"),
    ("en-US-BrianMultilingualNeural", "Brian", "multilingue", "homme"),
    ("en-GB-RyanNeural", "Ryan", "en-GB, lit mal le français", "homme"),
]
EFFETS = {"aucun": "Aucun", "ia": "IA de bord", "radio": "Radio de cockpit"}
PREREGLAGE_JARVIS = {"voix": "edge:fr-FR-HenriNeural", "vitesse": 95, "hauteur": -8, "effet": "ia"}


def lire_wav(chemin):
    with wave.open(str(chemin), "rb") as f:
        taux, canaux, largeur = f.getframerate(), f.getnchannels(), f.getsampwidth()
        brut = f.readframes(f.getnframes())
    if largeur == 2:
        signal = np.frombuffer(brut, dtype="<i2").astype(np.float64) / 32768
    elif largeur == 4:
        signal = np.frombuffer(brut, dtype="<i4").astype(np.float64) / 2147483648
    elif largeur == 1:
        signal = (np.frombuffer(brut, dtype=np.uint8).astype(np.float64) - 128) / 128
    else:
        raise ValueError(f"Format audio non géré : {largeur * 8} bits")
    if canaux > 1:
        signal = signal.reshape(-1, canaux).mean(axis=1)
    return signal, taux


def ecrire_wav(chemin, signal, taux):
    donnees = (np.clip(signal, -1, 1) * 32767).astype("<i2").tobytes()
    with wave.open(str(chemin), "wb") as f:
        f.setnchannels(1)
        f.setsampwidth(2)
        f.setframerate(taux)
        f.writeframes(donnees)


def retard(signal, taux, ms):
    n = int(taux * ms / 1000)
    return np.concatenate((np.zeros(n), signal))[: len(signal)]


def passe_bande(signal, taux, bas, haut):
    spectre = np.fft.rfft(signal)
    frequences = np.fft.rfftfreq(len(signal), 1 / taux)
    spectre[(frequences < bas) | (frequences > haut)] = 0
    return np.fft.irfft(spectre, len(signal))


def appliquer_effet(signal, taux, effet):
    """Effet « ia » : voix doublee, legerement metallique, avec un petit echo de vaisseau."""
    if effet == "aucun" or len(signal) == 0:
        return signal
    # Laisse de la place a la fin pour que l'echo ne soit pas coupe.
    signal = np.concatenate((signal, np.zeros(int(taux * 0.25))))
    if effet == "radio":
        filtre = passe_bande(signal, taux, 350, 3200)
        return np.tanh(filtre * 3) * 0.8
    voix = passe_bande(signal, taux, 90, 9000)
    sortie = voix + 0.28 * retard(voix, taux, 7) + 0.18 * retard(voix, taux, 17)
    for ms, gain in ((45, 0.14), (85, 0.09), (140, 0.05)):
        sortie = sortie + gain * retard(voix, taux, ms)
    return sortie / max(1.0, np.abs(sortie).max() / 0.95)


class Voix:
    def __init__(self, muet=False):
        self.muet = muet
        self.aide = Aide()
        self.dossier = Path(tempfile.mkdtemp(prefix="scan_sc_voix_"))
        self.verrou = threading.Lock()
        self.signaler = lambda texte: None

    def lister(self):
        voix = [{**v, "groupe": "Windows", "genre": ""} for v in self.aide.appel(cmd="voix")["voix"]]
        if edge_tts:
            voix += [
                {"id": f"edge:{i}", "nom": nom, "langue": langue, "hauteur": True, "groupe": "en ligne", "genre": genre}
                for i, nom, langue, genre in VOIX_EN_LIGNE
            ]
        return voix

    def synthese_en_ligne(self, texte, voix, vitesse, hauteur, chemin):
        async def produire():
            # Le certificat reste verifie, mais avec les autorites de Windows au lieu de celles
            # embarquees par edge-tts : un antivirus qui inspecte le HTTPS y ajoute la sienne.
            connecteur = aiohttp.TCPConnector(ssl=ssl.create_default_context())
            communication = edge_tts.Communicate(
                texte, voix, rate=f"{vitesse - 100:+d}%", pitch=f"{hauteur:+d}Hz", connector=connecteur,
            )
            try:
                await asyncio.wait_for(communication.save(str(chemin)), DELAI_EN_LIGNE_S)
            finally:
                await connecteur.close()

        asyncio.run(produire())

    def synthese(self, texte, r):
        """Rend le chemin d'un wav mis en cache pour ce texte et ces reglages."""
        vitesse, hauteur = int(r["vitesse"]), int(r["hauteur"])
        cle = hashlib.sha1(repr((texte, r["voix"], vitesse, hauteur)).encode()).hexdigest()
        wav = self.dossier / f"{cle}.wav"
        if wav.exists():
            return wav
        if r["voix"].startswith("edge:"):
            mp3 = self.dossier / f"{cle}.mp3"
            self.synthese_en_ligne(texte, r["voix"][5:], vitesse, hauteur, mp3)
            # Le mp3 reste verrouille par le convertisseur : il part avec le dossier a la fermeture.
            self.aide.appel(cmd="convertir", source=str(mp3), cible=str(wav))
        else:
            self.aide.appel(cmd="synth", texte=texte, voix=r["voix"], vitesse=vitesse, hauteur=hauteur, fichier=str(wav))
        return wav

    def preparer(self, texte, r):
        """Rend le wav final, avec effet et volume, en revenant a une voix Windows si le reseau manque."""
        try:
            source = self.synthese(texte, r)
        except Exception as erreur:
            if not r["voix"].startswith("edge:"):
                raise
            self.signaler(f"Voix en ligne indisponible, voix Windows utilisée ({erreur})")
            source = self.synthese(texte, {**r, "voix": "onecore:Microsoft Hortense"})
        effet = r.get("effet", "aucun")
        final = self.dossier / f"{source.stem}_{effet}_{int(r['volume'])}.wav"
        if not final.exists():
            signal, taux = lire_wav(source)
            ecrire_wav(final, appliquer_effet(signal, taux, effet) * (r["volume"] / 100), taux)
        return final

    def dire(self, texte, r):
        if r["muet"]:
            return
        with self.verrou:
            final = self.preparer(texte, r)
            if not self.muet:
                winsound.PlaySound(str(final), winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)

    def stop(self):
        winsound.PlaySound(None, winsound.SND_PURGE)

    def fermer(self):
        self.stop()
        self.aide.fermer()
        shutil.rmtree(self.dossier, ignore_errors=True)

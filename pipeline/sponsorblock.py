"""
Intégration SponsorBlock API.
Récupère les segments commerciaux et trimme les clips pour garantir
zéro contenu sponsor/selfpromo/interaction.

Logique de trim :
  - Overlap en début de clip -> on avance le start
  - Overlap en fin de clip   -> on recule le end
  - Overlap au milieu        -> on garde la plus grande portion propre
  - Clip trop court après trim (<MIN_CLEAN_DURATION) -> rejeté
"""
import urllib.request
import urllib.parse
import json

SPONSORBLOCK_API = "https://sponsor.ajay.app/api/skipSegments"

# Catégories à exclure complètement (0% tolérance)
# intro intentionnellement absente : peut contenir du contenu intéressant
BLOCKED_CATEGORIES = [
    "sponsor",       # pub payée
    "selfpromo",     # autopromo (merch, Patreon, etc.)
    "interaction",   # "likez et abonnez-vous"
    "outro",         # fin de vidéo
]

MIN_CLEAN_DURATION = 12   # durée minimale après trim pour garder le clip (secondes)


def get_blocked_segments(video_id: str) -> list[dict]:
    """
    Retourne les segments bloqués pour une vidéo YouTube.
    Retourne [] si la vidéo n'a aucun segment référencé ou si l'API est down.
    """
    params = urllib.parse.urlencode(
        [("videoID", video_id)] + [("category", c) for c in BLOCKED_CATEGORIES]
    )
    url = f"{SPONSORBLOCK_API}?{params}"

    for attempt in range(3):
        try:
            req = urllib.request.Request(url, headers={"User-Agent": "TikToss/1.0"})
            with urllib.request.urlopen(req, timeout=15) as resp:
                data = json.loads(resp.read())
                return [
                    {"start": s["segment"][0], "end": s["segment"][1], "category": s["category"]}
                    for s in data
                ]
        except urllib.error.HTTPError as e:
            if e.code == 404:
                return []
            print(f"  [SponsorBlock] HTTP {e.code}, tentative {attempt+1}/3")
        except Exception as e:
            print(f"  [SponsorBlock] Erreur ({e}), tentative {attempt+1}/3")
    print("  [SponsorBlock] API inaccessible, clips non filtrés")
    return []


def _trim_peak(peak: dict, blocked: list[dict]) -> dict | None:
    """
    Trimme un pic pour exclure tout chevauchement avec les segments bloqués.
    Retourne le pic trimé, ou None si le résultat est trop court.

    Stratégie :
    1. Construit la liste des intervalles "propres" dans le pic
    2. Garde le plus long intervalle propre
    3. Rejette si < MIN_CLEAN_DURATION
    """
    start = peak["start"]
    end = peak["end"]

    # Collecte les segments bloqués qui chevauchent ce pic
    overlapping = [
        s for s in blocked
        if s["start"] < end and s["end"] > start
    ]

    if not overlapping:
        return peak

    # Construit les "zones propres" en découpant le pic autour des segments bloqués
    # Trie les segments par début
    overlapping.sort(key=lambda s: s["start"])

    clean_zones = []
    cursor = start

    for seg in overlapping:
        seg_s = max(seg["start"], start)
        seg_e = min(seg["end"], end)

        if cursor < seg_s:
            clean_zones.append((cursor, seg_s))
        cursor = max(cursor, seg_e)

    if cursor < end:
        clean_zones.append((cursor, end))

    if not clean_zones:
        print(f"  [SponsorBlock] {start:.0f}s->{end:.0f}s rejeté (100% bloqué)")
        return None

    # Garde la plus longue zone propre
    best = max(clean_zones, key=lambda z: z[1] - z[0])
    clean_dur = best[1] - best[0]

    if clean_dur < MIN_CLEAN_DURATION:
        print(f"  [SponsorBlock] {start:.0f}s->{end:.0f}s rejeté "
              f"(zone propre trop courte : {clean_dur:.1f}s)")
        return None

    trimmed = {**peak, "start": best[0], "end": best[1]}

    if trimmed["start"] != start or trimmed["end"] != end:
        cats = ", ".join({s["category"] for s in overlapping})
        print(f"  [SponsorBlock] {start:.0f}s->{end:.0f}s trimé en "
              f"{best[0]:.0f}s->{best[1]:.0f}s (exclu: {cats})")

    return trimmed


def filter_peaks(peaks: list[dict], blocked: list[dict]) -> list[dict]:
    """
    Trimme chaque pic pour garantir zéro contenu bloqué.
    Rejette les clips trop courts après trim.
    """
    if not blocked:
        return peaks

    clean = []
    for peak in peaks:
        result = _trim_peak(peak, blocked)
        if result is not None:
            clean.append(result)

    return clean

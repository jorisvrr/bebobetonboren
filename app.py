"""
BEBO Betonboren & Zagen - Flask website
----------------------------------------
Een moderne, lead-genererende site met een offerte-aanvraag als kern.

Belangrijk voor deployment (Railway):
- Start command: `gunicorn app:app`  (staat ook in Procfile)
- De PORT wordt door Railway via de omgevingsvariabele PORT aangeleverd.
- Offerteaanvragen gaan via Resend naar QUOTE_EMAIL_TO (zie offerte_mail.py en
  .env.example). De bezoeker ziet pas "bedankt" als Resend de mail heeft
  aangenomen; anders een foutmelding, met behoud van de ingevulde gegevens.
"""

import os
import re
import json
import time
import uuid
import hashlib
import hmac
import logging
import mimetypes
import smtplib
import datetime
from email.message import EmailMessage
from pathlib import Path

from flask import (
    Flask,
    render_template,
    request,
    redirect,
    url_for,
    session,
    jsonify,
    send_from_directory,
    Response,
)

from itsdangerous import BadSignature, URLSafeTimedSerializer

import offerte_mail

app = Flask(__name__)
logging.basicConfig(level=logging.INFO)


def _geheim():
    """SECRET_KEY, of anders een sleutel die van de Resend-sleutel is afgeleid.

    Zo staat er in productie nooit een sleutel die in de openbare code te lezen is.
    """
    eigen = os.environ.get("SECRET_KEY", "").strip()
    resend = os.environ.get("RESEND_API_KEY", "").strip()
    if not eigen and resend:
        return hmac.new(resend.encode(), b"bebo-website-sessie", hashlib.sha256).hexdigest()
    return eigen or "alleen-lokaal"


app.secret_key = _geheim()
app.config.update(
    SESSION_COOKIE_SAMESITE="Lax",
    SESSION_COOKIE_SECURE=bool(os.environ.get("VERCEL")),
)

# Python 3.12 (Vercel) kent .webp niet in zijn standaardlijst; zonder deze regel
# gaan de projectfoto's de deur uit als "application/octet-stream".
mimetypes.add_type("image/webp", ".webp")


@app.after_request
def cache_projectfotos(resp):
    """Projectfoto's mogen in de browser en bij Vercel bewaard blijven.

    Alleen voor static/img/projecten/: die bestanden veranderen zelden. CSS en
    JavaScript houden bewust de standaard (altijd even navragen), zodat een
    nieuwe versie van de site direct zichtbaar is.
    """
    if request.path.startswith("/static/img/projecten/") and resp.status_code == 200:
        resp.headers["Cache-Control"] = "public, max-age=86400, s-maxage=604800"
    return resp

# Canonieke site-URL voor SEO (canonical, Open Graph, sitemap). Zet in productie
# de env var SITE_URL op je eigen domein, bijv. https://www.bebobetonboren.nl
SITE_URL = os.environ.get("SITE_URL", "https://bebobetonboren.nl").rstrip("/")

# Lettertype-preview voor de klant (nog niet definitief gekozen).
#   "titillium" = Titillium Web uit de BEBO-stijlguide
#   ""/"off"    = het oorspronkelijke lettertype (Bricolage Grotesque / Inter / Space Mono)
# Terugzetten kan hier, of zonder code via de env var FONT_PREVIEW=off.
FONT_PREVIEW = os.environ.get("FONT_PREVIEW", "titillium").strip().lower()
if FONT_PREVIEW in ("0", "off", "uit", "none", "false"):
    FONT_PREVIEW = ""


@app.context_processor
def inject_seo_globals():
    # diensten: ook de footer leest uit deze ene lijst (zelfde namen en volgorde).
    return {"site_url": SITE_URL, "diensten": DIENSTEN, "font_preview": FONT_PREVIEW}

DATA_DIR = Path(__file__).parent / "data"
DATA_DIR.mkdir(exist_ok=True)
INTAKE_FILE = DATA_DIR / "intake.jsonl"

# Diensten die als chips in het offerteformulier verschijnen en die
# de servicekaarten voeden. Eén bron, zodat alles consistent blijft.
DIENSTEN = [
    {
        "id": "betonboren",
        "index": "01",
        "titel": "Betonboren",
        "spec": "Ø 12-900 mm",
        "tekst": "Diamantboren met precisie. Droog en stofarm waar gebruik "
        "van water geen optie is.",
    },
    {
        "id": "wandzagen",
        "index": "02",
        "titel": "Wandzagen",
        "spec": "sparingen",
        "tekst": "Deur- en raamsparingen en complete doorbraken in wanden van beton "
        "en steen – vakkundig ingezaagd met een strak resultaat en minimale overlast.",
    },
    {
        "id": "vloerzagen",
        "index": "03",
        "titel": "Vloerzagen",
        "spec": "sparingen",
        "tekst": "Trapgaten, liftsparingen, kruipluiken, leidingsleuven, dilatatievoegen "
        "– vakkundig ingezaagd met een strak resultaat en minimale overlast.",
    },
    {
        "id": "sleuven-frezen",
        "index": "04",
        "titel": "Sleuven frezen",
        "spec": "droog of nat",
        "tekst": "Leiding- en kabelsleuven in ruwbouw, nieuwbouw of bewoonde situaties "
        "– vakkundig gefreesd, uitgebroken en opgeruimd.",
    },
    {
        "id": "sloopwerk",
        "index": "05",
        "titel": "Precisiesloop",
        "spec": "incl. puinafvoer",
        "tekst": "Gericht verwijderen van vloeren, wanden en tegelwerk. We zagen "
        "het werk los, breken het uit en voeren het puin af.",
    },
    {
        "id": "ankers",
        "index": "06",
        "titel": "Ankers & verlijmen",
        "spec": "Hilti HIT-systeem",
        "tekst": "Chemisch verankeren van stekken en ankers met hoogwaardige "
        "Hilti-producten voor een sterke, duurzame hechting.",
    },
]
DIENST_IDS = {d["id"] for d in DIENSTEN}
DIENST_LABELS = {d["id"]: d["titel"] for d in DIENSTEN}

BEDRIJF = {
    "naam": "BEBO Betonboren & Zagen",
    "straat": "Industrieweg 69-156",
    "postcode_plaats": "2651 BC Berkel en Rodenrijs",
    "email": "info@bebobetonboren.nl",
    "tel": "010-3220232",
    "tel_link": "+31103220232",
    "kvk": "59493038",
    "btw": "NL853524464B02",
}

# Voor wie: doelgroepen met de door de klant goedgekeurde teksten (intake 13-10-2026).
SECTOREN = [
    {"titel": "Aannemers", "tekst": "Samenwerken aan een strakke planning. Zo kan de volgende ploeg direct aan de slag."},
    {"titel": "Installateurs", "tekst": "Kernboringen, sparingen of sleuven voor iedere technische installatie."},
    {"titel": "Vastgoed & beheer", "tekst": "Nette uitvoering in bewoonde en verhuurde panden, met minimale overlast."},
    {"titel": "Zorginstellingen", "tekst": "Stofarm werken met minimale overlast, ook in bewoonde situaties."},
    {"titel": "Particulieren", "tekst": "Van een enkele doorvoer tot een compleet trapgat, netjes opgeleverd."},
]

# Reviews: LEEG laten tot je ECHTE content hebt. De sectie rendert alleen als de
# lijst gevuld is, dus er gaat nooit iets verzonnen live.
# Voorbeeldstructuur:
#   REVIEWS = [{"tekst": "Strak werk, netjes achtergelaten.", "naam": "J. de Vries",
#               "rol": "aannemer, Rotterdam", "ster": 5}]
REVIEWS = []
# Aggregaat-score, bijv. {"score": "4.9", "aantal": "27", "bron": "Google"}. None = verbergen.
REVIEW_RATING = None

# ---------------------------------------------------------------------------
# PROJECTEN - één bron voor de homepage (uitgelicht project) en /projecten.
# Titels, categorieën en teksten zijn letterlijk van de klant (inzendingen
# BEBO-20261013-1405-5ZKN, -1422-5Z0T, -1535-F4WN en BEBO-20261015-1438-E0BZ;
# categorieën en teksten bijgewerkt volgens de klant op 16-11-2026; Partou 17-11-2026).
# Niets bijverzinnen.
#
# Volgorde: precies de volgorde van deze lijst, door de klant vastgesteld
# (15-10-2026). Niet sorteren.
#
# Foto's
#   Origineel:  bronmateriaal/projectfotos/<id>/<nr>.jpg   (niet aanpassen)
#               <nr> volgt de nummering van de klant (Tr01.jpg -> 01.jpg).
#   Website:    static/img/projecten/<id>/<nr>-<code>-640|960|1280|groot.webp
#   De webversies maak je met:  python tools/projectfotos.py
#   "fotos":       (nr, alt) in de volgorde van de klant; alt beschrijft wat er
#                  te zien is, zonder iets toe te voegen dat we niet weten.
#                  Deze volgorde geldt overal: cover, fotoraster, vergroting, teller.
#   "cover":       (optioneel) nr van een andere foto als hoofdbeeld; zonder
#                  "cover" is de eerste foto (01) het hoofdbeeld.
#   "cover_focus": welk deel van de foto in het liggende coverkader valt
#                  (CSS object-position, "horizontaal verticaal"). In de
#                  fotoweergave staat altijd de hele foto.
#   Een project zonder foto's krijgt automatisch het tijdelijke beeldvlak.
#
# "uitgelicht": True bij precies één project; dat staat op de homepage.
# "categorie" mag leeg zijn; dan wordt er geen categorielabel getoond.
# ---------------------------------------------------------------------------
PROJECTEN = [
    {
        "id": "vmbo-trias",
        "titel": "VMBO Trias",
        "categorie": "Verduurzamingsproject.",
        "tekst": [
            "Boren van nieuwe doorvoeren en sparingen voor de nieuwe klimaatinstallatie.",
        ],
        "cover_focus": "50% 50%",
        "fotos": [
            ("01", "Boorstelling op een rolsteiger met afscherming in de hal, naast de trap"),
            ("02", "Twee kernboringen in een betonbalk, daaronder afdekfolie"),
            ("03", "Twee geboorde sparingen in de betonwand boven een deurkozijn"),
            ("04", "Hal met een rij geboorde doorvoeren in de betonwand boven de deuren"),
            ("05", "Betonwand boven een deur met geboorde ronde doorvoeren en een rechthoekige sparing"),
            ("06", "Rechthoekige sparing en ronde doorvoer in de betonwand boven een deur"),
            ("07", "Kernboormachine op een boorstatief tegen de betonwand, boven de afgeschermde steiger"),
            ("08", "Vier kernboringen in de betonvloer van een gang"),
        ],
        "uitgelicht": False,
    },
    {
        "id": "obs-de-vogelenzang",
        "titel": "Openbare basisschool De Vogelenzang",
        "categorie": "Verduurzamingsproject.",
        "tekst": [
            "Doorvoeren geboord voor de nieuwe klimaatinstallatie.",
        ],
        "cover_focus": "50% 50%",
        "fotos": [
            ("01", "Twee paar geboorde doorvoeren in de bakstenen gevel"),
            ("02", "Lokaal met twee geboorde doorvoeren in de bakstenen wand"),
            ("03", "Twee ronde doorvoeren in een bakstenen binnenwand"),
            ("04", "Medewerker boort met een kernboormachine een doorvoer in de bakstenen wand"),
            ("05", "Gevel van de school met twee paar geboorde doorvoeren"),
            ("06", "Gevel met aan weerszijden van de regenpijp twee geboorde doorvoeren"),
            ("07", "Twee geboorde doorvoeren in de bakstenen gevel van dichtbij"),
            ("08", "Entree van de school met twee doorvoeren in de gevel ernaast"),
            ("09", "Twee doorvoeren in de buitengevel, gezien vanuit de tuin"),
        ],
        "uitgelicht": True,
    },
    {
        "id": "rwzi-heinenoord",
        "titel": "Rioolwaterzuiveringsinstallatie Heinenoord",
        "categorie": "Renovatie pompinstallatie.",
        "tekst": [
            "Nieuwe doorvoeren geboord tijdens de renovatie van de rioolwaterzuiveringsinstallatie.",
        ],
        "cover_focus": "50% 50%",
        "fotos": [
            # 10-11-2026: op verzoek van de klant 02 vóór 01 (02 is nu de cover).
            # Alleen de volgorde hier is omgedraaid; de bestanden houden hun nummer.
            ("02", "Pompruimte met de grote leidingen en afsluiters, met een steiger ernaast"),
            ("01", "Medewerker op de rolsteiger bij de leidingen in de pompruimte"),
            ("03", "Pompruimte met een rolsteiger naast de leidingen en afsluiters"),
            ("04", "Pompinstallatie achter de glazen gevel, met rolsteigers en een bouwstofzuiger"),
            ("05", "Zicht door een geboorde doorvoer op een leidingflens"),
            ("06", "Gevel van de pompruimte met opengegraven grond en gereedschap ervoor"),
            ("07", "Kernboorstatief en gereedschap bij de gevel, naast de opengegraven grond"),
        ],
        "uitgelicht": False,
    },
    {
        "id": "vve-dedemsvaartweg-den-haag",
        "titel": "VvE Dedemsvaartweg Den Haag",
        "categorie": "Renovatie rookgaskanalen.",
        "tekst": [
            "Zagen van sparingen voor bereikbaarheid van de bestaande rookgaskanalen.",
            "Werkzaamheden zijn uitgevoerd door toepassing van droogtechniek met behulp van bronafzuiging en een aparte luchtreiniger om stofoverlast tot een minimum te beperken.",
        ],
        "cover_focus": "50% 61%",
        "fotos": [
            ("01", "Gezaagde sparing in een wand met daarachter de rookgaskanalen"),
            ("02", "Het appartementengebouw gezien vanaf de parkeerplaats"),
            ("03", "Gezaagde sparing in de wand van een hal, met zicht op de kanalen in de schacht"),
            ("04", "Gezaagde sparing in een wand met zicht op de kanalen in de schacht"),
            ("05", "Zicht in de schacht met de rookgaskanalen"),
        ],
        "uitgelicht": False,
    },
    {
        "id": "monumentaal-gebouw-schiedam",
        "titel": "Monumentaal gebouw Schiedam",
        "categorie": "Voorbereiding elektra en bouwkundige aanpassingen.",
        "tekst": [
            "Boren van dozen en frezen van sleuven ter voorbereiding van de nieuwe elektra installatie.",
            "Inzagen van een nieuwe deuropening.",
        ],
        "cover_focus": "50% 50%",
        # De inzending noemt 6 foto's; 01-05 kwamen eerst, 06 (D06.webp) op 10-11-2026.
        "fotos": [
            ("01", "Hal met gefreesde leidingsleuven en geboorde dozen in de wanden"),
            ("02", "Twee verticale sleuven met een geboorde doos in een gestucte wand"),
            ("03", "Twee gefreesde sleuven in een gestucte wand, van dichtbij"),
            ("04", "Verticale sleuf en geboorde dozen naast een boogdeur op de overloop"),
            ("05", "Nieuw ingezaagde deuropening met stalen latei"),
            ("06", "Het monumentale pand van buiten, gezien vanaf de straat"),
        ],
        "uitgelicht": False,
    },
    {
        "id": "kinderopvang-partou",
        "titel": "Kinderopvang Partou",
        "categorie": "Verduurzamingsproject.",
        "tekst": [
            "Doorvoeren geboord voor de nieuwe klimaatinstallatie.",
        ],
        "cover_focus": "50% 50%",
        # 02: strook met kinderfoto's onherkenbaar gemaakt (tools/projectfotos.py)
        "fotos": [
            ("01", "Vier geboorde doorvoeren in de bakstenen gevel aan het dakterras"),
            ("02", "Groepsruimte met twee paar doorvoeren in de wand, van bovenaf gezien"),
            ("03", "Speelruimte met twee geboorde doorvoeren in de wand naast het raam, met afzuigapparatuur ervoor"),
            ("04", "Twee doorvoeren in een wandpaneel tussen de ramen, met stofzuiger en luchtreiniger op de vloer"),
            ("05", "Twee doorvoeren in de wand, afgeplakt met folie en tape"),
            ("06", "Buitengevel aan het speelplein met aan weerszijden geboorde doorvoeren"),
            ("07", "Twee geboorde doorvoeren in de bakstenen buitengevel"),
            ("08", "Witte wand met twee geboorde doorvoeren boven een radiator"),
            ("09", "Twee geboorde doorvoeren in een witte wand, van dichterbij"),
            ("10", "Wit geperforeerd wandtoestel naast de buitendeur"),
        ],
        "uitgelicht": False,
    },
    {
        "id": "innocent-drinks",
        "titel": "Innocent drinks",
        "categorie": "Uitbreiding technische installaties",
        "tekst": [
            "Doorvoeren geboord voor uitbreiding van de technische installaties.",
        ],
        "cover_focus": "50% 50%",
        "fotos": [
            ("01", "Geboorde doorvoer in de wand boven het leidingwerk"),
            ("02", "Technische ruimte met leidingwerk en een geboorde doorvoer in de wand"),
            ("03", "Het bedrijfspand gezien vanaf de parkeerplaats"),
            ("04", "Afgetekende boorpunten op een wandpaneel, met een laserlijn"),
            ("05", "Vier geboorde doorvoeren in de gevelbeplating"),
            ("06", "Gevel met de geboorde doorvoeren, met een hoogwerker op het gras ervoor"),
        ],
        "uitgelicht": False,
    },
    {
        "id": "rottanova-rotterdam",
        "titel": "Kernboringen Nieuwbouwproject RottaNova Rotterdam",
        "categorie": "Kernboringen Rotterdam Centrum",
        "tekst": [
            "Kernboringen uitgevoerd die worden gebruikt om de kwaliteit van de heipalen te bepalen.",
        ],
        "cover_focus": "50% 50%",
        "fotos": [
            ("01", "Bouwput met stalen stempels en paalkoppen, met een graafmachine en een torenkraan"),
            ("02", "Bouwput met stalen stempels en bekisting, met kranen erboven"),
            ("03", "Kerngat in het beton van een paalkop, van dichtbij"),
            ("04", "Kerngat in een paalkop tussen de wapening, met de boorkroon en een boorkern ernaast"),
            ("05", "Bouwput met afgedekte paalkoppen tussen wapeningsstaal, met een kernboormachine op de voorgrond"),
        ],
        "uitgelicht": False,
    },
    {
        "id": "bedrijfshal-berkel-en-rodenrijs",
        "titel": "Bedrijfshal Berkel en Rodenrijs",
        "categorie": "Voorbereiding technische installaties",
        "tekst": [
            "Boren van 26 stuks nieuwe doorvoeren door een 50cm dikke betonvloer. In het onderliggende magazijn alle kernen opgevangen met behulp van een stempelbak.",
        ],
        "cover_focus": "50% 50%",
        "fotos": [
            ("01", "Bedrijfshal met in groen gemarkeerde boorlocaties op de vloer, met afzuiging en een kernboormachine"),
            ("02", "Groen gemarkeerde boorlocaties op de afgedekte vloer, met bouwstofzuiger en boorkroon"),
            ("03", "Geboorde doorvoeren met ingezette buizen binnen de groene markering"),
            ("04", "Overzicht van de hal met de gemarkeerde doorvoeren in de vloer"),
            ("05", "Doorvoerbuizen in de vloer binnen oranje gemarkeerde vlakken"),
            ("06", "Twee doorvoerbuizen in de vloer langs de wand, met aantekeningen op de vloer"),
            ("07", "Stempelbak tegen het plafond van het onderliggende magazijn"),
            ("08", "Stempelbak tegen het betonplafond, met ernaast een geboord gat"),
        ],
        "uitgelicht": False,
    },
    {
        "id": "leidingsleuven",
        "titel": "Leidingsleuven",
        "categorie": "Kantoorruimtes en Particulier.",
        "tekst": [
            "Een overzicht van aangebrachte leidingsleuven op uiteenlopende projecten.",
        ],
        "cover_focus": "50% 65%",
        "fotos": [
            ("01", "Leidingsleuf in de vloer van een kantoorruimte, tussen verwijderde tapijttegels"),
            ("02", "Leidingsleuf in een dekvloer van dichtbij"),
            ("03", "Uitgehakte sparing met twee doorvoeren en leidingen in een bakstenen wand"),
            ("04", "Haaks gefreesde sleuf en twee ronde doorvoeren in een bakstenen wand"),
            ("05", "Gefreesde sleuven en geboorde dozen in een betonwand"),
            ("06", "Betonwand met gefreesde leidingsleuven, schuin gezien"),
            ("07", "Verticale sleuf met twee geboorde dozen in een witte wand"),
            ("08", "Verticale sleuf met een dubbele doos in een witte wand, van dichtbij"),
            ("09", "Kernboring in een vloer met een mantelbuis erdoor"),
            ("10", "Brede sleuf in een betonvloer met afgetekende markering"),
            ("11", "Keukenwand met gefreesde sleuven en geboorde dozen"),
            ("12", "Twee afgetekende boorpunten op een wand, gemarkeerd met blauwe verf"),
        ],
        "uitgelicht": False,
    },
    {
        "id": "diverse-kruipluiken",
        "titel": "Kruipluiken",
        "categorie": "Aanbrengen van sparingen voor bereikbaarheid van de kruipruimtes.",
        "tekst": [
            "Werkzaamheden worden uitgevoerd door middel van boren en/of zagen van een sparing incl. het leveren en monteren van kruipluiken.",
        ],
        "cover_focus": "50% 21%",
        "fotos": [
            ("01", "Geopend kruipluik in een tegelvloer met zicht in de kruipruimte"),
            ("02", "Kruipluik in een tegelvloer bij een bakstenen wand"),
            ("03", "Uitgeboorde sparing met ingestort kader voor een kruipluik"),
            ("04", "Kruipluik in de vloer achter een toegangsdeur"),
            ("05", "Kruipluik in de vloer bij een entree, naast de deurmat"),
            ("06", "Omtrek van een kruipluik uitgeboord in een betonvloer"),
            ("07", "Gemonteerd kruipluik in een betonvloer"),
            # 2-12-2026: K08 is nieuw; de oude 08-10 zijn volgens de klant nu 09-11
            ("08", "Open sparing met ingewerkt kader in de vloer van een trappenhuis"),
            ("09", "Kruipluik in de vloer van een trappenhuis"),
            ("10", "Kruipluik in een gietvloer onder een stalen trap"),
            ("11", "Kruipluik in de vloer voor een stalen trap"),
        ],
        "uitgelicht": False,
    },
]

# Introtekst op /projecten. Dit is een voorstel van de websitebouwer, geen tekst
# van de klant; hier aan te passen.
PROJECTEN_INTRO = (
    "Een selectie van projecten waarin precisie, vakmanschap en een nette "
    "uitvoering centraal staan."
)

# Afmetingen van de webversies, geschreven door tools/projectfotos.py.
try:
    with (Path(__file__).parent / "static" / "img" / "projecten" / "fotos.json").open(
        encoding="utf-8"
    ) as _fh:
        FOTO_MATEN = json.load(_fh)
except (OSError, ValueError):
    FOTO_MATEN = {}


def _foto(pid: str, nr: str, alt: str):
    """Eén projectfoto met paden en afmetingen; None als de webversie ontbreekt."""
    maat = FOTO_MATEN.get(pid, {}).get(nr)
    if not maat:
        return None
    breedte, hoogte = maat[0], maat[1]
    # de code in de bestandsnaam verandert mee met de inhoud van de foto
    basis = "img/projecten/{}/{}-{}".format(pid, nr, maat[2]) if len(maat) > 2 \
        else "img/projecten/{}/{}".format(pid, nr)
    return {
        "nr": nr,
        "alt": alt,
        "klein": basis + "-640.webp",
        "midden": basis + "-960.webp",
        "ruim": basis + "-1280.webp",
        "groot": basis + "-groot.webp",
        "breedte": breedte,
        "hoogte": hoogte,
    }


def _projecten() -> list:
    """Projecten met volgnummer ("01"), categorielabel zonder slotpunt en foto's."""
    uit = []
    for i, p in enumerate(PROJECTEN, start=1):
        q = dict(p)
        q["nr"] = "{:02d}".format(i)
        q["label"] = (p.get("categorie") or "").strip().rstrip(".")
        # foto's in de volgorde van de klant (zo staan ze ook in het fotoraster)
        fotos = [f for f in (_foto(p["id"], nr, alt) for nr, alt in p.get("fotos", [])) if f]
        cover = next((f for f in fotos if f["nr"] == p.get("cover")), fotos[0] if fotos else None)
        q["cover"] = cover
        q["cover_index"] = fotos.index(cover) if cover else 0
        q["fotos"] = fotos
        q["cover_focus"] = p.get("cover_focus") or "50% 50%"
        uit.append(q)
    return uit


# ---------------------------------------------------------------------------
# HERO (homepage) - fotografische hero over de volle breedte.
# HERO_BEELDEN: de beschikbare herofoto's. HERO["beeld"] kiest welke er staat;
# terugzetten = die ene regel aanpassen. Vergelijken zonder code:
#   /?hero=vmbo-trias            (vorige herofoto)
#   /?hero=bedrijfshal-voorpagina (proef 10-11-2026)
# Per foto:
#   "project"/"nr": de projectfoto waar hij bij hoort (o.a. tegen dubbele foto's in de diashow en,
#        zonder "eigen_beeld", de onbewerkte webversies van die projectfoto).
#   "focus" / "focus_mobiel": welk deel in beeld blijft (object-position).
#   "eigen_beeld": aangeleverde/bewerkte versie in static/img/hero/:
#        {"bronnen": [(pad, breedte_px), ...], "breedte": px, "hoogte": px,
#         "alt": "...", "mobiel": pad (optioneel, eigen staande uitsnede)}
# Kop: "nieuw" is het voorstel bij de foto; "goedgekeurd" is de eerder door de
# klant goedgekeurde kop. Vergelijken via /?kop=goedgekeurd.
# ---------------------------------------------------------------------------
HERO_BEELDEN = {
    # PROEF 10-11-2026 (Marco): "Voorpagina.jpg" uit de mail. Dit is een
    # bewerkte versie van bedrijfshal-foto 02 (persoon en losse plaat achterin
    # weggehaald door de aanleverende partij), 896x1195. Ongewijzigd overgenomen,
    # alleen als WebP opgeslagen. Bron: bronmateriaal/hero/voorpagina-2026-11-10.jpg
    "bedrijfshal-voorpagina": {
        "project": "bedrijfshal-berkel-en-rodenrijs",
        "nr": "02",
        "focus": "50% 40%",        # hal + boorset in beeld; de foto is staand
        "focus_mobiel": "38% 50%",
        "eigen_beeld": {
            "bronnen": [("img/hero/bedrijfshal-voorpagina-90a469-groot.webp", 896)],
            "breedte": 896,
            "hoogte": 1195,
        },
    },
    # Vorige herofoto (3-11-2026): geretoucheerde VMBO Trias 01
    # (bron: bronmateriaal/hero/vmbo-trias-01-retouche.png, 1672x941). De
    # linkerrand (ca. 30px, bijgemaakt door de retoucheertool) is weggesneden.
    "vmbo-trias": {
        "project": "vmbo-trias",
        "nr": "01",
        "focus": "62% 50%",
        "focus_mobiel": "72% 50%",
        "eigen_beeld": {
            "bronnen": [
                ("img/hero/vmbo-trias-01-1660b7-960.webp", 960),
                ("img/hero/vmbo-trias-01-1660b7-1280.webp", 1280),
                ("img/hero/vmbo-trias-01-1660b7-groot.webp", 1638),
            ],
            "breedte": 1638,
            "hoogte": 941,
        },
    },
}
HERO = {
    "beeld": "bedrijfshal-voorpagina",   # vorige: "vmbo-trias"; eerste foto van de diashow
    "kop": "nieuw",
}
HERO_KOPPEN = {
    "nieuw": "Een sterke start voor ieder project.",
    "goedgekeurd": "BEBO voor een professionele start van ieder project.",
}

# ---------------------------------------------------------------------------
# HERO-DIASHOW (17-11-2026, wens klant): achter de herotekst wisselt de foto
# elke 4 seconden met een rustige vervaging (static/js/diashow.js). Geen
# pijlen, stippen, slepen of vegen; klikken doet niets.
# Volgorde: 1) de herofoto hierboven, 2) VP-2.jpg van de klant, 3) per project
# de eerste foto in de goedgekeurde volgorde (Heinenoord dus 02). Dubbele
# foto's (dezelfde projectfoto als de herofoto) worden overgeslagen.
# "focus": welk deel van de foto in beeld blijft (desktop / staand scherm).
# Rechtsonder in de hero staat per foto een stipje (alleen ter aanduiding).
# Uitzetten: "aan": False (dan alleen de herofoto, zonder stipjes).
# ---------------------------------------------------------------------------
HERO_DIASHOW = {
    "aan": True,
    "interval": 4000,   # ms per foto
    "overgang": 800,    # ms vervaging
    "extra": [
        {   # VP-2.jpg (17-11-2026): vijf kernboringen in een betonwand, 3000x990.
            # Bron: bronmateriaal/hero/vp-2-2026-11-17.jpg (ongewijzigd).
            "naam": "vp-2",
            "focus": "34% 50%",   # alle vijf boringen in beeld
            "focus_mobiel": "46% 50%",
            "eigen_beeld": {
                "bronnen": [
                    ("img/hero/vp-2-df61ea-960.webp", 960),
                    ("img/hero/vp-2-df61ea-1600.webp", 1600),
                    ("img/hero/vp-2-df61ea-groot.webp", 3000),
                ],
                "breedte": 3000,
                "hoogte": 990,
                "alt": "Vijf kernboringen op een rij in een betonwand",
            },
        },
    ],
    # per project: (desktop, staand scherm); niet genoemd = midden
    "focus": {
        "vmbo-trias": ("62% 50%", "72% 50%"),
        "obs-de-vogelenzang": ("55% 58%", "52% 50%"),
        "rwzi-heinenoord": ("55% 45%", "56% 50%"),
        "vve-dedemsvaartweg-den-haag": ("50% 58%", "50% 50%"),
        "monumentaal-gebouw-schiedam": ("55% 42%", "50% 50%"),
        "kinderopvang-partou": ("50% 48%", "45% 50%"),
        "innocent-drinks": ("50% 45%", "50% 50%"),
        "rottanova-rotterdam": ("50% 55%", "50% 50%"),
        "bedrijfshal-berkel-en-rodenrijs": ("50% 52%", "40% 50%"),
        "leidingsleuven": ("50% 62%", "50% 50%"),
        "diverse-kruipluiken": ("50% 32%", "50% 40%"),
    },
}


def _bronnen_van_foto(f):
    return {
        "bronnen": [(f["klein"], 640), (f["midden"], 960), (f["ruim"], 1280),
                    (f["groot"], f["breedte"])],
        "breedte": f["breedte"],
        "hoogte": f["hoogte"],
        "alt": f["alt"],
    }


def _met_src(beeld):
    """src (zonder srcset-ondersteuning): de grootste versie tot 1280px."""
    if beeld:
        passend = [b for b in beeld["bronnen"] if b[1] <= 1280] or beeld["bronnen"][:1]
        beeld["src"] = passend[-1][0]
    return beeld


def _hero_dia(naam):
    """De herofoto (uit HERO_BEELDEN) als eerste dia."""
    keuze = HERO_BEELDEN[naam]
    project = next((p for p in PROJECTEN if p["id"] == keuze["project"]), None)
    alt = dict(project["fotos"]).get(keuze["nr"], "") if project else ""
    beeld = keuze.get("eigen_beeld")
    if beeld:
        beeld = dict(beeld)
        beeld.setdefault("alt", alt)
    else:
        f = _foto(keuze["project"], keuze["nr"], alt)
        beeld = _bronnen_van_foto(f) if f else None
    return {
        "beeld": _met_src(beeld),
        "focus": keuze["focus"],
        "focus_mobiel": keuze["focus_mobiel"],
        "project_id": keuze["project"],
        "project_titel": project["titel"] if project else "",
        "sleutel": (keuze["project"], keuze["nr"]),
    }


def _diashow(eerste):
    """Alle dia's: herofoto, extra foto's, eerste foto van elk project."""
    dias = [eerste]
    for x in HERO_DIASHOW["extra"]:
        dias.append({
            "beeld": _met_src(dict(x["eigen_beeld"])),
            "focus": x["focus"],
            "focus_mobiel": x["focus_mobiel"],
            "project_id": "",
            "project_titel": "",
            "sleutel": ("extra", x["naam"]),
        })
    gezien = {d["sleutel"] for d in dias}
    for p in _projecten():
        if not p["fotos"]:
            continue
        f = p["fotos"][0]   # eerste foto in de goedgekeurde volgorde
        if (p["id"], f["nr"]) in gezien:
            continue
        gezien.add((p["id"], f["nr"]))
        fd, fm = HERO_DIASHOW["focus"].get(p["id"], ("50% 50%", "50% 50%"))
        dias.append({
            "beeld": _met_src(_bronnen_van_foto(f)),
            "focus": fd,
            "focus_mobiel": fm,
            "project_id": p["id"],
            "project_titel": p["titel"],
            "sleutel": (p["id"], f["nr"]),
        })
    return [d for d in dias if d["beeld"]]


def _hero():
    """Beeld(en) en kop voor de homepage-hero."""
    naam = request.args.get("hero", HERO["beeld"])
    if naam not in HERO_BEELDEN:
        naam = HERO["beeld"]
    eerste = _hero_dia(naam)
    dias = _diashow(eerste) if HERO_DIASHOW["aan"] else [eerste]
    kop = request.args.get("kop", HERO["kop"])
    if kop not in HERO_KOPPEN:
        kop = HERO["kop"]
    return {
        "beeld": eerste["beeld"],
        "focus": eerste["focus"],
        "focus_mobiel": eerste["focus_mobiel"],
        "kop": HERO_KOPPEN[kop],
        "project_id": eerste["project_id"],
        "project_titel": eerste["project_titel"],
        "dias": dias,
        "interval": HERO_DIASHOW["interval"],
        "overgang": HERO_DIASHOW["overgang"],
    }


def _uitgelicht():
    """Het ene project voor de homepage (het eerste met uitgelicht=True)."""
    alle = _projecten()
    return next((p for p in alle if p.get("uitgelicht")), alle[0] if alle else None)


def _save_intake(record: dict) -> None:
    """Bewaar een content-intake (append-only)."""
    with INTAKE_FILE.open("a", encoding="utf-8") as fh:
        fh.write(json.dumps(record, ensure_ascii=False) + "\n")


def _format_intake(data: dict) -> str:
    """Zet de intake om naar een leesbaar overzicht voor in de mail."""
    b = data.get("bedrijf") or {}
    out = []
    add = out.append
    add("Nieuwe content-intake via de website\n")
    add("== BEDRIJF & CONTACT ==")
    add("Naam:        " + (b.get("naam") or "-"))
    if b.get("ondertitel"):
        add("Ondertitel:  " + b["ondertitel"])
    add("Telefoon:    " + (b.get("tel") or "-"))
    add("WhatsApp:    " + (b.get("whatsapp") or "(zelfde als telefoon)"))
    add("E-mail:      " + (b.get("email") or "-"))
    adres = ", ".join(x for x in [b.get("straat"), b.get("postcode_plaats")] if x)
    add("Adres:       " + (adres or "-"))
    if b.get("kvk"):
        add("KvK:         " + b["kvk"])
    if b.get("openingstijden"):
        add("Openingstijden: " + b["openingstijden"])

    diensten = data.get("diensten") or []
    add("\n== WERKZAAMHEDEN (%d) ==" % len(diensten))
    for i, s in enumerate(diensten, 1):
        spec = ("  [" + s["spec"] + "]") if s.get("spec") else ""
        add("%d. %s%s" % (i, s.get("titel") or "(naam?)", spec))
        if s.get("tekst"):
            add("   " + s["tekst"])

    w = data.get("werkgebied") or {}
    add("\n== WERKGEBIED ==")
    add("Plaatsen: " + (w.get("plaatsen") or "-"))
    if w.get("tekst"):
        add("Toelichting: " + w["tekst"])

    add("\n== WAAROM WIJ ==")
    for p in (data.get("waarom") or []):
        add("- " + (p.get("kop") or "") + ((": " + p["tekst"]) if p.get("tekst") else ""))

    o = data.get("over") or {}
    add("\n== OVER ==")
    add(o.get("omschrijving") or "-")
    if o.get("ervaring"):
        add("Ervaring: " + o["ervaring"])
    if o.get("team"):
        add("Ploeg: " + o["team"])

    kop = data.get("kop") or {}
    if kop.get("titel") or kop.get("lede"):
        add("\n== KOPTEKST (voorkeur klant) ==")
        if kop.get("titel"):
            add("Kop: " + kop["titel"])
        if kop.get("lede"):
            add("Intro: " + kop["lede"])
    return "\n".join(out)


def _email_intake(data: dict) -> None:
    """Stuur de intake automatisch door naar de developer. Faalt nooit hard.

    Zet op Railway de SMTP_* env vars. Voor Gmail:
      SMTP_HOST=smtp.gmail.com, SMTP_PORT=587, SMTP_USER=jouw@gmail.com,
      SMTP_PASS=<Gmail app-wachtwoord>, INTAKE_MAIL_TO=jouw@gmail.com
    """
    host = os.environ.get("SMTP_HOST")
    # Alleen naar het expliciet ingestelde adres van de developer; nooit
    # terugvallen op SMTP_USER (dat is het bedrijfsadres voor klantaanvragen).
    ontvanger = os.environ.get("INTAKE_MAIL_TO")
    if not host or not ontvanger:
        return
    try:
        msg = EmailMessage()
        naam = (data.get("bedrijf") or {}).get("naam") or "onbekend bedrijf"
        msg["Subject"] = "Website-content ingevuld - " + naam
        msg["From"] = os.environ.get("SMTP_FROM", os.environ["SMTP_USER"])
        msg["To"] = ontvanger
        msg.set_content(_format_intake(data) + "\n\n--\nDe volledige JSON zit als bijlage.")
        msg.add_attachment(
            json.dumps(data, ensure_ascii=False, indent=2).encode("utf-8"),
            maintype="application",
            subtype="json",
            filename="content.json",
        )
        with smtplib.SMTP(host, int(os.environ.get("SMTP_PORT", 587))) as s:
            s.starttls()
            s.login(os.environ["SMTP_USER"], os.environ["SMTP_PASS"])
            s.send_message(msg)
    except Exception as exc:  # noqa: BLE001 - mag de intake nooit blokkeren
        app.logger.warning("Intake-mail mislukt: %s", exc)


@app.route("/favicon.ico")
def favicon():
    # Browsers vragen automatisch /favicon.ico op; serveer de .ico uit static/img.
    return send_from_directory(
        app.static_folder + "/img",
        "favicon.ico",
        mimetype="image/vnd.microsoft.icon",
    )


@app.route("/robots.txt")
def robots():
    body = "User-agent: *\nAllow: /\n\nSitemap: {}/sitemap.xml\n".format(SITE_URL)
    return Response(body, mimetype="text/plain")


@app.route("/sitemap.xml")
def sitemap():
    body = (
        '<?xml version="1.0" encoding="UTF-8"?>\n'
        '<urlset xmlns="http://www.sitemaps.org/schemas/sitemap/0.9">\n'
        "  <url><loc>{0}/</loc><changefreq>monthly</changefreq>"
        "<priority>1.0</priority></url>\n"
        "  <url><loc>{0}/projecten</loc><changefreq>monthly</changefreq>"
        "<priority>0.7</priority></url>\n"
        "</urlset>\n"
    ).format(SITE_URL)
    return Response(body, mimetype="application/xml")


def _home(waarden=None, fout="", fout_veld="", kaartje=""):
    """De homepage; na een mislukte aanvraag met de ingevulde gegevens erin."""
    return render_template(
        "index.html",
        form=waarden or {},
        fout=fout,
        fout_veld=fout_veld,
        kaartje=kaartje or _nieuw_kaartje(),
        diensten=DIENSTEN,
        bedrijf=BEDRIJF,
        sectoren=SECTOREN,
        reviews=REVIEWS,
        review_rating=REVIEW_RATING,
        uitgelicht=_uitgelicht(),
        hero=_hero(),
    )


@app.route("/")
def index():
    return _home()


@app.route("/projecten")
def projecten():
    return render_template(
        "projecten.html",
        bedrijf=BEDRIJF,
        projecten=_projecten(),
        intro=PROJECTEN_INTRO,
    )


# ---------------------------------------------------------------------------
# OFFERTEFORMULIER
# Het formulier krijgt een ondertekend "kaartje" mee (nummer + tijd). Daarmee
# herkennen we robots (te snel ingevuld) en dubbele aanvragen (zelfde nummer).
# ---------------------------------------------------------------------------
MIN_INVULTIJD = 3          # seconden
DUBBEL_VENSTER = 15 * 60   # zelfde aanvraag binnen deze tijd: niet nog eens mailen
MAX_AANVRAAG = 64 * 1024   # bytes
MAX_PER_IP = 6             # aanvragen per 10 minuten (per serverproces)
MAX_LENGTE = {"naam": 120, "telefoon": 40, "email": 254, "plaats": 160,
              "planning": 60, "omschrijving": 5000}
PLANNINGEN = ("Zo snel mogelijk", "Binnen 2 weken", "Binnen een maand", "Later / in overleg")
EMAIL_RE = re.compile(
    r"[A-Za-z0-9.!#$%&'*+/=?^_`{|}~-]{1,64}@"
    r"(?:[A-Za-z0-9](?:[A-Za-z0-9-]{0,61}[A-Za-z0-9])?\.)+[A-Za-z]{2,63}")
MELDING_MISLUKT = (
    "Het versturen is niet gelukt. Je gegevens staan er nog: probeer het opnieuw, "
    "bel ons op {} of mail naar {}.".format(BEDRIJF["tel"], BEDRIJF["email"]))
MELDING_TWIJFEL = (
    "Je aanvraag is mogelijk al bij ons binnengekomen, maar we weten het niet zeker. "
    "Bel ons even op {} of mail naar {}.".format(BEDRIJF["tel"], BEDRIJF["email"]))
_per_ip = {}


def _zegel():
    return URLSafeTimedSerializer(app.secret_key, salt="offerte-kaartje")


def _nieuw_kaartje():
    return _zegel().dumps(uuid.uuid4().hex)


def _lees_kaartje(tekst):
    """(nummer, leeftijd in seconden), of (None, 0) bij een ongeldig kaartje."""
    try:
        nummer, gemaakt = _zegel().loads(tekst, return_timestamp=True)
    except BadSignature:
        return None, 0
    return nummer, time.time() - gemaakt.timestamp()


def _te_vaak():
    ip = request.headers.get("X-Real-Ip") or request.remote_addr or "?"
    nu = time.time()
    recent = [t for t in _per_ip.get(ip, []) if nu - t < 600]
    if len(_per_ip) > 1000:
        _per_ip.clear()
    _per_ip[ip] = recent + [nu]
    return len(recent) >= MAX_PER_IP


def _veld(naam):
    """Tekst uit het formulier zonder stuurtekens; alleen omschrijving houdt regels."""
    tekst = request.form.get(naam, "").replace("\r\n", "\n").replace("\r", "\n")
    if naam != "omschrijving":
        tekst = " ".join(tekst.split())
    return "".join(c for c in tekst if c == "\n" or c.isprintable()).strip()


def _offerte_fout(melding, status, waarden=None, veld=""):
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify(ok=False, melding=melding, veld=veld, kaartje=_nieuw_kaartje()
                       if status == 409 else ""), status
    # Zelfde kaartje houden: een tweede poging telt dan niet als nieuwe aanvraag.
    oud = request.form.get("kaartje", "") if waarden and status != 409 else ""
    return _home(waarden, melding, veld, oud if _lees_kaartje(oud)[0] else ""), status


def _andere_site():
    return request.headers.get("Sec-Fetch-Site", "same-origin") not in ("same-origin", "none")


@app.route("/offerte", methods=["GET", "POST"])
def offerte():
    if request.method == "GET":
        return redirect(url_for("index") + "#offerte")
    request.max_content_length = MAX_AANVRAAG
    if (request.content_length or 0) > MAX_AANVRAAG:
        return _offerte_fout("De aanvraag is te groot. Kort de omschrijving in.", 413)
    if _andere_site():
        return _offerte_fout(MELDING_MISLUKT, 403)

    w = {naam: _veld(naam) for naam in MAX_LENGTE}
    w["diensten"] = [d["id"] for d in DIENSTEN if d["id"] in request.form.getlist("diensten")]

    # Lokvakje: bots vullen dit in, mensen zien het niet. Geen "bedankt" tonen:
    # dat mag alleen als er echt een mail is verstuurd.
    if request.form.get("website"):
        return _offerte_fout(MELDING_MISLUKT, 400, w)
    if len(w["naam"]) < 2:
        return _offerte_fout("Vul minimaal je naam en een telefoonnummer of e-mailadres in.",
                             422, w, "naam")
    if not w["telefoon"] and not w["email"]:
        return _offerte_fout("Vul minimaal je naam en een telefoonnummer of e-mailadres in.",
                             422, w, "telefoon")
    if w["telefoon"] and sum(c.isdigit() for c in w["telefoon"]) < 8:
        return _offerte_fout("Controleer je telefoonnummer.", 422, w, "telefoon")
    if w["email"] and (not EMAIL_RE.fullmatch(w["email"]) or ".." in w["email"]):
        return _offerte_fout("Controleer je e-mailadres.", 422, w, "email")
    for naam, lengte in MAX_LENGTE.items():
        if len(w[naam]) > lengte:
            return _offerte_fout("Deze tekst is te lang (maximaal {} tekens).".format(lengte),
                                 422, w, naam)
    if w["planning"] not in PLANNINGEN:
        w["planning"] = ""

    nummer, leeftijd = _lees_kaartje(request.form.get("kaartje", ""))
    if not nummer:
        return _offerte_fout("Het formulier was verlopen. Klik nog een keer op versturen.", 409, w)
    if leeftijd < MIN_INVULTIJD:
        return _offerte_fout("Dat ging wel erg snel. Wacht even en klik nog een keer.", 429, w)

    vinger = hashlib.sha256(
        (nummer + json.dumps(w, sort_keys=True)).encode("utf-8")).hexdigest()
    vorige = session.get("aanvraag") or {}
    if vorige.get("v") == vinger and time.time() - vorige.get("t", 0) < DUBBEL_VENSTER:
        return _offerte_klaar(vorige.get("id", ""))
    if _te_vaak():
        return _offerte_fout("Er zijn te veel aanvragen achter elkaar verstuurd. Bel ons op {}."
                             .format(BEDRIJF["tel"]), 429, w)

    lead = dict(w, diensten=[DIENST_LABELS[d] for d in w["diensten"]],
                planning=w["planning"] or "Maakt niet uit / weet ik nog niet")
    try:
        mail_id = offerte_mail.verstuur(lead, "offerte-" + vinger)
    except offerte_mail.MogelijkAlVerstuurd:
        return _offerte_fout(MELDING_TWIJFEL, 502, w)
    except offerte_mail.MailFout:
        return _offerte_fout(MELDING_MISLUKT, 502, w)
    session["aanvraag"] = {"v": vinger, "t": int(time.time()), "id": mail_id}
    return _offerte_klaar(mail_id)


def _offerte_klaar(mail_id):
    if request.headers.get("X-Requested-With") == "fetch":
        return jsonify(ok=True, id=mail_id, naar=url_for("bedankt"))
    return redirect(url_for("bedankt"), 303)


@app.route("/intake", methods=["GET", "POST"])
def intake():
    if request.method == "GET":
        return render_template("intake.html")
    # POST: JSON vanuit het formulier
    payload = request.get_json(silent=True) or {}
    if payload.get("website"):  # honeypot
        return {"ok": True}
    data = payload.get("data")
    if not isinstance(data, dict):
        return {"ok": False, "error": "ongeldige invoer"}, 400
    record = {
        "data": data,
        "ontvangen": datetime.datetime.now().isoformat(timespec="seconds"),
        "bron": request.headers.get("Referer", "direct"),
    }
    _save_intake(record)
    _email_intake(data)
    return {"ok": True}


@app.route("/bedankt")
def bedankt():
    return render_template("bedankt.html", bedrijf=BEDRIJF)


@app.errorhandler(404)
def not_found(_e):
    return render_template("404.html", bedrijf=BEDRIJF), 404


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5000))
    app.run(host="0.0.0.0", port=port, debug=True)

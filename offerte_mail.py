"""Offerteaanvraag als e-mail versturen via Resend (alleen op de server).

Instellingen (Vercel, Production): RESEND_API_KEY, RESEND_FROM, QUOTE_EMAIL_TO.
In de logs komt nooit een sleutel, klantgegeven of tekst uit het formulier.
"""

import datetime
import json
import logging
import os
import urllib.error
import urllib.request
from zoneinfo import ZoneInfo

from markupsafe import escape

log = logging.getLogger("bebo.offerte")

RESEND_URL = "https://api.resend.com/emails"
TIMEOUT = 8  # seconden
VARIABELEN = ("RESEND_API_KEY", "RESEND_FROM", "QUOTE_EMAIL_TO")

MAANDEN = ("januari februari maart april mei juni juli augustus september "
           "oktober november december").split()
ROOD, DONKER, GRIJS, LIJN = "#D2051E", "#3D3833", "#5C5E63", "#E3E3E1"


class MailFout(Exception):
    """De mail is niet (aantoonbaar) aangenomen door Resend."""


class MogelijkAlVerstuurd(MailFout):
    """Resend kent deze aanvraag al van een eerdere poging waarvan het antwoord wegviel."""


def tijdstip(nu=None):
    """Bijv. '3 december 2026 om 21:05 uur' (Nederlandse tijd)."""
    nu = (nu or datetime.datetime.now(datetime.timezone.utc)).astimezone(
        ZoneInfo("Europe/Amsterdam"))
    return f"{nu.day} {MAANDEN[nu.month - 1]} {nu.year} om {nu:%H:%M} uur"


def _groepen(lead):
    return [
        ("Klantgegevens", [
            ("Naam", lead["naam"]),
            ("Telefoon", lead["telefoon"] or "Niet opgegeven"),
            ("E-mail", lead["email"] or "Niet opgegeven"),
        ]),
        ("Gevraagde werkzaamheden", [
            ("Werkzaamheden", ", ".join(lead["diensten"]) or "Niet opgegeven"),
        ]),
        ("Project", [
            ("Plaats / locatie", lead["plaats"] or "Niet opgegeven"),
            ("Gewenste planning", lead["planning"]),
        ]),
    ]


def _antwoordregel(lead):
    if lead["email"]:
        return "Klik op Beantwoorden om direct op de klant te reageren."
    return "De klant gaf geen e-mailadres op. Neem telefonisch contact op."


def maak_tekst(lead, ontvangen):
    regels = ["BEBO Betonboren & Zagen", "Nieuwe offerteaanvraag", ""]
    for kop, velden in _groepen(lead):
        regels.append(kop.upper())
        regels += [f"{naam}: {waarde}" for naam, waarde in velden]
        regels.append("")
    regels += ["OMSCHRIJVING", lead["omschrijving"] or "Niet opgegeven", "",
               f"Ontvangen: {ontvangen}", _antwoordregel(lead)]
    return "\n".join(regels) + "\n"


def maak_html(lead, ontvangen):
    """Eenvoudige tabel-opmaak met inline stijlen: ook goed leesbaar in Outlook."""
    font = "font-family:Arial,Helvetica,sans-serif;"

    def kop(tekst):
        return (f'<tr><td colspan="2" style="{font}padding:24px 32px 6px;font-size:13px;'
                f'font-weight:bold;color:{ROOD};">{escape(tekst)}</td></tr>')

    def rij(naam, waarde):
        inhoud = str(escape(waarde)).replace("\n", "<br>")
        if naam == "E-mail" and "@" in waarde:
            inhoud = f'<a href="mailto:{inhoud}" style="color:{DONKER};">{inhoud}</a>'
        return (f'<tr><td width="170" valign="top" style="{font}padding:7px 12px 7px 32px;'
                f'font-size:14px;color:{GRIJS};border-bottom:1px solid {LIJN};">{escape(naam)}</td>'
                f'<td valign="top" style="{font}padding:7px 32px 7px 0;font-size:15px;'
                f'color:{DONKER};border-bottom:1px solid {LIJN};">{inhoud}</td></tr>')

    rijen = "".join(kop(k) + "".join(rij(n, w) for n, w in velden)
                    for k, velden in _groepen(lead))
    bericht = str(escape(lead["omschrijving"] or "Niet opgegeven")).replace("\n", "<br>")
    return f"""<!DOCTYPE html>
<html lang="nl"><head><meta charset="utf-8"><title>Nieuwe offerteaanvraag</title></head>
<body style="margin:0;padding:0;background-color:#F6F6F5;">
<table role="presentation" width="100%" cellpadding="0" cellspacing="0" border="0" bgcolor="#F6F6F5"><tr><td align="center" style="padding:24px 12px;">
<table role="presentation" width="600" cellpadding="0" cellspacing="0" border="0" bgcolor="#FFFFFF" style="width:600px;max-width:100%;border:1px solid {LIJN};">
<tr><td width="170" bgcolor="{DONKER}" style="{font}padding:18px 12px 18px 32px;font-size:24px;font-weight:bold;color:#FFFFFF;">BEBO</td>
<td bgcolor="{ROOD}" style="{font}padding:18px 32px 18px 16px;font-size:14px;color:#FFFFFF;">Betonboren &amp; Zagen</td></tr>
<tr><td colspan="2" style="{font}padding:28px 32px 0;font-size:24px;font-weight:bold;color:{DONKER};">Nieuwe offerteaanvraag</td></tr>
<tr><td colspan="2" style="{font}padding:6px 32px 0;font-size:14px;color:{GRIJS};">Ontvangen: {escape(ontvangen)}</td></tr>
{rijen}
{kop("Omschrijving")}
<tr><td colspan="2" style="{font}padding:4px 32px 24px;font-size:15px;line-height:22px;color:{DONKER};">{bericht}</td></tr>
<tr><td colspan="2" bgcolor="#F6F6F5" style="{font}padding:16px 32px;font-size:13px;color:{GRIJS};border-top:3px solid {ROOD};">{escape(_antwoordregel(lead))}</td></tr>
</table></td></tr></table></body></html>"""


def maak_bericht(lead, nu=None):
    ontvangen = tijdstip(nu)
    bericht = {
        "from": os.environ["RESEND_FROM"].strip(),
        "to": [os.environ["QUOTE_EMAIL_TO"].strip()],
        "subject": f"Nieuwe offerteaanvraag – {lead['naam']}",
        "html": maak_html(lead, ontvangen),
        "text": maak_tekst(lead, ontvangen),
    }
    if lead["email"]:
        bericht["reply_to"] = lead["email"]
    return bericht


def verstuur(lead, sleutel):
    """Geef de e-mail aan Resend. Geeft het e-mail-ID terug, anders MailFout.

    `sleutel` (Idempotency-Key): dezelfde aanvraag wordt door Resend maar één
    keer verstuurd, ook als de bezoeker na een haperende verbinding opnieuw klikt.
    """
    mist = [v for v in VARIABELEN if not os.environ.get(v, "").strip()]
    if mist:
        log.error("Offerte-mail: instelling ontbreekt (%s)", ", ".join(mist))
        raise MailFout("instelling")
    verzoek = urllib.request.Request(
        RESEND_URL,
        data=json.dumps(maak_bericht(lead)).encode("utf-8"),
        method="POST",
        headers={
            "Authorization": "Bearer " + os.environ["RESEND_API_KEY"].strip(),
            "Content-Type": "application/json",
            "User-Agent": "bebo-website/1.0",
            "Idempotency-Key": sleutel,
        },
    )
    try:
        with urllib.request.urlopen(verzoek, timeout=TIMEOUT) as antwoord:
            mail_id = json.load(antwoord).get("id")
    except urllib.error.HTTPError as exc:
        # alleen de foutsoort; de tekst van Resend kan een e-mailadres bevatten
        try:
            soort = str(json.load(exc).get("name", "onbekend"))[:60]
        except Exception:  # noqa: BLE001
            soort = "onbekend"
        log.error("Offerte-mail geweigerd door Resend: HTTP %s (%s)", exc.code, soort)
        if exc.code == 409:
            raise MogelijkAlVerstuurd("409") from None
        raise MailFout("geweigerd") from None
    except Exception as exc:  # netwerk, timeout, onleesbaar antwoord
        log.error("Offerte-mail: geen antwoord van Resend (%s)", type(exc).__name__)
        raise MailFout("netwerk") from None
    if not mail_id:
        log.error("Offerte-mail: antwoord van Resend zonder ID")
        raise MailFout("zonder id")
    log.info("Offerte-mail aangenomen door Resend: %s", mail_id)
    return mail_id

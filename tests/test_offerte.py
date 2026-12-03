"""Offerteformulier, met nagebootste Resend: er gaat nooit een echte mail uit."""
import datetime, io, json, os, sys, time, unittest, urllib.error
from pathlib import Path
from unittest import mock

sys.path.insert(0, str(Path(__file__).parent.parent))
ENV = {"RESEND_API_KEY": "re_geheim_test", "QUOTE_EMAIL_TO": "info@bebobetonboren.nl",
       "RESEND_FROM": "BEBO Offerteformulier <offerte@mail.bebobetonboren.nl>"}
os.environ.update(ENV)
import app as site  # noqa: E402
import offerte_mail  # noqa: E402

GOED = {"naam": "Jan <b>Test</b>", "telefoon": "0612345678", "email": "jan@voorbeeld.nl",
        "plaats": "Teststad", "omschrijving": "Regel 1\r\n<script>x</script>",
        "planning": "Binnen 2 weken", "diensten": ["wandzagen", "bestaat-niet"]}


class Antwoord(io.BytesIO):
    def __enter__(self): return self
    def __exit__(self, *a): pass


class Test(unittest.TestCase):
    def setUp(self):
        site._per_ip.clear()
        self.c = site.app.test_client()
        self.net = mock.patch("urllib.request.urlopen").start()
        self.net.side_effect = lambda *a, **k: Antwoord(b'{"id":"mail-1"}')
        mock.patch.object(site, "MIN_INVULTIJD", 0).start()
        self.kaartje = site._nieuw_kaartje()
        self.addCleanup(mock.patch.stopall)

    def stuur(self, fetch=True, headers=None, **over):
        h = {"X-Requested-With": "fetch"} if fetch else {}
        h.update(headers or {})
        with site.app.app_context():
            return self.c.post("/offerte", data={**GOED, "kaartje": self.kaartje, **over}, headers=h)

    def verzoek(self, i=-1):
        r = self.net.call_args_list[i].args[0]
        return r, json.loads(r.data)

    def test_geldig(self):
        r = self.stuur()
        self.assertEqual((r.status_code, r.json["ok"], r.json["id"]), (200, True, "mail-1"))
        req, m = self.verzoek()
        self.assertEqual(req.full_url, "https://api.resend.com/emails")
        self.assertEqual(req.get_header("Authorization"), "Bearer re_geheim_test")
        self.assertEqual(m["from"], ENV["RESEND_FROM"])
        self.assertEqual(m["to"], ["info@bebobetonboren.nl"])
        self.assertEqual(m["reply_to"], "jan@voorbeeld.nl")
        self.assertEqual(m["subject"], "Nieuwe offerteaanvraag – Jan <b>Test</b>")
        for t in ("0612345678", "Teststad", "Binnen 2 weken", site.DIENST_LABELS["wandzagen"], "Ontvangen:"):
            self.assertIn(t, m["text"]); self.assertIn(t, m["html"])
        self.assertIn("&lt;script&gt;", m["html"]); self.assertNotIn("<script>", m["html"])
        self.assertNotIn("<b>Test", m["html"]); self.assertNotIn("bestaat-niet", m["text"])

    def test_zonder_js(self):
        r = self.stuur(fetch=False)
        self.assertEqual((r.status_code, r.headers["Location"]), (303, "/bedankt"))

    def test_verplichte_velden(self):
        for over, veld in (({"naam": ""}, "naam"), ({"telefoon": "", "email": ""}, "telefoon"),
                           ({"telefoon": "12"}, "telefoon"), ({"omschrijving": "x" * 5001}, "omschrijving")):
            r = self.stuur(**over)
            self.assertEqual((r.status_code, r.json["ok"], r.json["veld"]), (422, False, veld))
        self.net.assert_not_called()

    def test_ongeldig_email(self):
        for e in ("jan", "jan@", "a@b", "a b@c.nl", "a@b..nl", "a@b.nl,c@d.nl", "x@y.nl>"):
            r = self.stuur(email=e)
            self.assertEqual((r.status_code, r.json["veld"]), (422, "email"), e)
        self.net.assert_not_called()

    def test_kopregels_niet_te_injecteren(self):
        self.assertEqual(self.stuur(naam="Jan\r\nBcc: x@y.nl").status_code, 200)
        m = self.verzoek()[1]
        self.assertNotIn("\n", m["subject"]); self.assertNotIn("\r", m["subject"])

    def test_alleen_telefoon(self):
        self.assertTrue(self.stuur(email="").json["ok"])
        m = self.verzoek()[1]
        self.assertNotIn("reply_to", m); self.assertIn("geen e-mailadres", m["text"])

    def http_fout(self, code, naam):
        return urllib.error.HTTPError("u", code, "x", {}, io.BytesIO(
            json.dumps({"name": naam, "message": "jan@voorbeeld.nl"}).encode()))

    def test_resend_weigert(self):
        for code in (401, 403, 422, 429, 500):
            site._per_ip.clear()
            self.net.side_effect = self.http_fout(code, "validation_error")
            with self.assertLogs("bebo.offerte") as l:
                r = self.stuur(omschrijving=str(code))
            self.assertEqual((r.status_code, r.json["ok"]), (502, False))
            for geheim in ("jan@", "re_geheim", "0612345678"):
                self.assertNotIn(geheim, "".join(l.output) + r.get_data(as_text=True))

    def test_resend_409(self):
        self.net.side_effect = self.http_fout(409, "invalid_idempotent_request")
        r = self.stuur()
        self.assertEqual((r.status_code, r.json["ok"]), (502, False)); self.assertIn("mogelijk al", r.json["melding"])

    def test_netwerk_en_raar_antwoord(self):
        for f in (urllib.error.URLError("x"), TimeoutError(), lambda *a, **k: Antwoord(b"{}"),
                  lambda *a, **k: Antwoord(b"<html>")):
            self.net.side_effect = f
            self.assertEqual(self.stuur().status_code, 502)

    def test_instelling_ontbreekt(self):
        for v in ENV:
            with mock.patch.dict(os.environ, {v: ""}), self.assertLogs("bebo.offerte") as l:
                self.assertEqual(self.stuur().status_code, 502)
            self.assertIn(v, l.output[0])
        self.net.assert_not_called()

    def test_mislukt_zonder_js_houdt_gegevens(self):
        self.net.side_effect = TimeoutError()
        r = self.stuur(fetch=False); t = r.get_data(as_text=True)
        self.assertEqual(r.status_code, 502)
        for s in ('value="jan@voorbeeld.nl"', 'value="Teststad"', "Regel 1", "selected>Binnen 2 weken",
                  'name="diensten" value="wandzagen"', self.kaartje, "niet gelukt"):
            self.assertIn(s, t)
        self.assertNotIn("<script>x", t)

    def test_dubbel(self):
        self.stuur(); r = self.stuur()
        self.assertTrue(r.json["ok"]); self.assertEqual(self.net.call_count, 1)
        self.stuur(omschrijving="andere klus"); self.assertEqual(self.net.call_count, 2)
        k = [c.args[0].get_header("Idempotency-key") for c in self.net.call_args_list]
        self.assertNotEqual(k[0], k[1])

    def test_gelijktijdig_dubbel_zelfde_sleutel(self):
        self.stuur(); self.c = site.app.test_client(); self.stuur()
        a, b = self.verzoek(0)[0], self.verzoek(1)[0]
        self.assertEqual(a.get_header("Idempotency-key"), b.get_header("Idempotency-key"))

    def test_spam(self):
        r = self.stuur(website="http://spam"); self.assertFalse(r.json["ok"])
        self.assertEqual(self.stuur(headers={"Sec-Fetch-Site": "cross-site"}).status_code, 403)
        r = self.stuur(kaartje="vals"); self.assertEqual(r.status_code, 409); self.assertTrue(r.json["kaartje"])
        with mock.patch.object(site, "MIN_INVULTIJD", 3):
            self.assertEqual(self.stuur().status_code, 429)
        self.assertEqual(self.stuur(omschrijving="x" * 70000).status_code, 413)
        self.net.assert_not_called()

    def test_te_vaak(self):
        s = [self.stuur(omschrijving=str(i)).status_code for i in range(8)]
        self.assertEqual(s, [200] * 6 + [429] * 2)

    def test_tijd_amsterdam(self):
        u = datetime.timezone.utc
        self.assertEqual(offerte_mail.tijdstip(datetime.datetime(2026, 12, 3, 23, 30, tzinfo=u)), "4 december 2026 om 00:30 uur")
        self.assertEqual(offerte_mail.tijdstip(datetime.datetime(2026, 7, 1, 10, 0, tzinfo=u)), "1 juli 2026 om 12:00 uur")

    def test_geen_sleutel_in_pagina(self):
        t = self.c.get("/").get_data(as_text=True)
        for v in ENV.values():
            if v != ENV["QUOTE_EMAIL_TO"]: self.assertNotIn(v, t)
        self.assertEqual(self.c.get("/offerte").status_code, 302)


if __name__ == "__main__":
    unittest.main()

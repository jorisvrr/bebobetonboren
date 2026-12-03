/* BEBO - offerteformulier versturen zonder de pagina te verlaten.
   - De knop gaat op slot tijdens het versturen (geen dubbele aanvraag).
   - Pas naar de bedankpagina als de server meldt dat de mail is aangenomen.
   - Bij een fout blijft alles ingevuld staan, met een duidelijke melding.
   Zonder JavaScript werkt het formulier gewoon via de server. */
(function () {
  'use strict';

  var form = document.getElementById('offerteForm');
  var melding = document.getElementById('offerteFout');
  if (!form || !melding || !window.fetch || !window.FormData) return;

  var knop = form.querySelector('button[type="submit"]');
  var knopTekst = knop.innerHTML;
  var bezig = false;
  var MISLUKT = 'Het versturen is niet gelukt. Je gegevens staan er nog: controleer je verbinding ' +
    'en probeer het opnieuw, of bel ons op 010-3220232.';

  function slot(aan) {
    bezig = aan;
    knop.disabled = aan;
    form.setAttribute('aria-busy', aan ? 'true' : 'false');
    if (aan) knop.textContent = 'Versturen...'; else knop.innerHTML = knopTekst;
  }

  function wis() {
    melding.hidden = true;
    Array.prototype.forEach.call(form.querySelectorAll('[aria-invalid]'), function (v) {
      v.removeAttribute('aria-invalid');
    });
  }

  function fout(tekst, veldnaam) {
    melding.textContent = tekst || MISLUKT;
    melding.hidden = false;
    var veld = veldnaam && document.getElementById(veldnaam);
    if (veld) { veld.setAttribute('aria-invalid', 'true'); veld.focus(); }
    else melding.scrollIntoView({ block: 'center' });
  }

  form.addEventListener('submit', function (e) {
    e.preventDefault();
    if (bezig) return;
    wis();
    slot(true);
    var stop = window.AbortController ? new AbortController() : null;
    var klok = setTimeout(function () { if (stop) stop.abort(); }, 25000);
    fetch(form.action, {
      method: 'POST',
      body: new URLSearchParams(new FormData(form)),
      headers: { 'X-Requested-With': 'fetch' },
      credentials: 'same-origin',
      signal: stop ? stop.signal : undefined
    }).then(function (r) { return r.json(); }).then(function (d) {
      clearTimeout(klok);
      if (d && d.ok === true && d.id) { window.location.assign(d.naar || '/bedankt'); return; }
      if (d && d.kaartje) form.elements.kaartje.value = d.kaartje;
      slot(false);
      fout(d && d.melding, d && d.veld);
    }).catch(function () {
      clearTimeout(klok);
      slot(false);
      fout(MISLUKT);
    });
  });

  // terug via de browserknop: knop weer gewoon bruikbaar
  window.addEventListener('pageshow', function () { slot(false); });
})();

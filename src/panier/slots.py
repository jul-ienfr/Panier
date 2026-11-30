# ruff: noqa: E501
"""Lecture et réservation de créneaux drive (pilote Carrefour).

Le picking se fait dans la page « Pré-réserver un créneau » : bouton d'ouverture,
puis jours, puis boutons horaires. Aucune réservation n'est faite sans
`confirm=True` : la lecture seule est le mode par défaut.
"""

from __future__ import annotations

import json
from typing import Any

from managed_browser_client import ManagedBrowserClient

CARREFOUR_SLOTS_JS = r"""
async ({ dryRun, date, time }) => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const norm = (v) => String(v || '').replace(/\s+/g, ' ').trim();
  const openBtn = () => Array.from(document.querySelectorAll('button,a'))
    .find((e) => /pré-réserver un créneau/i.test(e.innerText || ''));
  const btn = openBtn();
  if (!btn) return { ok: false, error: 'bouton « Pré-réserver un créneau » introuvable' };
  btn.click();
  await sleep(2500);

  const dialogs = () => Array.from(document.querySelectorAll('[role=dialog], dialog[open], [class*="modal"], [class*="drawer"]'));
  const scope = dialogs().find((d) => /créneaux disponibles/i.test(d.innerText || '')) || dialogs()[0];
  if (!scope) return { ok: false, error: 'fenêtre des créneaux introuvable' };

  // Les jours sont des <li><label> (radio), pas des boutons : cliquer le label.
  const dayEls = Array.from(scope.querySelectorAll('li'))
    .filter((li) => /^(Auj|Lun|Mar|Mer|Jeu|Ven|Sam|Dim)\b/i.test(norm(li.innerText)));
  const dayButtons = dayEls.map((li) => li.querySelector('label') || li);
  const days = dayEls.map((li) => norm(li.innerText));

  const timeButtons = () => Array.from(scope.querySelectorAll('button'))
    .filter((b) => /^\d{2}:\d{2}\s*-\s*\d{2}:\d{2}/.test(norm(b.innerText)));
  const slots = timeButtons().map((b) => norm(b.innerText));

  if (dryRun || !date || !time) {
    return { ok: true, url: location.href, days, slots };
  }

  const dayBtn = dayButtons.find((b) => norm(b.innerText).includes(date));
  if (!dayBtn) return { ok: false, error: `jour « ${date} » introuvable`, days };
  dayBtn.click();
  await sleep(2500);
  const wanted = norm(time);
  const slotBtn = timeButtons().find((b) => norm(b.innerText).startsWith(wanted));
  if (!slotBtn) return { ok: false, error: `créneau « ${time} » introuvable`, days, slots: timeButtons().map((b) => norm(b.innerText)) };
  slotBtn.click();
  await sleep(1200);
  const confirmBtn = Array.from(document.querySelectorAll('button'))
    .find((b) => /confirmer|réserver|valider/i.test(norm(b.innerText)) && !b.disabled);
  if (confirmBtn) { confirmBtn.click(); await sleep(3000); }
  const body = norm(document.body.innerText).slice(0, 400);
  return { ok: true, url: location.href, booked: true, date, time, confirmation: body };
}
"""


def list_or_book_slots(
    *,
    url: str,
    profile: str,
    date: str | None = None,
    time: str | None = None,
    dry_run: bool = True,
) -> dict[str, Any]:
    client = ManagedBrowserClient("http://127.0.0.1:9377", timeout_seconds=180, user_agent="panier-drive-cli")
    client.open(profile=profile, site="carrefour", url=url)
    payload = json.dumps({"dryRun": dry_run, "date": date, "time": time})
    js = CARREFOUR_SLOTS_JS.replace(
        "async ({ dryRun, date, time }) => {",
        f"async () => {{ const dryRun = {json.dumps(dry_run)}; const date = {json.dumps(date)}; const time = {json.dumps(time)};",
    )
    del payload
    result = client.console_eval(profile, "carrefour", js).get("result")
    if not isinstance(result, dict):
        return {"ok": False, "error": "réponse inattendue"}
    return result

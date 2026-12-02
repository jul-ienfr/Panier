# ruff: noqa: E501
"""Lecture et réservation de créneaux drive.

Deux lecteurs cohabitent :

- **Carrefour** : sélecteur validé en live (bouton « Pré-réserver un créneau »,
  jours en `<li><label>`, boutons horaires `HH:MM - HH:MM`).
- **Générique** (Leclerc, Super U, Auchan, Intermarché) : découverte par texte
  (bouton d'ouverture, jours, plages horaires). Il ne clique rien en lecture
  seule et rend `note` quand aucun sélecteur n'est trouvé — signe d'une session
  non connectée plutôt que d'un faux « 0 créneau ».

Aucune réservation n'est faite sans `dry_run=False` : la lecture est le défaut.
"""

from __future__ import annotations

import json
from dataclasses import dataclass
from typing import Any

from managed_browser_client import ManagedBrowserClient


@dataclass(frozen=True)
class SlotStore:
    """Lecteur de créneaux d'une enseigne."""

    site: str
    js: str
    validated_live: bool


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

GENERIC_SLOTS_JS = r"""
/* panier-generic-slots */
async ({ dryRun, date, time }) => {
  const sleep = (ms) => new Promise((r) => setTimeout(r, ms));
  const norm = (v) => String(v || '').replace(/\s+/g, ' ').trim();
  const textOf = (el) => norm(el?.innerText || el?.textContent || '');
  const disabled = (el) => Boolean(el.disabled)
    || el.getAttribute?.('aria-disabled') === 'true'
    || Boolean(el.closest?.('[aria-disabled="true"]'));
  const openRe = /(pr[eé]r[eé]server|r[eé]server|choisir|voir|modifier).{0,24}cr[eé]neau|cr[eé]neaux?\s+(de\s+)?(retrait|drive|livraison)/i;
  const timeRe = /\b\d{1,2}\s*[:h]\s*\d{2}\b/;
  // Un « jour » est un mot de jour suivi d'une date (ou seul), jamais un
  // libellé de navigation du type « Jeu Courses U » qui matchait le préfixe.
  const dayWordRe = /^(auj|aujourd'?hui|demain|lundi|mardi|mercredi|jeudi|vendredi|samedi|dimanche|lun|mar|mer|jeu|ven|sam|dim)\.?\b/i;
  const monthWordRe = /^\d{1,2}\s+(janv|f[eé]vr|mars|avr|mai|juin|juil|ao[uû]t|sept|oct|nov|d[eé]c)/i;
  const isDay = (text) => {
    const match = text.match(dayWordRe);
    if (match) {
      const rest = text.slice(match[0].length).trim();
      return rest === '' || /^\d{1,2}\b/.test(rest);
    }
    return monthWordRe.test(text);
  };
  const batchProof = /just a moment|un instant|v[ée]rifiez que vous [eê]tes (un )?humain|access denied|acc[eè]s refus[ée]/i;
  const clickable = (root) => Array.from((root || document).querySelectorAll(
    'button, a, [role=button], [role=radio], label, li'
  )).filter((el) => !disabled(el));

  // 1. Ouvrir le sélecteur si un bouton dédié existe (sinon on lit la page).
  let opened = false;
  for (const el of clickable(document)) {
    if (openRe.test(textOf(el))) { el.click(); opened = true; await sleep(2500); break; }
  }

  // 2. Périmètre : fenêtre des créneaux si présente, sinon la page entière.
  const dialogs = Array.from(document.querySelectorAll(
    '[role=dialog], dialog[open], [class*="modal" i], [class*="drawer" i]'
  ));
  const scope = dialogs.find((d) => /cr[eé]neau/i.test(textOf(d))) || document.body;

  // Une page d'interstitiel (Cloudflare « Just a moment… », captcha) n'expose
  // aucun créneau : le dire plutôt que de rendre une liste vide trompeuse.
  const pageHead = String(document.title || '') + ' ' + textOf(document.body).slice(0, 2000);
  if (batchProof.test(pageHead)
      || Boolean(document.querySelector('iframe[src*=captcha-delivery], #datadome-captcha, .datadome-captcha, [id*=dd-captcha]'))) {
    return {
      ok: false,
      url: location.href,
      blocked_by: 'anti_bot_challenge',
      error: 'challenge anti-bot/captcha détecté (session non connectée ou trop fraîche)',
    };
  }

  const collect = (matcher, maxLen) => {
    const seen = new Set();
    const out = [];
    for (const el of clickable(scope)) {
      const text = textOf(el);
      if (!text || text.length > maxLen) continue;
      const matched = typeof matcher === 'function' ? matcher(text) : matcher.test(text);
      if (!matched) continue;
      const key = text.toLowerCase();
      if (seen.has(key)) continue;
      seen.add(key);
      out.push({ el, text });
    }
    return out;
  };
  const dayRows = () => collect({ test: isDay }, 60);
  const slotRows = () => collect(timeRe, 60);

  const days = dayRows().map((row) => row.text);
  const slots = slotRows().map((row) => row.text);

  if (dryRun || !date || !time) {
    const bodyText = norm(document.body?.innerText || '');
    const login = /wamlogininter|espaceclient-login|connexion\.aspx|se connecter|identifiez-vous|mon compte/i.test(
      location.href + ' ' + norm(document.title || '')
    );
    const errorPage = /page d'erreur|n'a pas pu [eê]tre trouv[ée]e|erreur 404|404 not found/i.test(
      norm(document.title || '') + ' ' + bodyText.slice(0, 600)
    );
    let note = null;
    if (!days.length && !slots.length) {
      if (errorPage) {
        note = "page magasin introuvable : l'URL du drive est invalide (vérifier store_urls du foyer)";
      } else if (login) {
        note = 'session non connectée : les créneaux ne sont lisibles qu\'après connexion au compte du drive';
      } else if (!opened) {
        note = "aucun bouton de créneaux sur cette page (le sélecteur de retrait est peut-être sur la page panier, après connexion)";
      } else {
        note = 'sélecteur ouvert mais aucun créneau affiché';
      }
    }
    return {
      ok: !errorPage,
      url: location.href,
      opened,
      days,
      slots,
      note,
      blocked_by: login ? 'login_required' : null,
    };
  }

  const wantedDate = norm(date).toLowerCase();
  const dayRow = dayRows().find((row) => {
    const text = row.text.toLowerCase();
    return text.includes(wantedDate) || wantedDate.includes(text);
  });
  if (!dayRow) return { ok: false, error: `jour « ${date} » introuvable`, days, slots };
  dayRow.el.click();
  await sleep(2500);

  const wantedTime = norm(time);
  const slotRow = slotRows().find(
    (row) => row.text.startsWith(wantedTime) || row.text.includes(wantedTime)
  );
  if (!slotRow) {
    return {
      ok: false,
      error: `créneau « ${time} » introuvable`,
      days,
      slots: slotRows().map((row) => row.text),
    };
  }
  slotRow.el.click();
  await sleep(1200);

  const confirm = Array.from(document.querySelectorAll('button, [role=button]'))
    .find((el) => !disabled(el) && /confirmer|r[eé]server|valider/i.test(textOf(el)));
  if (!confirm) {
    return {
      ok: true,
      url: location.href,
      booked: false,
      days,
      slots,
      note: 'créneau sélectionné, bouton de confirmation introuvable',
    };
  }
  confirm.click();
  await sleep(3000);
  return {
    ok: true,
    url: location.href,
    booked: true,
    date,
    time,
    confirmation: textOf(document.body).slice(0, 400),
  };
}
"""

SLOT_STORES: dict[str, SlotStore] = {
    "carrefour": SlotStore(site="carrefour", js=CARREFOUR_SLOTS_JS, validated_live=True),
    "leclerc": SlotStore(site="leclerc", js=GENERIC_SLOTS_JS, validated_live=False),
    "superu": SlotStore(site="superu", js=GENERIC_SLOTS_JS, validated_live=False),
    "auchan": SlotStore(site="auchan", js=GENERIC_SLOTS_JS, validated_live=False),
    "intermarche": SlotStore(site="intermarche", js=GENERIC_SLOTS_JS, validated_live=False),
}

_STORE_ALIASES = {
    "super u": "superu",
    "courses u": "superu",
    "coursesu": "superu",
    "u drive": "superu",
    "intermarché": "intermarche",
}


def slot_store_names() -> list[str]:
    """Enseignes acceptées par `panier drive slots`."""
    return sorted(SLOT_STORES)


def slot_store_info(store: str) -> SlotStore:
    """Lecteur d'une enseigne ; `ValueError` explicite si elle est inconnue."""
    key = store.strip().lower()
    key = _STORE_ALIASES.get(key, key)
    config = SLOT_STORES.get(key)
    if config is None:
        raise ValueError(
            f"enseigne sans lecture de créneaux: {store!r} "
            f"(connues : {', '.join(slot_store_names())})"
        )
    return config


def list_or_book_slots(
    *,
    store: str = "carrefour",
    url: str,
    profile: str,
    date: str | None = None,
    time: str | None = None,
    dry_run: bool = True,
) -> dict[str, Any]:
    """Liste (ou réserve) les créneaux d'une enseigne ; lecture seule par défaut."""
    config = slot_store_info(store)
    client = ManagedBrowserClient(
        "http://127.0.0.1:9377", timeout_seconds=180, user_agent="panier-drive-cli"
    )
    client.open(profile=profile, site=config.site, url=url)
    js = config.js.replace(
        "async ({ dryRun, date, time }) => {",
        f"async () => {{ const dryRun = {json.dumps(dry_run)}; const date = {json.dumps(date)}; const time = {json.dumps(time)};",
    )
    result = client.console_eval(profile, config.site, js).get("result")
    if not isinstance(result, dict):
        return {"ok": False, "error": "réponse inattendue"}
    return result

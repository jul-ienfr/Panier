from __future__ import annotations

import base64
import json
import re
from dataclasses import asdict, dataclass
from datetime import UTC, datetime
from pathlib import Path
from urllib.parse import quote_plus
from uuid import uuid4

import yaml

from panier.drive import DEFAULT_LECLERC_STORE_URL, leclerc_store_base_url
from panier.models import StoreOffer, normalize_name


@dataclass(frozen=True)
class CartLine:
    store: str
    item: str
    product: str
    quantity: int = 1
    url: str | None = None
    search_url: str | None = None
    status: str = "offer_collected"


def cart_line_from_dict(data: dict) -> CartLine:
    return CartLine(
        store=str(data.get("store") or ""),
        item=str(data.get("item") or ""),
        product=str(data.get("product") or data.get("item") or ""),
        quantity=int(data.get("quantity") or 1),
        url=data.get("url") or None,
        search_url=data.get("search_url") or None,
        status=str(data.get("status") or "offer_collected"),
    )


@dataclass(frozen=True)
class CartRun:
    id: str
    action: str
    dry_run: bool
    grouped_lines: dict[str, list[CartLine]]
    results: dict[str, dict]
    created_at: str

    def to_dict(self) -> dict:
        return {
            "id": self.id,
            "action": self.action,
            "dry_run": self.dry_run,
            "created_at": self.created_at,
            "stores": sorted(self.grouped_lines),
            "grouped_lines": {
                store: [asdict(line) for line in lines]
                for store, lines in sorted(self.grouped_lines.items())
            },
            "results": self.results,
        }


LECLERC_DRIVE_BASE_URL = DEFAULT_LECLERC_STORE_URL


def store_search_url(store: str, query: str) -> str:
    normalized = normalize_name(store)
    encoded = quote_plus(query)
    if normalized == "leclerc":
        return f"{leclerc_store_base_url()}/recherche.aspx?TexteRecherche={encoded}&tri=1"
    if normalized == "auchan":
        return f"https://www.auchan.fr/recherche?text={encoded}"
    if normalized == "carrefour":
        return f"https://www.carrefour.fr/s?q={encoded}"
    if normalized == "intermarche":
        return f"https://www.intermarche.com/recherche/{encoded}"
    if normalized == "superu":
        return f"https://www.coursesu.com/recherche?q={encoded}"
    return ""


def store_cart_url(store: str) -> str:
    normalized = normalize_name(store)
    if normalized == "leclerc":
        return f"{leclerc_store_base_url()}/detail-panier.aspx"
    if normalized == "auchan":
        # Verifie en live le 2026-12-03 : /panier renvoie une page 404 Auchan ;
        # le panier reel est le tunnel /checkout/cart/.
        return "https://www.auchan.fr/checkout/cart/"
    if normalized == "carrefour":
        return "https://www.carrefour.fr/cart"
    if normalized == "superu":
        return "https://www.coursesu.com/panier"
    return ""


CART_REMOVE_EVAL_JS = r"""
async ({ item, product, quantity, dryRun }) => {
  /* ruff: noqa: E501 */
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const norm = (value) => String(value || '')
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .replace(/\s+/g, ' ')
    .trim()
    .toLowerCase();
  const wanted = norm(product || item);
  const href = location.href || '';
  const title = document.title || '';
  const bodyHead = (document.body?.innerText || '').slice(0, 2000);
  const htmlHead = (document.documentElement?.outerHTML || '').slice(0, 20000);
  const challengeHost = /captcha-delivery/i.test(href)
    || /captcha-delivery\.com/i.test(htmlHead)
    || /verify you are (a )?human|etes un robot|protection anti-robot/i.test(title + ' ' + bodyHead)
    || Boolean(document.querySelector('iframe[src*=captcha-delivery], #datadome-captcha, .datadome-captcha, [id*=dd-captcha]'));
  if (challengeHost) {
    return { item, product, url: location.href, catalog_found: false, removable: false, removed: false, blocked_by: 'anti-bot', error: 'Blocage anti-bot détecté' };
  }
  const wantedTokens = wanted.split(/[^a-z0-9]+/).filter((token) => token.length >= 3);
  const textOf = (node) => norm(node?.innerText || node?.textContent || '');
  const cartText = () => {
    const cart = document.querySelector('.header-cart, a[aria-label*="panier" i], [class*="header-cart"], [class*="cart" i]');
    return (cart?.innerText || cart?.textContent || '').replace(/\s+/g, ' ').trim();
  };
  const nodes = Array.from(document.querySelectorAll(
    '.product-thumbnail, [class*=product-thumbnail], [data-testid*=product], [class*=product], [class*=Product], article, li, .liWCRS310_Product'
  ));
  const scored = nodes
    .map((node) => {
      const text = textOf(node);
      if (!text || !/\d|€|supprimer|retirer|panier|drive/.test(text)) return null;
      const score = wantedTokens.reduce((total, token) => total + (text.includes(token) ? 1 : 0), 0);
      const exact = wanted && text.includes(wanted);
      return { node, text, score: exact ? score + 5 : score };
    })
    .filter(Boolean)
    .sort((a, b) => b.score - a.score);
  const card = scored.find((entry) => entry.score > 0)?.node || null;
  const catalogFound = Boolean(card);
  const visibleText = card ? (card.innerText || card.textContent || '').replace(/\s+/g, ' ').trim() : '';
  const controls = card ? Array.from(card.querySelectorAll('button, a, input[type=button], input[type=submit], [role=button]')) : [];
  const removeButton = controls.find((el) => {
    const label = [el.innerText, el.textContent, el.getAttribute?.('aria-label'), el.getAttribute?.('title'), el.value]
      .filter(Boolean).join(' ');
    const disabled = el.disabled || el.getAttribute?.('aria-disabled') === 'true' || el.closest?.('[aria-disabled=true]');
    if (disabled) return false;
    if (/ajouter|add|paiement|payer|commande|commander|valider|checkout|livraison/i.test(label)) return false;
    return /supprimer|retirer|remove|moins|less|enlever/i.test(label);
  });
  const removable = Boolean(removeButton);
  const beforeCart = cartText();
  let clicked = false;
  let error = null;
  if (removable && !dryRun) {
    try {
      removeButton.scrollIntoView({ block: 'center', inline: 'center' });
      await sleep(150);
      for (let i = 0; i < Math.max(1, Number(quantity || 1)); i += 1) {
        if (i > 0) await sleep(500);
        removeButton.click();
        clicked = true;
      }
      await sleep(1800);
    } catch (err) {
      error = err?.message || String(err);
    }
  }
  const afterCart = cartText();
  return {
    item,
    product,
    url: location.href,
    catalog_found: catalogFound,
    removable,
    removed: clicked && !error,
    clicked,
    changed_after_click: beforeCart !== afterCart,
    before_cart: beforeCart,
    after_cart: afterCart,
    button_label: removeButton ? (removeButton.innerText || removeButton.textContent || removeButton.getAttribute?.('aria-label') || removeButton.value || '').trim() : '',
    visible_text: visibleText.slice(0, 500),
    blocked_by: challengeHost ? 'anti-bot' : null,
    error,
  };
}
"""


AUCHAN_CART_REMOVE_EVAL_JS = r"""
async ({ item, product, quantity, dryRun }) => {
  /* ruff: noqa: E501 */
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const norm = (value) => String(value || '')
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .replace(/\s+/g, ' ')
    .trim()
    .toLowerCase();
  const wanted = norm(product || item);
  const wantedTokens = wanted.split(/[^a-z0-9]+/).filter((token) => token.length >= 3);
  const textOf = (node) => norm(node?.innerText || node?.textContent || '');
  const cartText = () => {
    const cart = document.querySelector('.header-cart, a[aria-label*="panier" i], [class*="header-cart"]');
    return (cart?.innerText || cart?.textContent || '').replace(/\s+/g, ' ').trim();
  };
  const nodes = Array.from(document.querySelectorAll(
    '.product-thumbnail, [class*=product-thumbnail], [data-testid*=product], [class*=product], [class*=Product], article, li'
  ));
  const scored = nodes
    .map((node) => {
      const text = textOf(node);
      if (!text || !/\d|€|supprimer|retirer|panier|drive/.test(text)) return null;
      const score = wantedTokens.reduce((total, token) => total + (text.includes(token) ? 1 : 0), 0);
      const exact = wanted && text.includes(wanted);
      return { node, text, score: exact ? score + 5 : score };
    })
    .filter(Boolean)
    .sort((a, b) => b.score - a.score);
  const card = scored.find((entry) => entry.score > 0)?.node || null;
  const catalogFound = Boolean(card);
  const visibleText = card ? (card.innerText || card.textContent || '').replace(/\s+/g, ' ').trim() : '';
  const controls = card ? Array.from(card.querySelectorAll('button, a, input[type=button], input[type=submit], [role=button]')) : [];
  const removeButton = controls.find((el) => {
    const label = [el.innerText, el.textContent, el.getAttribute?.('aria-label'), el.getAttribute?.('title'), el.value]
      .filter(Boolean).join(' ');
    const disabled = el.disabled || el.getAttribute?.('aria-disabled') === 'true' || el.closest?.('[aria-disabled=true]');
    if (disabled) return false;
    if (/ajouter|add|paiement|payer|commande|commander|valider|checkout|livraison/i.test(label)) return false;
    return /supprimer|retirer|remove|moins|less/i.test(label);
  });
  const removable = Boolean(removeButton);
  const beforeCart = cartText();
  let clicked = false;
  let error = null;
  if (removable && !dryRun) {
    try {
      removeButton.scrollIntoView({ block: 'center', inline: 'center' });
      await sleep(150);
      for (let i = 0; i < Math.max(1, Number(quantity || 1)); i += 1) {
        if (i > 0) await sleep(500);
        removeButton.click();
        clicked = true;
      }
      await sleep(1800);
    } catch (err) {
      error = err?.message || String(err);
    }
  }
  const afterCart = cartText();
  return {
    item,
    product,
    url: location.href,
    catalog_found: catalogFound,
    removable,
    removed: clicked && !error,
    clicked,
    changed_after_click: beforeCart !== afterCart,
    before_cart: beforeCart,
    after_cart: afterCart,
    button_label: removeButton ? (removeButton.innerText || removeButton.textContent || removeButton.getAttribute?.('aria-label') || removeButton.value || '').trim() : '',
    visible_text: visibleText.slice(0, 500),
    error,
  };
}
"""


AUCHAN_CART_ADD_EVAL_JS = r"""
async ({ item, product, quantity, dryRun }) => {
  /* ruff: noqa: E501 */
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const norm = (value) => String(value || '')
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .replace(/\s+/g, ' ')
    .trim()
    .toLowerCase();
  const wanted = norm(product || item);
  const wantedTokens = wanted.split(/[^a-z0-9]+/).filter((token) => token.length >= 3);
  const textOf = (node) => norm(node?.innerText || node?.textContent || '');
  const cartText = () => {
    const cart = document.querySelector('.header-cart, a[aria-label*="panier" i], [class*="header-cart"]');
    return (cart?.innerText || cart?.textContent || '').replace(/\s+/g, ' ').trim();
  };
  const nodes = Array.from(document.querySelectorAll(
    '.product-thumbnail, [class*=product-thumbnail], [data-testid*=product], [class*=product], [class*=Product], article, li'
  ));
  const scored = nodes
    .map((node) => {
      const text = textOf(node);
      if (!text || !/\d|€|ajouter|panier|drive/.test(text)) return null;
      const score = wantedTokens.reduce((total, token) => total + (text.includes(token) ? 1 : 0), 0);
      const exact = wanted && text.includes(wanted);
      return { node, text, score: exact ? score + 5 : score };
    })
    .filter(Boolean)
    .sort((a, b) => b.score - a.score);
  const card = scored.find((entry) => entry.score > 0)?.node || null;
  const catalogFound = Boolean(card);
  const visibleText = card ? (card.innerText || card.textContent || '').replace(/\s+/g, ' ').trim() : '';
  const controls = card ? Array.from(card.querySelectorAll('button, a, input[type=button], input[type=submit], [role=button]')) : [];
  const addButton = controls.find((el) => {
    const label = [el.innerText, el.textContent, el.getAttribute?.('aria-label'), el.getAttribute?.('title'), el.value]
      .filter(Boolean).join(' ');
    const disabled = el.disabled || el.getAttribute?.('aria-disabled') === 'true' || el.closest?.('[aria-disabled=true]');
    if (disabled) return false;
    if (/supprimer|retirer|less|moins|bient[oô]t\s+disponible|indisponible|rupture/i.test(label)) return false;
    if (/paiement|payer|commande|commander|valider|checkout|livraison/i.test(label)) return false;
    return /ajouter.*panier|panier/i.test(label);
  });
  const addable = Boolean(addButton);
  const beforeCart = cartText();
  let clicked = false;
  let error = null;
  if (addable && !dryRun) {
    try {
      addButton.scrollIntoView({ block: 'center', inline: 'center' });
      await sleep(150);
      for (let i = 0; i < Math.max(1, Number(quantity || 1)); i += 1) {
        if (i > 0) await sleep(500);
        addButton.click();
        clicked = true;
      }
      await sleep(1800);
    } catch (err) {
      error = err?.message || String(err);
    }
  }
  const afterCart = cartText();
  return {
    item,
    product,
    url: location.href,
    catalog_found: catalogFound,
    addable,
    inserted: clicked && !error,
    clicked,
    changed_after_click: beforeCart !== afterCart,
    before_cart: beforeCart,
    after_cart: afterCart,
    button_label: addButton ? (addButton.innerText || addButton.textContent || addButton.getAttribute?.('aria-label') || addButton.value || '').trim() : '',
    visible_text: visibleText.slice(0, 500),
    error,
  };
}
"""


CART_STATUS_EVAL_JS = r"""
async ({ expected = [], store = null }) => {
  const norm = (value) => String(value || '')
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .replace(/\s+/g, ' ')
    .trim()
    .toLowerCase();
  const tokens = (value) => norm(value).split(/[^a-z0-9]+/).filter((token) => token.length >= 3);
  const textOf = (node) => (node?.innerText || node?.textContent || '').replace(/\s+/g, ' ').trim();
  // Le libellé du bouton de compte peut être porté par un contrôle dont
  // innerText ne l'expose pas (mesuré sur Courses U : bouton « Se connecter »).
  const controlsText = Array.from(document.querySelectorAll('button, a, [role="button"]'))
    .map((e) => [e.innerText || e.textContent || '', e.getAttribute('aria-label') || ''].join(' '))
    .join(' ');
  const pageText = [document.title || '', document.body?.innerText || '', controlsText].join(' ').slice(0, 8000);
  // Session déconnectée : un appel à se connecter est visible et rien ne montre
  // un compte connecté (nom affiché ou déconnexion). Sans cela, un panier vide
  // montré à un visiteur anonyme passait pour lisible et la session était
  // déclarée « connectée » (mesuré sur Leclerc, Carrefour et Courses U).
  const loginCta = /\b(me connecter|se connecter|connectez-vous|identifiez-vous|s['’]identifier|cr[ée]er (mon|un) compte)\b/i.test(pageText);
  const loggedInHint = /\bbonjour\s+[a-zà-ÿ][a-zà-ÿ'’-]{1,30}|\b(me |se )?d[ée]connect(er|ez|ion)\b/i.test(pageText);
  const loginRequiredFromPage = loginCta && !loggedInHint;
  const antiBot = /captcha-delivery|datadome|captcha|robot|verification/i.test(pageText);
  const blockedBy = antiBot ? 'anti_bot_challenge' : loginRequiredFromPage ? 'login_required' : null;

  // Carrefour : le panier réel est un drawer sur la page drive/magasin.
  // /cart renvoie une page d'erreur ; on lit donc le drawer si présent.
  const normalizedStore = norm(store || '');
  if (normalizedStore === 'carrefour') {
    const drawer = document.querySelector('.basket-panel__drawer, [class*="basket-panel__drawer"]');
    const drawerText = textOf(drawer);
    const visibleDrawerText = drawerText.slice(0, 1200);
    const loginRequired = /connectez-vous pour retrouver vos produits favoris|me connecter|creer mon compte/i.test(visibleDrawerText)
      && /votre panier est vide|panier est vide/i.test(visibleDrawerText);
    if (loginRequired) {
      return {
        ok: false,
        mode: 'read_only_cart_status',
        store,
        url: location.href,
        blocked_by: 'login_required',
        message: "session non connectée : le panier réel n'est pas lisible (drawer Carrefour)",
        counts: { expected: expected.length, actual_candidates: 0, matched: 0, unmatched_expected: expected.length },
        actual_lines: [],
        expected_matches: expected.map((line, index) => ({
          expected_index: index,
          item: line.item || '',
          product: line.product || '',
          expected_quantity: line.quantity || 1,
          matched: false,
          confidence: 'none',
          actual_index: null,
          actual_quantity: null,
          matched_tokens: [],
        })),
        visible_text_excerpt: visibleDrawerText.slice(0, 320),
      };
    }
    if (!drawer) {
      return {
        ok: false,
        mode: 'read_only_cart_status',
        store,
        url: location.href,
        blocked_by: 'cart_unavailable',
        message: "drawer panier Carrefour non ouvert",
        counts: { expected: expected.length, actual_candidates: 0, matched: 0, unmatched_expected: expected.length },
        actual_lines: [],
        expected_matches: [],
      };
    }
    const emptyDrawer = /votre panier est vide|panier est vide/i.test(visibleDrawerText);
    const root = drawer;
    const selector = '[data-testid*="cart" i], [data-testid*="basket" i], [data-testid*="product" i], [class*="cart-item" i], [class*="basket-item" i], [class*="product-item" i], [class*="CartItem" i], article, li';
    const seen = new Set();
    const actualLines = (emptyDrawer ? [] : Array.from(root.querySelectorAll(selector))).map((node) => {
      const text = textOf(node);
      if (!text || text.length < 8 || !/[0-9]|€|eur|supprimer|retirer|quantit/i.test(text)) return null;
      if (/(?:^|\s)(mon panier|votre panier est vide|me connecter|creer mon compte|profitez de toutes nos promos)(?:\s|$)/i.test(text)
          && !/[0-9]+,[0-9]{2}\s*€/.test(text)) return null;
      const key = text.slice(0, 240);
      if (seen.has(key)) return null;
      seen.add(key);
      const normalized = norm(text);
      const quantityMatch = text.match(/(?:quantit[eé]\s*:?\s*|x\s*)(\d{1,3})/i)
        || text.match(/\b(\d{1,3})\s*(?:article|produit)/i);
      return {
        text: text.slice(0, 280),
        normalized,
        quantity: quantityMatch ? Number(quantityMatch[1]) : null,
        tokens: tokens(text),
      };
    }).filter(Boolean).slice(0, 60);

    const expectedMatches = expected.map((line, index) => {
      const wanted = tokens([line.product, line.item].filter(Boolean).join(' '));
      let best = null;
      for (let actualIndex = 0; actualIndex < actualLines.length; actualIndex += 1) {
        const actual = actualLines[actualIndex];
        const matchedTokens = wanted.filter((token) => actual.tokens.includes(token) || actual.normalized.includes(token));
        const score = wanted.length ? matchedTokens.length / wanted.length : 0;
        if (!best || score > best.score) best = { actualIndex, score, matchedTokens };
      }
      const confidence = !best || best.score === 0 ? 'none' : best.score >= 0.75 ? 'high' : 'low';
      const actual = best && best.score > 0 ? actualLines[best.actualIndex] : null;
      return {
        expected_index: index,
        item: line.item || '',
        product: line.product || '',
        expected_quantity: line.quantity || 1,
        matched: Boolean(actual) && confidence !== 'none',
        confidence,
        actual_index: actual ? best.actualIndex : null,
        actual_quantity: actual ? actual.quantity : null,
        matched_tokens: best ? best.matchedTokens : [],
      };
    });
    return {
      ok: !blockedBy,
      mode: 'read_only_cart_status',
      store,
      url: location.href,
      blocked_by: blockedBy,
      counts: {
        expected: expected.length,
        actual_candidates: actualLines.length,
        matched: expectedMatches.filter((match) => match.matched).length,
        unmatched_expected: expectedMatches.filter((match) => !match.matched).length,
      },
      actual_lines: actualLines.map(({ tokens: _tokens, normalized: _normalized, ...line }) => line),
      expected_matches: expectedMatches,
      visible_text_excerpt: visibleDrawerText.slice(0, 320) || pageText.slice(0, 320),
      // Minimum de commande : « Plus que 12,00 € pour compléter la commande »
      // avec un sous-total de 3,00 € ⇒ minimum 15,00 €. Mesuré, pas déclaré.
      ...(() => {
        // Le drawer est parfois vide au moment de la lecture (rendu différé) :
        // la phrase est alors dans le texte de page. On cherche dans les deux.
        const texte = `${visibleDrawerText} ${pageText}`;
        const reste = texte.match(/plus que\s*([\d]+[.,][\d]{2})\s*€\s*pour compl[eé]ter/i);
        const sous = texte.match(/sous-total\s*([\d]+[.,][\d]{2})\s*€/i);
        if (!reste || !sous) return { min_order_eur: null, subtotal_eur: sous ? Number(sous[1].replace(',', '.')) : null };
        const resteNum = Number(reste[1].replace(',', '.'));
        const sousNum = Number(sous[1].replace(',', '.'));
        // Arrondi au centime : 3,00 + 12,00 = 15,00.
        return {
          min_order_eur: Math.round((sousNum + resteNum) * 100) / 100,
          subtotal_eur: sousNum,
        };
      })(),
    };
  }

  // Intermarché : panier en drawer <dialog id="mini-cart-id">, pas de page /panier.
  if (normalizedStore === 'intermarche') {
    const drawer = document.querySelector('dialog#mini-cart-id');
    const visible = textOf(drawer).slice(0, 1200);
    if (!drawer || !drawer.hasAttribute('open')) {
      return {
        ok: false,
        mode: 'read_only_cart_status',
        store,
        url: location.href,
        blocked_by: 'cart_unavailable',
        message: "drawer panier Intermarché non ouvert",
        counts: { expected: expected.length, actual_candidates: 0, matched: 0, unmatched_expected: expected.length },
        actual_lines: [],
        expected_matches: [],
      };
    }
    const emptyDrawer = /votre panier est vide/i.test(visible);
    const seen = new Set();
    const actualLines = (emptyDrawer ? [] : Array.from(drawer.querySelectorAll('li'))).map((node) => {
      const text = textOf(node);
      // Une ligne de panier porte « N Exemplaires dans le panier » ; les
      // vignettes de suggestion du drawer portent un prix mais pas ce libellé.
      if (!text || !/€/.test(text) || !/exemplaires?\s+dans\s+le\s+panier/i.test(text)) return null;
      const key = text.slice(0, 240);
      if (seen.has(key)) return null;
      seen.add(key);
      const quantityMatch = text.match(/(\d{1,3})\s*exemplaires?\s+dans\s+le\s+panier/i);
      return {
        text: text.slice(0, 280),
        normalized: norm(text),
        quantity: quantityMatch ? Number(quantityMatch[1]) : null,
        tokens: tokens(text),
      };
    }).filter(Boolean).slice(0, 60);

    const expectedMatches = expected.map((line, index) => {
      const wanted = tokens([line.product, line.item].filter(Boolean).join(' '));
      let best = null;
      for (let actualIndex = 0; actualIndex < actualLines.length; actualIndex += 1) {
        const actual = actualLines[actualIndex];
        const matchedTokens = wanted.filter((token) => actual.tokens.includes(token) || actual.normalized.includes(token));
        const score = wanted.length ? matchedTokens.length / wanted.length : 0;
        if (!best || score > best.score) best = { actualIndex, score, matchedTokens };
      }
      const confidence = !best || best.score === 0 ? 'none' : best.score >= 0.75 ? 'high' : 'low';
      const actual = best && best.score > 0 ? actualLines[best.actualIndex] : null;
      return {
        expected_index: index,
        item: line.item || '',
        product: line.product || '',
        expected_quantity: line.quantity || 1,
        matched: Boolean(actual) && confidence !== 'none',
        confidence,
        actual_index: actual ? best.actualIndex : null,
        actual_quantity: actual ? actual.quantity : null,
        matched_tokens: best ? best.matchedTokens : [],
      };
    });
    return {
      ok: !blockedBy,
      mode: 'read_only_cart_status',
      store,
      url: location.href,
      blocked_by: blockedBy,
      counts: {
        expected: expected.length,
        actual_candidates: actualLines.length,
        matched: expectedMatches.filter((match) => match.matched).length,
        unmatched_expected: expectedMatches.filter((match) => !match.matched).length,
      },
      actual_lines: actualLines.map(({ tokens: _tokens, normalized: _normalized, ...line }) => line),
      expected_matches: expectedMatches,
      visible_text_excerpt: visible.slice(0, 320),
    };
  }

  const root = document.querySelector('[class*="cart" i], [class*="panier" i], [data-testid*="cart" i], [data-testid*="basket" i], main') || document.body;
  const selector = '[data-testid*="cart" i], [data-testid*="basket" i], [data-testid*="product" i], [class*="cart" i], [class*="basket" i], [class*="panier" i], [class*="product" i], [class*="item" i], article, li';
  const seen = new Set();
  const actualLines = Array.from(root.querySelectorAll(selector)).map((node) => {
    const text = textOf(node);
    if (!text || text.length < 8 || !/[0-9]|€|eur|panier|supprimer|retirer|quantit/i.test(text)) return null;
    // Leclerc : gros formulaire ASP.NET -> le selecteur generique remonte aussi
    // les blocs de synthese (Total, Tickets, Mon panier, Parametrer cookies,
    // Detail panier, Epicerie). On ne garde que les lignes qui ressemblent a
    // un article : prix unitaire (x,xx € / kg|g|l|...) OU pas de mot-clef de synthese.
    if (/(?:^|\s)(total|tickets|param[eé]trer|mon panier|livraison|livr[eé]|valider|modifier|retour au magasin|detail panier|epicerie|épicerie)(?:\s|$)/i.test(text) && !/[0-9]+,[0-9]{2}\s*€\s*\/\s*(kg|g|l|cl|ml|piece|pi[eè]ce)/i.test(text)) return null;
    const key = text.slice(0, 240);
    if (seen.has(key)) return null;
    seen.add(key);
    const normalized = norm(text);
    const quantityMatch = text.match(/(?:quantit[eé]\s*:?\s*|x\s*)(\d{1,3})/i)
      || text.match(/\b(\d{1,3})\s*(?:article|produit)/i);
    return {
      text: text.slice(0, 280),
      normalized,
      quantity: quantityMatch ? Number(quantityMatch[1]) : null,
      tokens: tokens(text),
    };
  }).filter(Boolean).slice(0, 60);

  const expectedMatches = expected.map((line, index) => {
    const wanted = norm(line.product || line.item);
    const wantedTokens = tokens(wanted);
    const scored = actualLines.map((actual, actualIndex) => {
      const haystack = norm(actual.visible_text || actual.title);
      const tokenScore = wantedTokens.reduce((total, token) => total + (haystack.includes(token) ? 1 : 0), 0);
      const score = wanted && haystack.includes(wanted) ? tokenScore + 5 : tokenScore;
      return { actual_index: actualIndex, score, matched_tokens: wantedTokens.filter((token) => haystack.includes(token)) };
    }).sort((a, b) => b.score - a.score);
    const best = scored[0] || null;
    const matched = Boolean(best && best.score > 0);
    return {
      expected_index: index,
      item: line.item || '',
      product: line.product || '',
      expected_quantity: Number(line.quantity || 1),
      matched,
      confidence: !matched ? 'none' : best.score >= Math.max(3, wantedTokens.length) ? 'high' : 'low',
      actual_index: matched ? best.actual_index : null,
      actual_quantity: matched ? actualLines[best.actual_index]?.quantity : null,
      matched_tokens: matched ? best.matched_tokens : [],
    };
  });
  const headerCart = document.querySelector('.header-cart, a[aria-label*="panier" i], [class*="header-cart" i], [class*="cart" i]');
  return {
    ok: !blockedBy,
    mode: 'read_only_cart_status',
    store,
    url: location.href,
    title: document.title || '',
    blocked_by: blockedBy,
    cart_summary_text: textOf(headerCart).slice(0, 300),
    actual_lines: actualLines,
    expected_matches: expectedMatches,
    counts: {
      expected: expected.length,
      actual_candidates: actualLines.length,
      matched: expectedMatches.filter((line) => line.matched).length,
      unmatched_expected: expectedMatches.filter((line) => !line.matched).length,
    },
    side_effects: { clicked: false, forms_submitted: false, storage_written: false, network_intent: 'none_from_script' },
    errors: [],
  };
}
"""


def cart_run_dir(data_dir: Path) -> Path:
    return data_dir / "runs"


SAFE_CART_RUN_ID_RE = re.compile(r"^[A-Za-z0-9][A-Za-z0-9_.-]{0,127}$")


def validate_cart_run_id(run_id: str) -> str:
    if not SAFE_CART_RUN_ID_RE.fullmatch(run_id):
        raise ValueError("identifiant de run panier invalide")
    return run_id


def cart_run_path(data_dir: Path, run_id: str) -> Path:
    safe_run_id = validate_cart_run_id(run_id)
    base = cart_run_dir(data_dir).resolve()
    path = (base / f"{safe_run_id}.yaml").resolve()
    if base != path.parent:
        raise ValueError("identifiant de run panier hors dossier runs")
    return path


def new_cart_run_id() -> str:
    stamp = datetime.now(UTC).strftime("%Y%m%dT%H%M%S%fZ")
    return f"cart-{stamp}-{uuid4().hex[:8]}"


def save_cart_run(data_dir: Path, run: CartRun) -> Path:
    path = cart_run_path(data_dir, run.id)
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(
        yaml.safe_dump(run.to_dict(), allow_unicode=True, sort_keys=False), encoding="utf-8"
    )
    latest = cart_run_dir(data_dir) / "latest.txt"
    latest.write_text(run.id + "\n", encoding="utf-8")
    return path


def load_cart_run(data_dir: Path, run_id: str | None = None) -> CartRun:
    if run_id is None or run_id == "latest":
        latest = cart_run_dir(data_dir) / "latest.txt"
        if not latest.exists():
            raise FileNotFoundError("aucun run panier persistant")
        run_id = latest.read_text(encoding="utf-8").strip()
    try:
        path = cart_run_path(data_dir, run_id)
    except ValueError as exc:
        raise FileNotFoundError(str(exc)) from exc
    if not path.exists():
        raise FileNotFoundError(f"run panier introuvable: {run_id}")
    data = yaml.safe_load(path.read_text(encoding="utf-8")) or {}
    grouped = {
        str(store): [cart_line_from_dict(line) for line in (lines or [])]
        for store, lines in (data.get("grouped_lines") or {}).items()
    }
    return CartRun(
        id=str(data.get("id") or run_id),
        action=str(data.get("action") or "add"),
        dry_run=bool(data.get("dry_run", True)),
        grouped_lines=grouped,
        results=data.get("results") or {},
        created_at=str(data.get("created_at") or ""),
    )


def cart_status_expression(store: str, lines: list[CartLine]) -> str:
    payload = {"store": store, "expected": [asdict(line) for line in lines]}
    return f"({CART_STATUS_EVAL_JS})({json.dumps(payload, ensure_ascii=False)})"


def cart_sync_diff(store: str, desired: list[CartLine], status: dict) -> dict:
    raw_matches = status.get("expected_matches")
    matches: list = list(raw_matches) if isinstance(raw_matches, list) else []
    raw_actual = status.get("actual_lines")
    actual: list = list(raw_actual) if isinstance(raw_actual, list) else []
    used_actual = {
        m.get("actual_index") for m in matches if isinstance(m, dict) and m.get("matched")
    }
    operations = []
    for index, line in enumerate(desired):
        match = next(
            (m for m in matches if isinstance(m, dict) and m.get("expected_index") == index), None
        )
        if not match or not match.get("matched"):
            operations.append(
                {
                    "op": "add",
                    "item": line.item,
                    "product": line.product,
                    "desired_quantity": line.quantity,
                    "reason": "missing_from_cart",
                    "url": line.url,
                    "search_url": line.search_url,
                }
            )
            continue
        actual_qty = match.get("actual_quantity")
        if match.get("confidence") != "high":
            operations.append(
                {
                    "op": "ambiguous",
                    "item": line.item,
                    "product": line.product,
                    "reason": "low_confidence_match",
                    "confidence": match.get("confidence"),
                }
            )
        elif actual_qty is not None and int(actual_qty) != int(line.quantity):
            operations.append(
                {
                    "op": "update_quantity",
                    "item": line.item,
                    "product": line.product,
                    "desired_quantity": line.quantity,
                    "actual_quantity": actual_qty,
                    "delta": int(line.quantity) - int(actual_qty),
                    "actual_index": match.get("actual_index"),
                    "confidence": "high",
                }
            )
        else:
            operations.append(
                {
                    "op": "keep",
                    "item": line.item,
                    "product": line.product,
                    "desired_quantity": line.quantity,
                    "actual_quantity": actual_qty,
                    "actual_index": match.get("actual_index"),
                    "confidence": "high",
                }
            )
    for index, line in enumerate(actual):
        if index not in used_actual:
            operations.append(
                {
                    "op": "remove",
                    "actual_index": index,
                    "actual_title": line.get("title") or line.get("visible_text", "")[:120],
                    "actual_quantity": line.get("quantity"),
                    "reason": "not_in_desired_cart",
                }
            )
    blocked = bool(status.get("blocked_by"))
    ambiguous = any(op["op"] == "ambiguous" for op in operations)
    return {
        "ok": not blocked,
        "store": store,
        "mode": "cart_sync_diff",
        "source_status_url": status.get("url"),
        "summary": {
            "desired_count": len(desired),
            "actual_count": len(actual),
            "to_add_count": sum(1 for op in operations if op["op"] == "add"),
            "to_remove_count": sum(1 for op in operations if op["op"] == "remove"),
            "to_update_quantity_count": sum(
                1 for op in operations if op["op"] == "update_quantity"
            ),
            "unchanged_count": sum(1 for op in operations if op["op"] == "keep"),
            "ambiguous_count": sum(1 for op in operations if op["op"] == "ambiguous"),
            "blocked": blocked,
        },
        "operations": operations,
        "requires_confirmation": True,
        "safe_to_apply": not blocked and not ambiguous,
        "errors": [status.get("blocked_by")] if blocked else [],
    }


def cart_lines_from_recommendation(
    recommendation_items: dict[str, StoreOffer],
) -> dict[str, list[CartLine]]:
    """Groupe les produits recommandés par drive pour préparer l'ajout panier."""
    grouped: dict[str, list[CartLine]] = {}
    for item_name, offer in recommendation_items.items():
        grouped.setdefault(offer.store, []).append(
            CartLine(
                store=offer.store,
                item=item_name,
                product=offer.product,
                quantity=1,
                url=offer.url,
                search_url=store_search_url(offer.store, offer.product or item_name),
                status="offer_collected",
            )
        )
    return {
        store: sorted(lines, key=lambda line: line.item) for store, lines in sorted(grouped.items())
    }


def cart_lines_from_basket(payload: dict) -> dict[str, list[CartLine]]:
    """Lignes de panier depuis le payload `drive basket` (recommandation).

    Le payload expose `recommendation.by_item` = {item: {product, store, price,
    url}} ; on regroupe par enseigne pour pousser le panier recommandé dans les
    drives réellement retenus.
    """
    recommendation = payload.get("recommendation") if isinstance(payload, dict) else None
    if not isinstance(recommendation, dict):
        return {}
    by_item = recommendation.get("by_item")
    entries = by_item if isinstance(by_item, list) else []
    grouped: dict[str, list[CartLine]] = {}
    for entry in entries:
        if not isinstance(entry, dict):
            continue
        store = str(entry.get("store") or "").strip()
        if not store:
            continue
        item_name = str(entry.get("item") or "").strip()
        product = str(entry.get("product") or item_name).strip()
        grouped.setdefault(store, []).append(
            CartLine(
                store=store,
                item=item_name,
                product=product,
                quantity=1,
                url=entry.get("url") or None,
                search_url=store_search_url(store, product or item_name),
                status="offer_collected",
            )
        )
    return {
        store: sorted(lines, key=lambda line: line.item) for store, lines in sorted(grouped.items())
    }


def cart_items_param(lines: list[CartLine]) -> str:
    """Encode les lignes panier en format historique compact."""
    return "\n".join(
        "|".join(
            [
                line.item,
                line.product,
                str(line.quantity),
                line.url or "",
                line.search_url or "",
                line.status,
            ]
        )
        for line in lines
    )


def cart_items_b64_param(lines: list[CartLine]) -> str:
    """Encode les lignes panier en base64 pour substitution JS Managed Browser."""
    return base64.b64encode(cart_items_param(lines).encode("utf-8")).decode("ascii")


def cart_items_json_param(lines: list[CartLine]) -> str:
    """Encode les lignes panier en JSON stable pour les flows récents."""
    return json.dumps([asdict(line) for line in lines], ensure_ascii=False, sort_keys=True)


CART_ADD_EVAL_JS = r"""
async ({ item, product, quantity, dryRun }) => {
  /* ruff: noqa: E501 */
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const norm = (value) => String(value || '')
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .replace(/\s+/g, ' ')
    .trim()
    .toLowerCase();
  const wanted = norm(product || item);
  const href = location.href || '';
  const title = document.title || '';
  const bodyHead = (document.body?.innerText || '').slice(0, 2000);
  const htmlHead = (document.documentElement?.outerHTML || '').slice(0, 20000);
  const challengeHost = /captcha-delivery/i.test(href)
    || /captcha-delivery\.com/i.test(htmlHead)
    || /verify you are (a )?human|etes un robot|protection anti-robot/i.test(title + ' ' + bodyHead)
    || Boolean(document.querySelector('iframe[src*=captcha-delivery], #datadome-captcha, .datadome-captcha, [id*=dd-captcha]'));
  if (challengeHost) {
    return {
      item,
      product,
      url: location.href,
      catalog_found: false,
      addable: false,
      inserted: false,
      clicked: false,
      changed_after_click: false,
      button_label: '',
      visible_text: '',
      blocked_by: 'anti_bot_challenge',
      error: 'Leclerc bloque la page par challenge anti-bot/captcha; ajout panier non exécuté.',
    };
  }
  const wantedTokens = wanted.split(/[^a-z0-9]+/).filter((token) => token.length >= 3);
  const textOf = (node) => norm(node?.innerText || node?.textContent || '');
  // Leclerc charge sa grille en différé et sa classe de carte peut changer
  // (`.liWCRS310_Product` observée, mais pas garantie). Grille primaire si
  // présente, sinon repli sur un conteneur qui porte un prix ET un bouton
  // d'ajout — jamais une simple `li` de navigation.
  const collectCards = () => {
    const primary = Array.from(document.querySelectorAll('.liWCRS310_Product'));
    if (primary.length) return primary;
    const fallback = Array.from(document.querySelectorAll(
      'article, li, [class*="product" i], [class*="produit" i]'
    ));
    return fallback.filter((node) => {
      const text = textOf(node);
      if (!text || text.length > 1200 || !/\d+([.,]\d{2})?\s*€/.test(text)) return false;
      return Array.from(node.querySelectorAll('button, a, [role=button]')).some((el) =>
        /ajouter|panier|add/i.test(textOf(el) + ' ' + (el.getAttribute?.('aria-label') || ''))
      );
    });
  };
  let productCards = collectCards();
  for (let w = 0; w < 40 && !productCards.length; w += 1) {
    await sleep(250);
    if (w === 12 || w === 28) window.scrollBy(0, window.innerHeight);
    productCards = collectCards();
  }
  const scored = productCards
    .map((node) => {
      const text = textOf(node);
      if (!text || !/\d|€|ajouter|panier|bientot|disponible/.test(text)) return null;
      const score = wantedTokens.reduce((total, token) => total + (text.includes(token) ? 1 : 0), 0);
      const exact = wanted && text.includes(wanted);
      return { node, text, score: exact ? score + 5 : score };
    })
    .filter(Boolean)
    .sort((a, b) => (b.score - a.score) || (a.text.length - b.text.length));
  const card = scored.find((entry) => entry.score > 0)?.node || null;
  const catalogFound = Boolean(card);
  const visibleText = card ? (card.innerText || card.textContent || '').replace(/\s+/g, ' ').trim() : '';
  const controls = card ? Array.from(card.querySelectorAll('button, a, input[type=button], input[type=submit], [role=button]')) : [];
  const addButton = controls.find((el) => {
    const label = [el.innerText, el.textContent, el.getAttribute?.('aria-label'), el.getAttribute?.('title'), el.value]
      .filter(Boolean).join(' ');
    const disabled = el.disabled || el.getAttribute?.('aria-disabled') === 'true' || el.closest?.('[aria-disabled=true]');
    if (disabled) return false;
    if (/bient[oô]t\s+disponible|indisponible|rupture|voir\s+les\s+produits/i.test(label)) return false;
    if (/paiement|payer|commande|commander|valider|checkout|livraison/i.test(label)) return false;
    return /ajouter|panier|add/i.test(label);
  });
  const addable = Boolean(addButton);
  const beforeCartText = document.body?.innerText || '';
  let clicked = false;
  let error = null;
  if (addable && !dryRun) {
    try {
      addButton.scrollIntoView({ block: 'center', inline: 'center' });
      await sleep(150);
      for (let i = 0; i < Math.max(1, Number(quantity || 1)); i += 1) {
        if (i > 0) await sleep(300);
        addButton.click();
        clicked = true;
      }
      await sleep(1500);
    } catch (err) {
      error = err?.message || String(err);
    }
  }
  const afterCartText = document.body?.innerText || '';
  const changed = beforeCartText !== afterCartText;
  return {
    item,
    product,
    url: location.href,
    catalog_found: catalogFound,
    addable,
    inserted: clicked && !error,
    clicked,
    changed_after_click: changed,
    button_label: addButton ? (addButton.innerText || addButton.textContent || addButton.getAttribute?.('aria-label') || addButton.value || '').trim() : '',
    visible_text: visibleText.slice(0, 500),
    error: error || (catalogFound ? null : 'aucune carte produit reconnue (page vide, session non connectée ou sélecteur changé)'),
  };
}
"""


CARREFOUR_CART_ADD_EVAL_JS = r"""
async ({ item, product, quantity, dryRun }) => {
  /* ruff: noqa: E501 */
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const norm = (value) => String(value || '')
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .replace(/\s+/g, ' ')
    .trim()
    .toLowerCase();
  const wanted = norm(product || item);
  const wantedTokens = wanted.split(/[^a-z0-9]+/).filter((token) => token.length >= 3);
  // Le SDK DataDome est présent sur TOUTES les pages Carrefour : sa simple
  // présence dans le HTML n'est pas un challenge. On ne bloque que sur un
  // signal réel (URL/iframe DataDome, page « accès refusé », texte anti-robot).
  const challenge = (() => {
    const href = location.href || '';
    const body = (document.body?.innerText || '').slice(0, 4000);
    const title = document.title || '';
    return /captcha-delivery\.com|geo\.captcha|ct\.captcha/i.test(href)
      || /acc[eè]s (refus|bloqu)|verify (you are|that you are) (a )?human|v[ée]rifiez que vous [eê]tes (un )?humain|unusual traffic/i.test(title + ' ' + body)
      || Boolean(document.querySelector('iframe[src*=captcha-delivery], #datadome-captcha, .datadome-captcha, [id*=dd-captcha]'));
  })();
  if (challenge) {
    return {
      item, product, url: location.href,
      catalog_found: false, addable: false, inserted: false, clicked: false,
      changed_after_click: false, button_label: '', visible_text: '',
      blocked_by: 'anti_bot_challenge',
      error: 'Carrefour bloque la page (anti-bot/geoblock); ajout panier non exécuté.',
    };
  }
  const textOf = (node) => norm(node?.innerText || node?.textContent || '');
  const waitFor = async (fn, tries) => {
    for (let i = 0; i < tries; i += 1) {
      const value = fn();
      if (value) return value;
      await sleep(250);
    }
    return null;
  };
  // La fiche produit est hydratée en JS après la navigation : sans attente, le
  // h1 et le bouton d'ajout ne sont pas encore rendus.
  await waitFor(() => document.querySelector('h1')?.innerText, 24);
  await waitFor(
    () => Array.from(document.querySelectorAll('button,[role=button]')).some(
      (b) => /ajouter/i.test((b.getAttribute('aria-label') || '') + ' ' + (b.innerText || ''))
    ),
    20
  );
  const cartCount = () => {
    const el = Array.from(document.querySelectorAll('button,a,[role=button]'))
      .find((e) => /panier/i.test(e.innerText || '') && /articles?/i.test(e.innerText || ''));
    const match = (el?.innerText || '').match(/(\d+)\s*articles?/i);
    return match ? Number(match[1]) : null;
  };
  // Les boutons portent « Ajouter le produit <libellé exact> au panier » :
  // c'est la clé la plus fiable, y compris quand une « carte » est en fait un
  // conteneur de grille qui mélange plusieurs produits.
  const productAddButtons = Array.from(document.querySelectorAll('button, [role=button]'))
    .map((el) => {
      const aria = el.getAttribute?.('aria-label') || '';
      const match = aria.match(/ajouter le produit (.*?) au panier/i);
      return { el, label: match ? match[1] : '', isProductAdd: Boolean(match) };
    })
    .filter((entry) => entry.isProductAdd
      && !entry.el.disabled
      && entry.el.getAttribute?.('aria-disabled') !== 'true');
  const matchesAllTokens = (label) => {
    const text = norm(label);
    return wantedTokens.length > 0 && wantedTokens.every((token) => text.includes(token));
  };
  const onPdp = /\/p\//.test(location.href);
  const h1 = (document.querySelector('h1')?.innerText || '').replace(/\s+/g, ' ').trim();
  const titleNorm = norm(h1);
  const titleHits = wantedTokens.filter((token) => titleNorm.includes(token)).length;
  const titleMatches = Boolean(h1) && wantedTokens.length > 0
    && titleHits >= Math.max(1, Math.ceil(wantedTokens.length / 2));
  let card = null;
  let addButton = null;
  if (onPdp) {
    // Fiche produit : le carrousel de recommandations porte aussi des boutons
    // « Ajouter le produit <autre produit> au panier ». Seul un libellé qui
    // contient TOUS les tokens demandés est retenu.
    if (titleMatches) {
      addButton = productAddButtons.find((entry) => matchesAllTokens(entry.label))?.el || null;
    }
    // Mesuré sur la fiche Carrefour (2026-12-03) : le bouton principal porte le
    // libellé NU « Ajouter au panier » (aria-label identique), pas
    // « Ajouter le produit … au panier ». Sans ce repli, `addable` restait faux
    // et l'ajout n'était jamais tenté.
    // Sécurité : on ne retient un libellé nu « …au panier » que si le h1 de la
    // fiche correspond au produit demandé — les boutons « à une liste » sont
    // exclus explicitement, et un produit frère ne peut pas passer.
    if (!addButton && titleMatches) {
      const nu = Array.from(document.querySelectorAll('button, [role=button]'))
        .filter((el) => !el.disabled && el.getAttribute?.('aria-disabled') !== 'true')
        .find((el) => {
          // On teste chaque libellé SÉPARÉMENT : la fiche Carrefour porte
          // aria-label="Ajouter au panier" ET innerText="Ajouter au panier".
          // Les concaténer donnait « Ajouter au panier Ajouter au panier »,
          // qui ne correspond à aucune ancre exacte.
          const libelles = [el.getAttribute?.('aria-label') || '', el.innerText || '', el.getAttribute?.('title') || '']
            .map((t) => t.replace(/\s+/g, ' ').trim())
            .filter(Boolean);
          if (libelles.some((t) => /\bliste\b/i.test(t))) return false;
          return libelles.some((t) => /^ajouter au panier$/i.test(t));
        });
      if (nu) addButton = nu;
    }
  } else {
    // Page de recherche : uniquement le bouton dont le libellé exact contient
    // tous les tokens. Pas de repli « carte » : un conteneur de grille mélange
    // plusieurs produits et faisait ajouter le voisin (« blanc » au lieu
    // d'« étuvé »).
    addButton = productAddButtons.find((entry) => matchesAllTokens(entry.label))?.el || null;
  }
  const catalogFound = onPdp ? titleMatches : Boolean(addButton);
  const visibleText = addButton
    ? (addButton.getAttribute?.('aria-label') || addButton.innerText || '').trim()
    : h1;
  const addable = Boolean(addButton);
  const openCart = async () => {
    if (document.querySelector('.basket-panel__drawer, [class*="basket-panel__drawer"]')) return true;
    // L'en-tête Carrefour est `button.mainbar-item-cart` (texte « Mon panier »),
    // sans « articles » : l'ancien filtre ne le trouvait jamais et la quantité
    // « avant » restait illisible.
    const findHeader = () => document.querySelector('button.mainbar-item-cart, [data-testid="mainbar-item-cart"]')
      || Array.from(document.querySelectorAll('a,button,[role=button]')).find((e) => {
        const label = (e.innerText || '').trim();
        return /^mon panier$/i.test(label) || (/paniers?/i.test(label) && !/ajouter/i.test(label));
      });
    // L'en-tête est hydraté en JS : sans attente, le bouton n'existe pas encore.
    const btn = findHeader() || (await waitFor(findHeader, 20));
    if (!btn) return false;
    btn.click();
    return Boolean(await waitFor(
      () => document.querySelector('.basket-panel__drawer, [class*="basket-panel__drawer"]'),
      20
    ));
  };
  // Le libellé « Retirer N <produit> » porte la QUANTITÉ de la ligne : c'est la
  // seule preuve fiable quand on ré-ajoute un produit déjà présent (le compteur
  // d'en-tête compte les articles distincts et ne bouge pas).
  const quantityFor = () => {
    const btn = Array.from(document.querySelectorAll('button[aria-label]')).find((b) => {
      const label = b.getAttribute('aria-label') || '';
      if (!/^Retirer \d+ /i.test(label)) return false;
      const text = norm(label);
      return wantedTokens.length > 0 && wantedTokens.every((token) => text.includes(token));
    });
    if (!btn) return 0;
    const match = (btn.getAttribute('aria-label') || '').match(/^Retirer (\d+)/i);
    return match ? Number(match[1]) : 1;
  };
  const beforeCount = cartCount();
  const beforeBody = document.body?.innerText || '';
  let quantityBefore = null;
  let quantityAfter = null;
  let clicked = false;
  let error = null;
  // Texte du drawer, ou '' s'il n'est pas encore rempli. Le drawer Carrefour
  // existe avant d'être peuplé : lire sans attendre donnait un texte vide et
  // faisait conclure « rien ajouté » alors que l'article était au panier.
  const drawerTextNow = () => {
    const d = document.querySelector('.basket-panel__drawer, [class*="basket-panel__drawer"]');
    return norm(d?.innerText || '');
  };
  let inCartAfter = false;
  const prouveDansPanier = async () => {
    if (!(await openCart())) return false;
    const texte = await waitFor(() => {
      const t = drawerTextNow();
      return t.length > 40 ? t : null;
    }, 24);
    if (!texte) return false;
    const produits = wantedTokens.length > 0 && wantedTokens.every((t) => texte.includes(t));
    const montant = /\d+[.,]\d{2}\s*€/.test(texte);
    const retirer = Array.from(document.querySelectorAll('button[aria-label]')).some((b) => {
      const l = norm(b.getAttribute('aria-label') || '');
      return l.startsWith('retirer ') && wantedTokens.length > 0
        && wantedTokens.every((t) => l.includes(t));
    });
    return retirer || (produits && montant);
  };
  if (addable && !dryRun) {
    try {
      if (await openCart()) {
        quantityBefore = quantityFor();
      }
      addButton.click();
      clicked = true;
      await sleep(2200);
      if (await openCart()) {
        quantityAfter = quantityFor();
      }
      inCartAfter = await prouveDansPanier();
    } catch (err) {
      error = err?.message || String(err);
    }
  }
  const afterCount = cartCount();
  const afterBody = document.body?.innerText || '';
  const quantityKnown = quantityBefore !== null && quantityAfter !== null;
  const countsKnown = beforeCount !== null && afterCount !== null;
  // Re-cliquer « Ajouter » sur un produit déjà présent ne change pas la
  // quantité (mesuré : 1 -> 1) : ce n'est pas un échec, c'est un doublon.
  // Quand le drawer ne s'ouvre pas (Carrefour ignore un ré-ajout), la quantité
  // est illisible : le compteur d'en-tête inchangé et non nul reste la seule
  // preuve disponible que l'article est déjà compté au panier.
  const alreadyInCart = (quantityKnown && quantityBefore >= 1 && quantityAfter === quantityBefore)
    || (countsKnown && clicked && !error && beforeCount >= 1 && afterCount === beforeCount);
  const changed = quantityKnown
    ? quantityAfter > quantityBefore
    : countsKnown
      ? afterCount > beforeCount
      : beforeBody !== afterBody;
  return {
    item, product, url: location.href,
    catalog_found: catalogFound,
    addable,
    // `inserted` = le clic a eu lieu ET le panier contient le produit.
    // Le seul changement de compteur ne suffit pas : Carrefour ne met pas
    // toujours l'en-tête à jour dans la fenêtre d'attente, et le drawer peut
    // être peuplé après coup (mesuré le 2026-12-03 : article bien présent,
    // `changed_after_click: false`).
    inserted: clicked && !error && (changed || inCartAfter),
    in_cart_after: inCartAfter,
    clicked,
    changed_after_click: changed,
    cart_count_before: beforeCount,
    cart_count_after: afterCount,
    cart_quantity_before: quantityBefore,
    cart_quantity_after: quantityAfter,
    already_in_cart: Boolean(alreadyInCart),
    cart_header_found: Boolean(document.querySelector('button.mainbar-item-cart, [data-testid="mainbar-item-cart"]')),
    cart_drawer_open: Boolean(document.querySelector('.basket-panel__drawer, [class*="basket-panel__drawer"]')),
    button_label: addButton ? (addButton.getAttribute?.('aria-label') || addButton.innerText || '').trim() : '',
    visible_text: visibleText.slice(0, 500),
    error,
  };
}
"""


INTERMARCHE_CART_ADD_EVAL_JS = r"""
async ({ item, product, quantity, dryRun }) => {
  /* ruff: noqa: E501 */
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const norm = (value) => String(value || '')
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .replace(/\s+/g, ' ')
    .trim()
    .toLowerCase();
  const wanted = norm(product || item);
  const href = location.href || '';
  const html = document.documentElement?.outerHTML || '';
  if (/captcha-delivery/i.test(href) || /captcha-delivery\.com|datadome-captcha/i.test(html)) {
    return {
      item, product, url: href,
      catalog_found: false, addable: false, inserted: false, clicked: false,
      changed_after_click: false, button_label: '', visible_text: '',
      blocked_by: 'anti_bot_challenge',
      error: 'Intermarché bloque la page (anti-bot); ajout panier non exécuté.',
    };
  }
  const waitFor = async (fn, tries) => {
    for (let i = 0; i < tries; i += 1) {
      const value = fn();
      if (value) return value;
      await sleep(250);
    }
    return null;
  };
  // La PDP est hydratée en JS : lire/clicker avant les listeners ne fait rien.
  await waitFor(() => document.querySelector('h1')?.innerText, 24);
  await waitFor(
    () => Array.from(document.querySelectorAll('button')).some((b) => /ajouter au panier/i.test(b.innerText || '')),
    16
  );
  const wantedTokens = wanted.split(/[^a-z0-9]+/).filter((token) => token.length >= 3);
  const title = (document.querySelector('h1')?.innerText || document.title || '').replace(/\s+/g, ' ').trim();
  const matchedTokens = wantedTokens.filter((token) => norm(title).includes(token)).length;
  const titleMatches = wantedTokens.length > 0 && matchedTokens >= Math.max(1, Math.ceil(wantedTokens.length / 2));
  const controls = Array.from(document.querySelectorAll(
    'button[data-testid*="add-to-cart"], button[aria-label*="Ajouter"], button'
  ));
  // Le bouton de la fiche produit a un libellé VISIBLE « Ajouter au panier ».
  // Les vignettes de suggestion n'ont qu'un aria-label « Ajouter un exemplaire
  // du produit au panier » et aucun texte : les exclure évite d'ajouter un
  // produit voisin au lieu de celui demandé.
  const addButton = controls.find((el) => {
    const visibleLabel = [el.innerText, el.textContent].filter(Boolean).join(' ');
    const aria = el.getAttribute?.('aria-label') || '';
    if (el.disabled || el.getAttribute?.('aria-disabled') === 'true') return false;
    if (/supprimer|retirer|vider/i.test(visibleLabel)) return false;
    if (!/ajouter au panier/i.test(visibleLabel)) return false;
    return /produit|panier/i.test(aria) || visibleLabel.length > 0;
  });
  const cartCount = () => {
    const header = Array.from(document.querySelectorAll('button,[role=button]'))
      .find((b) => (b.getAttribute('aria-label') || '') === 'Panier');
    const match = (header?.innerText || '').match(/(\d+)\s*produits?\s+dans\s+le\s+panier/i);
    return match ? Number(match[1]) : null;
  };
  const beforeCount = cartCount();
  const beforeBody = document.body?.innerText || '';
  const addable = Boolean(addButton);
  let clicked = false;
  let error = null;
  if (addable && !dryRun) {
    try {
      addButton.scrollIntoView({ block: 'center', inline: 'center' });
      await sleep(150);
      addButton.click();
      clicked = true;
      await sleep(2500);
      // Deux clics « Ajouter » ne cumulent pas (mesuré : 2 clics = 1 article).
      // Pour une quantité > 1, on incrémente depuis la ligne du drawer.
      const requested = Math.max(1, Number(quantity || 1));
      if (requested > 1) {
        // Le premier clic peut tomber pendant l'animation du toast d'ajout :
        // on retente l'ouverture au lieu de conclure que le panier est fermé.
        let opened = null;
        for (let attempt = 0; attempt < 4 && !opened; attempt += 1) {
          const header = Array.from(document.querySelectorAll('button,[role=button]'))
            .find((b) => (b.getAttribute('aria-label') || '') === 'Panier');
          if (header) header.click();
          opened = await waitFor(() => document.querySelector('dialog#mini-cart-id[open]'), 12);
        }
        const findLine = () => Array.from(document.querySelectorAll('dialog#mini-cart-id li'))
          .find((li) => /exemplaires?\s+dans\s+le\s+panier/i.test(li.innerText || '')
            && wantedTokens.some((token) => norm(li.innerText || '').includes(token)));
        for (let i = 1; i < requested; i += 1) {
          const plus = findLine()?.querySelector('[data-testid="add-to-cart"]');
          if (!plus) break;
          plus.click();
          await sleep(1500);
        }
      }
    } catch (err) {
      error = err?.message || String(err);
    }
  }
  const afterCount = cartCount();
  const cartLine = Array.from(document.querySelectorAll('dialog#mini-cart-id li'))
    .find((li) => /exemplaires?\s+dans\s+le\s+panier/i.test(li.innerText || ''));
  const quantityMatch = (cartLine?.innerText || '').match(/(\d+)\s*exemplaires?\s+dans\s+le\s+panier/i);
  const quantityAfter = quantityMatch ? Number(quantityMatch[1]) : null;
  const afterBody = document.body?.innerText || '';
  const countsKnown = beforeCount !== null && afterCount !== null;
  const changed = countsKnown ? afterCount > beforeCount : beforeBody !== afterBody;
  return {
    item, product, url: location.href,
    catalog_found: titleMatches || Boolean(addButton),
    addable,
    inserted: clicked && !error && changed,
    clicked,
    changed_after_click: changed,
    cart_count_before: beforeCount,
    cart_count_after: afterCount,
    cart_quantity_after: quantityAfter,
    button_label: addButton ? (addButton.innerText || addButton.getAttribute?.('aria-label') || '').trim() : '',
    visible_text: title.slice(0, 200),
    error,
  };
}
"""


INTERMARCHE_CART_REMOVE_EVAL_JS = r"""
async ({ item, product, quantity, dryRun }) => {
  /* ruff: noqa: E501 */
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const norm = (value) => String(value || '')
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .replace(/\s+/g, ' ')
    .trim()
    .toLowerCase();
  const wanted = norm(product || item);
  const href = location.href || '';
  const html = document.documentElement?.outerHTML || '';
  if (/captcha-delivery/i.test(href) || /captcha-delivery\.com|datadome-captcha/i.test(html)) {
    return {
      item, product, url: href,
      catalog_found: false, removable: false, removed: false, clicked: false,
      changed_after_click: false, button_label: '', visible_text: '',
      blocked_by: 'anti_bot_challenge',
      error: 'Intermarché bloque la page (anti-bot); retrait panier non exécuté.',
    };
  }
  const wantedTokens = wanted.split(/[^a-z0-9]+/).filter((token) => token.length >= 3);
  const cartLines = () => {
    const drawer = document.querySelector('dialog#mini-cart-id');
    if (!drawer) return [];
    return Array.from(drawer.querySelectorAll('li')).filter(
      (li) => /exemplaires?\s+dans\s+le\s+panier/i.test(li.innerText || '')
    );
  };
  const beforeLines = cartLines();
  const scored = beforeLines
    .map((node) => {
      const text = norm(node.innerText || '');
      const score = wantedTokens.reduce((total, token) => total + (text.includes(token) ? 1 : 0), 0);
      return { node, text, score };
    })
    .sort((a, b) => b.score - a.score);
  const best = scored.find((entry) => entry.score > 0) || null;
  const catalogFound = Boolean(best);
  const removeButton = best?.node.querySelector('button[aria-label="Supprimer"]') || null;
  const removable = Boolean(removeButton);
  let clicked = false;
  let error = null;
  if (removable && !dryRun) {
    try {
      removeButton.scrollIntoView({ block: 'center', inline: 'center' });
      await sleep(150);
      removeButton.click();
      clicked = true;
      await sleep(2000);
    } catch (err) {
      error = err?.message || String(err);
    }
  }
  const afterLines = cartLines();
  const changed = afterLines.length !== beforeLines.length;
  return {
    item, product, url: location.href,
    catalog_found: catalogFound,
    removable,
    removed: clicked && !error && changed,
    clicked,
    changed_after_click: changed,
    cart_lines_before: beforeLines.length,
    cart_lines_after: afterLines.length,
    button_label: 'Supprimer',
    visible_text: best ? (best.node.innerText || '').replace(/\s+/g, ' ').slice(0, 300) : '',
    error,
  };
}
"""


SUPERU_CART_ADD_EVAL_JS = r"""
async ({ item, product, quantity, dryRun }) => {
  /* ruff: noqa: E501 */
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const norm = (value) => String(value || '')
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .replace(/\s+/g, ' ')
    .trim()
    .toLowerCase();
  const wanted = norm(product || item);
  const html = document.documentElement?.outerHTML || '';
  const href = location.href || '';
  if (/captcha-delivery|datadome/i.test(html) || /captcha-delivery/i.test(href)) {
    return {
      item, product, url: location.href,
      catalog_found: false, addable: false, inserted: false, clicked: false,
      changed_after_click: false, button_label: '', visible_text: '',
      blocked_by: 'anti_bot_challenge',
      error: 'Courses U bloque la page (anti-bot); ajout panier non exécuté.',
    };
  }
  const waitFor = async (fn, tries) => {
    for (let i = 0; i < tries; i += 1) {
      const value = fn();
      if (value) return value;
      await sleep(250);
    }
    return null;
  };
  // Bandeau cookies : il masque la fiche produit et le bouton d'ajout.
  const refuse = Array.from(document.querySelectorAll('button'))
    .find((b) => /tout refuser/i.test(b.innerText || ''));
  if (refuse) { refuse.click(); await sleep(1000); }
  const cont = Array.from(document.querySelectorAll('button'))
    .find((b) => /^continuer$/i.test((b.innerText || '').trim()));
  if (cont) { cont.click(); await sleep(600); }
  await waitFor(() => document.querySelector('h1')?.innerText, 24);
  await waitFor(
    () => Array.from(document.querySelectorAll('button')).some(
      (b) => /tout ajouter|ajouter au panier/i.test(b.innerText || '')
    ),
    20
  );
  const wantedTokens = wanted.split(/[^a-z0-9]+/).filter((token) => token.length >= 3);
  const pageText = norm(document.body?.innerText || '');
  // La grille de résultats /recherche ne porte AUCUN bouton d'ajout : seul le
  // PDP (/p/<slug>) expose « Tout ajouter au panier ». On marque donc le
  // produit trouvé dès que son libellé est sur la page, et l'ajoutabilité sur
  // la présence du bouton PDP.
  const title = (document.querySelector('h1')?.innerText || document.title || '').replace(/\s+/g, ' ').trim();
  const titleMatches = wantedTokens.length > 0 && wantedTokens.some((token) => norm(title).includes(token));
  const catalogFound = Boolean(titleMatches || (wanted && pageText.includes(wanted)));
  const controls = Array.from(document.querySelectorAll(
    'button.pdp-ideal-addtocart-button, button, input[type=submit]'
  ));
  const addButton = controls.find((el) => {
    const label = [el.innerText, el.textContent, el.getAttribute?.('aria-label'), el.getAttribute?.('value')]
      .filter(Boolean).join(' ');
    if (el.disabled || el.getAttribute?.('aria-disabled') === 'true') return false;
    if (/supprimer|retirer|vider|moins/i.test(label)) return false;
    if (/paiement|payer|commande|commander|valider|checkout/i.test(label)) return false;
    // « Tout ajouter à nouveau » quand le produit est déjà au panier.
    return /tout ajouter|ajouter au panier/i.test(label);
  });
  const addable = Boolean(addButton);
  // Le panier invité n'existe pas chez Super U : sans session, le clic ouvre une
  // demande de connexion et le mini-panier reste à « (0 articles) ». Lire le
  // compteur évite d'annoncer une insertion qui n'a pas eu lieu.
  const cartCount = () => {
    const text = document.querySelector('.mini-cart-header-text')?.innerText || '';
    const match = text.match(/\((\d+)\s*articles?\)/i);
    return match ? Number(match[1]) : null;
  };
  const beforeCount = cartCount();
  let clicked = false;
  let error = null;
  if (addable && !dryRun) {
    try {
      addButton.scrollIntoView({ block: 'center', inline: 'center' });
      await sleep(150);
      addButton.click();
      clicked = true;
      await sleep(2500);
    } catch (err) {
      error = err?.message || String(err);
    }
  }
  const afterCount = cartCount();
  const countsKnown = beforeCount !== null && afterCount !== null;
  const changed = countsKnown && afterCount > beforeCount;
  const loginBlocked = clicked && !changed
    && /se connecter|connectez-vous|identifiez-vous|connexion/i.test(document.body?.innerText || '');
  if (loginBlocked && !error) {
    error = 'Super U exige une session connectée : le panier invité ne persiste pas.';
  }
  return {
    item, product, url: location.href,
    catalog_found: catalogFound,
    addable,
    // Un clic sans hausse du compteur panier n'est pas une insertion prouvée.
    inserted: clicked && !error && changed,
    clicked,
    changed_after_click: changed,
    cart_count_before: beforeCount,
    cart_count_after: afterCount,
    blocked_by: loginBlocked ? 'login_required' : null,
    button_label: addButton ? (addButton.getAttribute?.('aria-label') || addButton.innerText || '').trim() : '',
    visible_text: (document.body?.innerText || '').replace(/\s+/g, ' ').trim().slice(0, 500),
    error,
  };
}
"""


CARREFOUR_CART_REMOVE_EVAL_JS = r"""
async ({ item, product, quantity, dryRun }) => {
  /* ruff: noqa: E501 */
  const sleep = (ms) => new Promise((resolve) => setTimeout(resolve, ms));
  const norm = (value) => String(value || '')
    .normalize('NFD')
    .replace(/[\u0300-\u036f]/g, '')
    .replace(/\s+/g, ' ')
    .trim()
    .toLowerCase();
  const wanted = norm(product || item);
  // Le SDK DataDome est présent sur TOUTES les pages Carrefour : sa simple
  // présence dans le HTML n'est pas un challenge. On ne bloque que sur un
  // signal réel (URL/iframe DataDome, page « accès refusé », texte anti-robot).
  const challenge = (() => {
    const href = location.href || '';
    const body = (document.body?.innerText || '').slice(0, 4000);
    const title = document.title || '';
    return /captcha-delivery\.com|geo\.captcha|ct\.captcha/i.test(href)
      || /acc[eè]s (refus|bloqu)|verify (you are|that you are) (a )?human|v[ée]rifiez que vous [eê]tes (un )?humain|unusual traffic/i.test(title + ' ' + body)
      || Boolean(document.querySelector('iframe[src*=captcha-delivery], #datadome-captcha, .datadome-captcha, [id*=dd-captcha]'));
  })();
  if (challenge) {
    return {
      item, product, url: location.href,
      catalog_found: false, removable: false, removed: false, clicked: false,
      changed_after_click: false, button_label: '', visible_text: '',
      blocked_by: 'anti-bot',
      error: 'Blocage anti-bot détecté sur Carrefour',
    };
  }
  const wantedTokens = wanted.split(/[^a-z0-9]+/).filter((token) => token.length >= 3);
  const textOf = (node) => norm(node?.innerText || node?.textContent || '');
  const root = document.querySelector('[data-testid*=cart], [class*=cart i], main') || document.body;
  const nodes = Array.from(root.querySelectorAll('[data-testid="cart-item"], [data-testid*=item], li, article'));
  const scored = nodes
    .map((node) => {
      const text = textOf(node);
      if (!text || !/\d|€|supprimer/.test(text)) return null;
      const score = wantedTokens.reduce((total, token) => total + (text.includes(token) ? 1 : 0), 0);
      const exact = wanted && text.includes(wanted);
      return { node, score: exact ? score + 5 : score };
    })
    .filter(Boolean)
    .sort((a, b) => b.score - a.score);
  const line = scored.find((entry) => entry.score > 0)?.node || null;
  const catalogFound = Boolean(line);
  const visibleText = line ? (line.innerText || line.textContent || '').replace(/\s+/g, ' ').trim() : '';
  const controls = line ? Array.from(line.querySelectorAll('button, [role=button], input[type=button]')) : [];
  const removeButton = controls.find((el) => {
    const label = [el.innerText, el.textContent, el.getAttribute?.('aria-label'), el.getAttribute?.('title')]
      .filter(Boolean).join(' ');
    const disabled = el.disabled || el.getAttribute?.('aria-disabled') === 'true';
    if (disabled) return false;
    if (/ajouter|add|paiement|commander|valider|checkout/i.test(label)) return false;
    return /supprimer|retirer|remove|moins|corbeille/i.test(label);
  });
  const removable = Boolean(removeButton);
  const beforeCartText = document.body?.innerText || '';
  let clicked = false;
  let error = null;
  if (removable && !dryRun) {
    try {
      removeButton.scrollIntoView({ block: 'center', inline: 'center' });
      await sleep(150);
      for (let i = 0; i < Math.max(1, Number(quantity || 1)); i += 1) {
        if (i > 0) await sleep(500);
        removeButton.click();
        clicked = true;
      }
      await sleep(1800);
    } catch (err) {
      error = err?.message || String(err);
    }
  }
  const afterCartText = document.body?.innerText || '';
  return {
    item, product, url: location.href,
    catalog_found: catalogFound,
    removable,
    removed: clicked && !error,
    clicked,
    changed_after_click: beforeCartText !== afterCartText,
    button_label: removeButton ? (removeButton.getAttribute?.('aria-label') || removeButton.innerText || '').trim() : '',
    visible_text: visibleText.slice(0, 500),
    error,
  };
}
"""

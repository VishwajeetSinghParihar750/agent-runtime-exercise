"""Deterministic banner layout. No AI here: the model only supplies headline, body and CTA text; price,
old price, palette and disclaimer come straight from product data and brand policy."""
from __future__ import annotations

import re
from html import escape

from .models import BrandPolicy, Product

SYMBOLS = {"EUR": "€", "USD": "$", "GBP": "£"}
WORD_HYPHEN = re.compile(r"(?<=\w)-(?=\w)")


def money(amount: int, currency: str) -> str:
    return f"{SYMBOLS.get(currency, currency + ' ')}{amount}"


def text(value: str) -> str:
    """Escape model text and keep hyphenated words like '5-year' on one line."""
    return WORD_HYPHEN.sub("\u2011", escape(value))


def render_card(sku: str, product: Product, ad: dict[str, str], policy: BrandPolicy, retries: int) -> str:
    return f"""
<figure>
  <div class="frame"><div class="card">
    <div class="sku">{escape(sku)}</div>
    <h2 class="headline">{text(ad["headline"])}</h2>
    <p class="body">{text(ad["body"])}</p>
    <div class="price"><span class="now">{money(product.price, product.currency)}</span>
      <s class="was">{money(product.old_price, product.currency)}</s></div>
    <div class="cta">{text(ad["cta"])}</div>
    <div class="disclaimer">{escape(policy.disclaimer)}</div>
  </div></div>
  <figcaption><b>{escape(sku)}</b> · FINAL after {retries} {"retry" if retries == 1 else "retries"}
    · 1080×1080 card, scaled to fit</figcaption>
</figure>"""


def render_page(cards: list[str], policy: BrandPolicy) -> str:
    p = policy.palette
    return f"""<!doctype html>
<html lang="en"><head><meta charset="utf-8">
<meta name="viewport" content="width=device-width, initial-scale=1">
<title>Banner preview</title>
<style>
  :root {{ --bg: {p["bg"]}; --accent: {p["accent"]}; --text: {p["text"]}; }}
  * {{ box-sizing: border-box; margin: 0; }}
  body {{ background: #e8eaee; color: #1b2230; padding: 40px 16px;
         font-family: -apple-system, "Segoe UI", Roboto, Helvetica, Arial, sans-serif; }}
  header {{ max-width: 1120px; margin: 0 auto 28px; }}
  header h1 {{ font-size: 22px; }}
  header p {{ font-size: 14px; color: #4a5568; margin-top: 6px; }}
  main {{ display: flex; flex-wrap: wrap; gap: 32px; justify-content: center; }}
  figure {{ width: 540px; }}
  figcaption {{ font-size: 13px; color: #4a5568; margin-top: 10px; }}
  .frame {{ width: 540px; height: 540px; overflow: hidden; border-radius: 12px;
            box-shadow: 0 8px 24px rgba(20, 27, 41, .18); }}
  .card {{ width: 1080px; height: 1080px; transform: scale(.5); transform-origin: top left;
           background: var(--bg); color: var(--text); padding: 96px;
           display: flex; flex-direction: column; }}
  .sku {{ font-size: 26px; letter-spacing: .18em; text-transform: uppercase; opacity: .6;
          border-left: 8px solid var(--accent); padding-left: 20px; }}
  .headline {{ font-size: 88px; line-height: 1.05; font-weight: 800; margin-top: 64px; }}
  .body {{ font-size: 36px; line-height: 1.4; opacity: .82; margin-top: 36px; }}
  .price {{ margin-top: auto; display: flex; align-items: baseline; gap: 32px; }}
  .now {{ font-size: 150px; font-weight: 800; color: var(--accent); }}
  .was {{ font-size: 60px; opacity: .5; }}
  .cta {{ align-self: flex-start; margin-top: 40px; background: var(--accent); color: var(--text);
          font-size: 40px; font-weight: 700; padding: 26px 60px; border-radius: 999px; }}
  .disclaimer {{ font-size: 24px; opacity: .6; margin-top: 48px; }}
  @media (max-width: 600px) {{
    figure, .frame {{ width: 324px; }}
    .frame {{ height: 324px; }}
    .card {{ transform: scale(.3); }}
  }}
</style></head>
<body>
<header><h1>Banner preview</h1>
<p>Headline, body and CTA are validated model text. Price, old price, palette and disclaimer are placed
by code from product data and brand policy.</p></header>
<main>{"".join(cards)}
</main>
</body></html>
"""

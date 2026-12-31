"""
Sadguru AI Assistant — Backend Engine
-------------------------------------
Integrated directly into the standalone Sadguru Chapati Center website.
Features:
- Always reads live product names, categories, retail/wholesale prices, MOQs,
  availability, FAQs, and business policies straight from SQLite (zero hardcoded prices).
- Automatic language detection & replies in English, Marathi (मराठी), and Hindi (हिंदी).
- Full 8-step order booking flow with live wholesale/retail calculation,
  order summary review BEFORE confirmation, Pending order creation in SQLite,
  and prefilled WhatsApp message (never auto-confirms when WhatsApp opens).
- Optional backend-only AI API (GEMINI_API_KEY or OPENAI_API_KEY via env vars)
  with strict grounding guardrails and graceful deterministic fallback.
- Anti-spam rate limiting and strict per-session isolation.
"""

from __future__ import annotations

import hashlib
import json
import os
import re
import time
import urllib.error
import urllib.parse
import urllib.request
from collections import defaultdict, deque
from datetime import datetime
from typing import Any

import db

# In-memory sliding-window rate limiter (anti-spam)
_RATE_BUCKETS: dict[str, deque[float]] = defaultdict(deque)
RATE_LIMIT_MAX = 25
RATE_LIMIT_WINDOW_SEC = 60

# Multilingual product keyword aliases mapped to canonical product slugs
PRODUCT_ALIASES: dict[str, list[str]] = {
    "plain-chapati": ["plain chapati", "plain roti", "साधी चपाती", "सादी चपाती", "सादी रोटी", "चपाती", "chapati", "chapathi", "roti"],
    "ghadi-chapati": ["ghadi chapati", "ghadi", "layered chapati", "layered", "घडी चपाती", "घडी", "घडीची चपाती"],
    "phulka": ["phulka", "fulka", "फुलका", "फुलके"],
    "jowar-bhakri": ["jowar bhakri", "jawar bhakri", "jowar", "jawar", "ज्वारी भाकरी", "ज्वारीची भाकरी", "ज्वारी", "ज्वार भाकरी", "ज्वार"],
    "bajra-bhakri": ["bajra bhakri", "bajara bhakri", "bajri bhakri", "bajarichi bhakri", "bajra", "bajara", "bajri", "बाजरी भाकरी", "बाजरीची भाकरी", "बाजरी", "बाजरा भाकरी", "बाजरा"],
    "rice-bhakri": ["rice bhakri", "tandalachi bhakri", "tandul bhakri", "rice", "तांदळाची भाकरी", "तांदूळ भाकरी", "चावल भाकरी"],
    "kadak-jowar-bhakri": ["kadak jowar", "kadak jawar", "कडक ज्वारी", "कड़क ज्वार"],
    "kadak-bajra-bhakri": ["kadak bajra", "kadak bajara", "kadak bajri", "कडक बाजरी", "कड़क बाजरा"],
    "kadak-nachni-bhakri": ["kadak nachni", "nachni", "ragi", "नाचणी भाकरी", "नाचणी", "रागी भाकरी", "रागी"],
    "kadak-corn-bhakri": ["kadak corn", "corn bhakri", "makka", "makki", "मका भाकरी", "मका", "मक्का भाकरी", "मक्का"],
    "jaggery-puran-poli": ["jaggery puran poli", "gulachi puran poli", "gul puran poli", "jaggery", "gulachi", "गुळाची पुरणपोळी", "गूळ पुरणपोळी", "गुड़ पूरन पोली", "पुरणपोळी", "पूरन पोली", "puran poli", "puranpoli"],
    "sugar-puran-poli": ["sugar puran poli", "sakhar puran poli", "sakhar", "साखरेची पुरणपोळी", "साखर पुरणपोळी", "चीनी पूरन पोली"],
    "ready-ukdicha-modak": ["ready ukdiche modak", "ready ukdicha modak", "ready modak", "ukdiche modak", "ukdicha modak", "steamed modak", "उकडीचे मोदक", "तयार मोदक", "मोदक"],
    "frozen-ukdicha-modak": ["frozen ukdiche modak", "frozen ukdicha modak", "frozen modak", "फ्रोझन मोदक", "फ्रोजन मोदक"],
    "flavoured-modak": ["flavoured modak", "flavored modak", "flavor modak", "फ्लेवर्ड मोदक"],
    "aloo-paratha": ["aloo paratha", "alu paratha", "potato paratha", "aloo", "आलू पराठा", "बटाटा पराठा"],
    "paneer-paratha": ["paneer paratha", "paneer", "पनीर पराठा", "पनीर"],
    "assorted-parathas": ["other paratha", "other parathas", "custom paratha", "paratha", "इतर पराठे", "अन्य पराठे", "पराठा", "पराठे"],
}

ORDER_FIELDS = [
    "product",
    "quantity",
    "order_type",
    "customer_name",
    "customer_phone",
    "delivery_address",
    "delivery_date",
    "delivery_time",
]


def _fmt_inr(amount: float | None) -> str:
    if amount is None:
        return "On Request"
    val = float(amount)
    return f"₹{int(val)}" if val.is_integer() else f"₹{val:.2f}"


def check_rate_limit(identifier: str) -> bool:
    """Return True if request is allowed; False if rate-limited."""
    now = time.monotonic()
    bucket = _RATE_BUCKETS[identifier]
    while bucket and (now - bucket[0]) > RATE_LIMIT_WINDOW_SEC:
        bucket.popleft()
    if len(bucket) >= RATE_LIMIT_MAX:
        return False
    bucket.append(now)
    return True


def hash_ip(ip_addr: str) -> str:
    return hashlib.sha256((ip_addr or "unknown").encode("utf-8")).hexdigest()[:16]


def detect_language(text: str, previous_lang: str = "en") -> str:
    """Detect English ('en'), Marathi ('mr'), or Hindi ('hi') from Devanagari or Romanized cues."""
    t = (text or "").strip().lower()
    if not t:
        return previous_lang or "en"

    has_devanagari = bool(re.search(r"[\u0900-\u097F]", t))
    if has_devanagari:
        mr_markers = ["आहे", "आहेत", "किंमत", "काय", "कसे", "ऑर्डर", "भाकरी", "पुरणपोळी", "होय", "नाही", "मला", "पाहिजे", "किती", "मोफत", "संपर्क", "पत्ता", "वेळ", "नोंदवा", "ताज्या", "तुमचे", "कृपया", "माहिती", "सांगा", "मिळेल", "होलसेल", "कमीत कमी", "ळ"]
        hi_markers = ["है", "हैं", "क्या", "कैसे", "मुझे", "चाहिए", "कितना", "कितने", "कीमत", "मुफ्त", "पता", "समय", "बताओ", "बताइए", "मिलता", "मिलेगा", "ऑर्डर करना", "कम से कम", "रेट क्या"]
        mr_score = sum(1 for m in mr_markers if m in t)
        hi_score = sum(1 for m in hi_markers if m in t)
        if mr_score > hi_score:
            return "mr"
        if hi_score > mr_score:
            return "hi"
        return previous_lang if previous_lang in ("mr", "hi") else "mr"

    # Romanized Marathi / Hindi detection
    roman_mr = {"kay", "aahe", "ahe", "kiti", "kasa", "mala", "pahije", "bhav", "dya", "sanga", "mofat", "marathi", "bajarichi", "jwarichi", "tandalachi", "gulachi"}
    roman_hi = {"kya", "hai", "hain", "kitna", "kitne", "chahiye", "batao", "bataiye", "muft", "hindi", "kimat", "kaise", "milega", "mujhe"}
    tokens = set(re.findall(r"[a-z]+", t))
    if tokens & roman_mr and len(tokens & roman_mr) >= len(tokens & roman_hi):
        return "mr"
    if tokens & roman_hi:
        return "hi"
    return "en"


def load_live_context(conn) -> dict[str, Any]:
    """Load strictly live website data from SQLite so nothing is ever hardcoded."""
    site = db.get_settings(conn)
    cb_rows = conn.execute("SELECT key, value FROM chatbot_settings").fetchall()
    cb_settings = {r["key"]: r["value"] for r in cb_rows}

    categories = [
        dict(r) for r in conn.execute(
            "SELECT id, slug, name, tagline FROM categories WHERE is_active = 1 ORDER BY display_order, id"
        ).fetchall()
    ]
    products = [
        dict(r) for r in conn.execute(
            """
            SELECT p.id, p.slug, p.name, p.short_description, p.price, p.wholesale_price,
                   p.retail_min_qty, p.wholesale_min_qty, p.unit, p.is_active,
                   c.name AS category_name, c.slug AS category_slug
            FROM products p
            JOIN categories c ON c.id = p.category_id
            WHERE c.is_active = 1
            ORDER BY c.display_order ASC, p.display_order ASC, p.id ASC
            """
        ).fetchall()
    ]
    faqs = [
        dict(r) for r in conn.execute(
            "SELECT question, answer, language, keywords FROM chatbot_faqs WHERE is_active = 1 ORDER BY display_order, id"
        ).fetchall()
    ]
    return {
        "site": site,
        "cb": cb_settings,
        "categories": categories,
        "products": products,
        "active_products": [p for p in products if p["is_active"]],
        "faqs": faqs,
    }


def match_product(text: str, active_products: list[dict[str, Any]]) -> dict[str, Any] | None:
    """Find the most specific matching active product from user text."""
    t = (text or "").lower().strip()
    if not t:
        return None

    # First check exact/longest product name match
    by_slug = {p["slug"]: p for p in active_products}
    candidates: list[tuple[int, dict[str, Any]]] = []

    for p in active_products:
        pname = p["name"].lower()
        if pname in t:
            candidates.append((len(pname) + 100, p))

    for slug, aliases in PRODUCT_ALIASES.items():
        if slug not in by_slug:
            continue
        for alias in aliases:
            if alias.lower() in t:
                candidates.append((len(alias), by_slug[slug]))

    if not candidates:
        return None
    candidates.sort(key=lambda x: x[0], reverse=True)
    return candidates[0][1]


def compute_product_price(product: dict[str, Any], qty: int) -> dict[str, Any]:
    rt_min = int(product.get("retail_min_qty") or 10)
    ws_min = int(product.get("wholesale_min_qty") or 100)
    rt_price = float(product["price"]) if product.get("price") is not None else None
    ws_price = float(product["wholesale_price"]) if product.get("wholesale_price") is not None else None

    is_ws = qty >= ws_min and ws_price is not None
    if rt_price is None and ws_price is None:
        return {
            "tier": "On Request",
            "unit_price": None,
            "line_total": None,
            "retail_min_qty": rt_min,
            "wholesale_min_qty": ws_min,
            "is_wholesale": False,
        }
    unit_price = ws_price if is_ws else (rt_price if rt_price is not None else ws_price)
    return {
        "tier": "Wholesale" if is_ws else "Retail",
        "unit_price": unit_price,
        "line_total": round(unit_price * qty, 2) if unit_price is not None else None,
        "retail_min_qty": rt_min,
        "wholesale_min_qty": ws_min,
        "is_wholesale": is_ws,
    }


def _format_price_list(active_products: list[dict[str, Any]], lang: str) -> str:
    if lang == "mr":
        lines = ["येथे आमचे ताजे दर (प्रति नग ₹) आहेत:"]
    elif lang == "hi":
        lines = ["यहाँ हमारे ताज़ा दाम (प्रति पीस ₹) हैं:"]
    else:
        lines = ["Here are our latest live prices (per piece, ₹):"]

    current_cat = None
    for p in active_products:
        if p["category_name"] != current_cat:
            current_cat = p["category_name"]
            ws_min = int(p.get("wholesale_min_qty") or 100)
            lines.append(f"\n• {current_cat} (WS min {ws_min} pcs):")
        ws = _fmt_inr(p["wholesale_price"])
        rt = _fmt_inr(p["price"])
        if p["price"] is None and p["wholesale_price"] is None:
            lines.append(f"  - {p['name']}: On Request")
        else:
            lines.append(f"  - {p['name']}: Wholesale {ws} | Retail {rt}")

    if lang == "mr":
        lines.append("\nरिटेल किमान: 10 नग प्रति प्रॉडक्ट. सर्व ऑर्डर्सवर मोफत होम डिलिव्हरी!")
    elif lang == "hi":
        lines.append("\nरिटेल न्यूनतम: 10 पीस प्रति प्रोडक्ट। सभी ऑर्डर्स पर मुफ्त होम डिलीवरी!")
    else:
        lines.append("\nRetail minimum: 10 pcs per product. FREE home delivery on all orders!")
    return "\n".join(lines)


def _format_product_reply(p: dict[str, Any], lang: str, qty_hint: int | None = None) -> str:
    ws = _fmt_inr(p["wholesale_price"])
    rt = _fmt_inr(p["price"])
    rt_min = int(p.get("retail_min_qty") or 10)
    ws_min = int(p.get("wholesale_min_qty") or 100)

    if not p.get("is_active", 1):
        if lang == "mr":
            return f"सध्या {p['name']} तात्पुरते उपलब्ध नाही."
        if lang == "hi":
            return f"फ़िलहाल {p['name']} उपलब्ध नहीं है।"
        return f"{p['name']} is currently unavailable."

    calc_line = ""
    if qty_hint is not None and qty_hint >= rt_min:
        c = compute_product_price(p, qty_hint)
        if c["unit_price"] is not None:
            if lang == "mr":
                calc_line = f"\n{qty_hint} नगसाठी ({c['tier']} दर {_fmt_inr(c['unit_price'])}/नग): एकूण {_fmt_inr(c['line_total'])} (मोफत डिलिव्हरी)."
            elif lang == "hi":
                calc_line = f"\n{qty_hint} पीस के लिए ({c['tier']} रेट {_fmt_inr(c['unit_price'])}/पीस): कुल {_fmt_inr(c['line_total'])} (मुफ्त डिलीवरी)।"
            else:
                calc_line = f"\nFor {qty_hint} pcs ({c['tier']} rate {_fmt_inr(c['unit_price'])}/pc): Total {_fmt_inr(c['line_total'])} (FREE delivery)."
    elif qty_hint is not None and qty_hint < rt_min:
        if lang == "mr":
            calc_line = f"\nनोंद: रिटेल ऑर्डरसाठी किमान {rt_min} नग आवश्यक आहेत."
        elif lang == "hi":
            calc_line = f"\nनोट: रिटेल ऑर्डर के लिए न्यूनतम {rt_min} पीस ज़रूरी हैं।"
        else:
            calc_line = f"\nNote: Retail minimum order is {rt_min} pcs per product."

    if lang == "mr":
        return (
            f"{p['name']} ({p['category_name']}):\n"
            f"• होलसेल दर: {ws} / नग (किमान {ws_min} नग)\n"
            f"• रिटेल दर: {rt} / नग (किमान {rt_min} नग)\n"
            f"• मोफत होम डिलिव्हरी उपलब्ध.{calc_line}\n"
            f"ऑर्डर करायची असल्यास 'Place an Order' वर क्लिक करा."
        )
    if lang == "hi":
        return (
            f"{p['name']} ({p['category_name']}):\n"
            f"• होलसेल रेट: {ws} / पीस (न्यूनतम {ws_min} पीस)\n"
            f"• रिटेल रेट: {rt} / पीस (न्यूनतम {rt_min} पीस)\n"
            f"• मुफ्त होम डिलीवरी उपलब्ध।{calc_line}\n"
            f"ऑर्डर करने के लिए 'Place an Order' पर क्लिक करें।"
        )
    return (
        f"{p['name']} ({p['category_name']}):\n"
        f"• Wholesale: {ws} / piece (min {ws_min} pcs)\n"
        f"• Retail: {rt} / piece (min {rt_min} pcs)\n"
        f"• FREE home delivery on all orders.{calc_line}\n"
        f"Would you like to place an order?"
    )


def _match_faq(text: str, faqs: list[dict[str, Any]], lang: str) -> dict[str, Any] | None:
    t = (text or "").lower()
    best: tuple[int, dict[str, Any]] | None = None
    for f in faqs:
        score = 0
        if f["language"] == lang:
            score += 1
        kws = [k.strip().lower() for k in (f.get("keywords") or "").split(",") if k.strip()]
        hits = sum(1 for k in kws if k in t)
        if hits == 0 and f["question"].lower() not in t:
            continue
        score += hits * 3
        if best is None or score > best[0]:
            best = (score, f)
    return best[1] if best else None


def _build_system_prompt(ctx: dict[str, Any], lang: str) -> str:
    site = ctx["site"]
    cb = ctx["cb"]
    product_lines = []
    for p in ctx["products"]:
        status = "Available" if p["is_active"] else "Unavailable"
        product_lines.append(
            f"- {p['name']} ({p['category_name']}): Wholesale={_fmt_inr(p['wholesale_price'])} (min {p['wholesale_min_qty']} pcs), Retail={_fmt_inr(p['price'])} (min {p['retail_min_qty']} pcs), Status={status}"
        )
    faq_lines = [f"Q: {f['question']}\nA: {f['answer']}" for f in ctx["faqs"]]
    delivery_time = cb.get("delivery_time_note") or "Not configured — DO NOT promise any specific delivery time."
    service_areas = cb.get("service_areas_note") or "Not configured — only state Katraj, Pune, Maharashtra as business location."

    lang_name = {"mr": "Marathi (मराठी)", "hi": "Hindi (हिंदी)"}.get(lang, "English")
    return (
        f"You are {cb.get('assistant_name', 'Sadguru AI Assistant')}, the official customer support assistant for "
        f"{site.get('business_name', 'Sadguru Chapati Center')} ({site.get('tagline', '')}).\n"
        f"Respond concisely, warmly, and clearly in {lang_name}.\n\n"
        "STRICT RULES:\n"
        "1. Use ONLY the live prices and rules listed below. NEVER invent prices, discounts, stock status, delivery times, or service areas.\n"
        "2. Retail minimum order: 10 pieces per individual product. Below wholesale minimum = Retail rate.\n"
        "3. Wholesale quantity is counted SEPARATELY per individual product (NEVER combine different products).\n"
        "4. Home delivery is FREE on all orders (zero delivery charges).\n"
        f"5. Business location: {site.get('address_line', 'Katraj, Pune, Maharashtra')}. Contact/WhatsApp: {site.get('phone_display', '+91 70204 94844')}.\n"
        f"6. Delivery time policy: {delivery_time}\n"
        f"7. Service areas note: {service_areas}\n"
        "8. If asked about anything uncertain or unconfigured, invite the customer to contact our team on WhatsApp (+91 70204 94844).\n\n"
        "LIVE PRODUCT CATALOG (₹ per piece):\n" + "\n".join(product_lines) + "\n\n"
        "ADMIN KNOWLEDGE:\n" + (cb.get("custom_knowledge") or "") + "\n\n"
        "FAQs:\n" + "\n".join(faq_lines)
    )


def call_external_ai(user_message: str, ctx: dict[str, Any], lang: str, history: list[dict[str, str]]) -> str | None:
    """
    Call Gemini or OpenAI API securely from backend using env vars.
    Returns None cleanly if unconfigured or unavailable (triggering deterministic fallback).
    """
    gemini_key = os.environ.get("GEMINI_API_KEY", "").strip()
    openai_key = os.environ.get("OPENAI_API_KEY", "").strip()
    system_prompt = _build_system_prompt(ctx, lang)

    if gemini_key:
        model = os.environ.get("GEMINI_MODEL", "gemini-2.0-flash")
        url = f"https://generativelanguage.googleapis.com/v1beta/models/{model}:generateContent?key={urllib.parse.quote(gemini_key)}"
        contents = []
        for h in history[-6:]:
            role = "user" if h["role"] == "user" else "model"
            contents.append({"role": role, "parts": [{"text": h["content"]}]})
        contents.append({"role": "user", "parts": [{"text": user_message}]})
        payload = {
            "system_instruction": {"parts": [{"text": system_prompt}]},
            "contents": contents,
            "generationConfig": {"temperature": 0.3, "maxOutputTokens": 450},
        }
        try:
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={"Content-Type": "application/json"},
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return data["candidates"][0]["content"]["parts"][0]["text"].strip()
        except Exception:
            return None

    if openai_key:
        model = os.environ.get("OPENAI_MODEL", "gpt-4o-mini")
        url = "https://api.openai.com/v1/chat/completions"
        messages = [{"role": "system", "content": system_prompt}]
        for h in history[-6:]:
            messages.append({"role": h["role"], "content": h["content"]})
        messages.append({"role": "user", "content": user_message})
        payload = {"model": model, "messages": messages, "temperature": 0.3, "max_tokens": 450}
        try:
            req = urllib.request.Request(
                url,
                data=json.dumps(payload).encode("utf-8"),
                headers={
                    "Content-Type": "application/json",
                    "Authorization": f"Bearer {openai_key}",
                },
                method="POST",
            )
            with urllib.request.urlopen(req, timeout=8) as resp:
                data = json.loads(resp.read().decode("utf-8"))
                return data["choices"][0]["message"]["content"].strip()
        except Exception:
            return None

    return None


def _prompt_for_step(step: str, state: dict[str, Any], lang: str, extra: str = "") -> str:
    product_name = state.get("product_name", "")
    rt_min = state.get("retail_min_qty", 10)
    ws_min = state.get("wholesale_min_qty", 100)
    prompts = {
        "product": {
            "en": "Which product would you like to order? (e.g., Plain Chapati, Ghadi Chapati, Phulka, Jowar/Bajra/Rice Bhakri, Kadak Bhakri, Jaggery/Sugar Puran Poli, Ready/Frozen/Flavoured Modak, Aloo/Paneer Paratha)",
            "mr": "तुम्हाला कोणता प्रॉडक्ट ऑर्डर करायचा आहे? (उदा. Plain Chapati, Ghadi Chapati, Phulka, Jowar/Bajra/Rice Bhakri, Puran Poli, Modak, Paratha)",
            "hi": "आप कौन-सा प्रोडक्ट ऑर्डर करना चाहते हैं? (जैसे Plain Chapati, Ghadi Chapati, Phulka, Jowar/Bajra/Rice Bhakri, Puran Poli, Modak, Paratha)",
        },
        "quantity": {
            "en": f"How many pieces of {product_name} would you like? (Retail min: {rt_min} pcs; Wholesale rate starts at {ws_min} pcs)",
            "mr": f"{product_name} चे किती नग हवे आहेत? (रिटेल किमान: {rt_min} नग; होलसेल दर: {ws_min} नगपासून)",
            "hi": f"{product_name} के कितने पीस चाहिए? (रिटेल न्यूनतम: {rt_min} पीस; होलसेल रेट: {ws_min} पीस से)",
        },
        "order_type": {
            "en": f"Please select order type: Retail or Wholesale? (Note: Wholesale for {product_name} requires minimum {ws_min} pcs.)",
            "mr": f"ऑर्डर प्रकार निवडा: Retail की Wholesale? (टीप: {product_name} साठी होलसेलला किमान {ws_min} नग लागतात.)",
            "hi": f"ऑर्डर का प्रकार चुनें: Retail या Wholesale? (नोट: {product_name} के होलसेल के लिए न्यूनतम {ws_min} पीस ज़रूरी हैं।)",
        },
        "customer_name": {
            "en": "Please enter your full name:",
            "mr": "कृपया तुमचे पूर्ण नाव सांगा:",
            "hi": "कृपया अपना पूरा नाम लिखें:",
        },
        "customer_phone": {
            "en": "Please enter your 10-digit mobile / WhatsApp number:",
            "mr": "कृपया तुमचा 10 अंकी मोबाईल / व्हॉट्सअॅप नंबर सांगा:",
            "hi": "कृपया अपना 10 अंकों का मोबाइल / व्हाट्सएप नंबर लिखें:",
        },
        "delivery_address": {
            "en": "Please enter your complete delivery address (flat/house no., society, landmark, area):",
            "mr": "कृपया तुमचा पूर्ण डिलिव्हरी पत्ता सांगा (फ्लॅट/घर क्र., सोसायटी, लँडमार्क, परिसर):",
            "hi": "कृपया अपना पूरा डिलीवरी पता लिखें (फ्लैट/मकान नं., सोसायटी, लैंडमार्क, एरिया):",
        },
        "delivery_date": {
            "en": "What is your preferred delivery date? (e.g., Tomorrow or DD-MM-YYYY)",
            "mr": "तुम्हाला डिलिव्हरी कोणत्या तारखेला हवी आहे? (उदा. उद्या किंवा DD-MM-YYYY)",
            "hi": "आप किस तारीख को डिलीवरी चाहते हैं? (जैसे कल या DD-MM-YYYY)",
        },
        "delivery_time": {
            "en": "What is your preferred delivery time? (Note: Final timing will be confirmed by our team on WhatsApp.)",
            "mr": "तुमची सोयीस्कर डिलिव्हरी वेळ सांगा? (टीप: अंतिम वेळ आमची टीम व्हॉट्सअॅपवर कन्फर्म करेल.)",
            "hi": "आपकी पसंदीदा डिलीवरी टाइमिंग क्या है? (नोट: अंतिम समय हमारी टीम व्हाट्सएप पर कन्फर्म करेगी।)",
        },
    }
    msg = prompts[step].get(lang, prompts[step]["en"])
    return f"{extra}\n\n{msg}".strip() if extra else msg


def _build_order_summary_dict(state: dict[str, Any], product: dict[str, Any]) -> dict[str, Any]:
    qty = int(state["quantity"])
    pricing = compute_product_price(product, qty)
    return {
        "customer_name": state["customer_name"],
        "customer_phone": state["customer_phone"],
        "delivery_address": state["delivery_address"],
        "delivery_date": state["delivery_date"],
        "delivery_time": state["delivery_time"],
        "product_id": product["id"],
        "product_name": product["name"],
        "quantity": qty,
        "order_type_requested": state.get("order_type", pricing["tier"]),
        "applied_tier": pricing["tier"],
        "unit_price": pricing["unit_price"],
        "line_total": pricing["line_total"],
        "delivery_charge": "FREE (₹0)",
    }


def _handle_order_flow(
    conn,
    ctx: dict[str, Any],
    state: dict[str, Any],
    text: str,
    action: str,
    lang: str,
) -> dict[str, Any]:
    t_low = text.strip().lower()

    if action == "cancel_order" or t_low in ("cancel", "stop", "रद्द", "रद्द करा", "बंद करा"):
        return {
            "reply": {
                "en": "Order draft cancelled. How else can I help you?",
                "mr": "ऑर्डर ड्राफ्ट रद्द केला आहे. मी अजून काय मदत करू शकतो?",
                "hi": "ऑर्डर ड्राफ्ट रद्द कर दिया गया है। मैं और क्या मदद कर सकता हूँ?",
            }[lang],
            "new_state": {},
            "intent": "order_cancelled",
            "order_summary": None,
            "whatsapp_url": None,
        }

    # Explicit confirmation step
    if action == "confirm_order" or (state.get("step") == "review" and t_low in ("confirm", "yes", "ok", "approve", "होय", "कन्फर्म", "हाँ", "कन्फर्म करा")):
        product = next((p for p in ctx["active_products"] if p["id"] == state.get("product_id")), None)
        if not product:
            return {
                "reply": "Sorry, that product is no longer available. Please start a fresh order.",
                "new_state": {},
                "intent": "order_error",
                "order_summary": None,
                "whatsapp_url": None,
            }
        summary = _build_order_summary_dict(state, product)
        order_code = db.generate_order_code(conn)
        now = datetime.now().isoformat(timespec="seconds")
        site = ctx["site"]
        wa_num = re.sub(r"\D+", "", site.get("whatsapp_number", "917020494844")) or "917020494844"

        price_str = _fmt_inr(summary["unit_price"])
        total_str = _fmt_inr(summary["line_total"]) if summary["line_total"] is not None else "Price on Request"
        wa_lines = [
            f"*{site.get('business_name', 'Sadguru Chapati Center')} — AI Assistant Order Request*",
            f"Order Ref: *{order_code}* (Status: Pending Confirmation)",
            "",
            "*Customer Details*",
            f"Name: {summary['customer_name']}",
            f"Mobile: {summary['customer_phone']}",
            f"Delivery Address: {summary['delivery_address']}",
            f"Preferred Date: {summary['delivery_date']}",
            f"Preferred Time: {summary['delivery_time']}",
            "",
            "*Order Item*",
            f"1. {summary['product_name']} × {summary['quantity']} pcs",
            f"Order Type: {summary['applied_tier']} ({price_str}/pc)",
            f"Home Delivery: FREE (₹0)",
            f"*Total Amount:* {total_str}",
            "",
            "Please confirm availability and final delivery time. Thank you!",
        ]
        wa_message = "\n".join(wa_lines)
        wa_url = f"https://wa.me/{wa_num}?text={urllib.parse.quote(wa_message)}"

        instructions = f"AI Assistant Order | Type: {summary['order_type_requested']} | Preferred: {summary['delivery_date']} {summary['delivery_time']}"
        cur = conn.execute(
            """
            INSERT INTO orders
            (order_code, customer_name, customer_phone, delivery_address, instructions, total_amount, has_unpriced_items, status, whatsapp_message, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'Pending', ?, ?, ?)
            """,
            (
                order_code,
                summary["customer_name"],
                summary["customer_phone"],
                summary["delivery_address"],
                instructions,
                summary["line_total"],
                1 if summary["line_total"] is None else 0,
                wa_message,
                now,
                now,
            ),
        )
        conn.execute(
            """
            INSERT INTO order_items (order_id, product_id, product_name, quantity, unit_price, price_tier, line_total)
            VALUES (?, ?, ?, ?, ?, ?, ?)
            """,
            (
                cur.lastrowid,
                summary["product_id"],
                summary["product_name"],
                summary["quantity"],
                summary["unit_price"],
                summary["applied_tier"],
                summary["line_total"],
            ),
        )
        conn.commit()

        reply_map = {
            "en": f"Your order request #{order_code} has been saved with status **Pending** (it is NOT confirmed until our team confirms on WhatsApp).\n\nClick below to send your order details on WhatsApp (+91 70204 94844).",
            "mr": f"तुमची ऑर्डर विनंती #{order_code} **Pending** स्टेटससह सेव्ह झाली आहे (आमची टीम व्हॉट्सअॅपवर कन्फर्म करेपर्यंत ऑर्डर कन्फर्म मानली जाणार नाही).\n\nव्हॉट्सअॅपवर तपशील पाठवण्यासाठी खालील बटणावर क्लिक करा.",
            "hi": f"आपका ऑर्डर अनुरोध #{order_code} **Pending** स्थिति के साथ सेव हो गया है (हमारी टीम के व्हाट्सएप पर कन्फर्म करने तक ऑर्डर कन्फर्म नहीं माना जाएगा)।\n\nव्हाट्सएप पर विवरण भेजने के लिए नीचे बटन दबाएँ।",
        }
        return {
            "reply": reply_map[lang],
            "new_state": {},
            "intent": "order_submitted",
            "order_summary": None,
            "order_code": order_code,
            "whatsapp_url": wa_url,
            "whatsapp_message": wa_message,
        }

    step = state.get("step", "product")

    if step == "product":
        matched = match_product(text, ctx["active_products"])
        if not matched:
            return {
                "reply": _prompt_for_step(
                    "product",
                    state,
                    lang,
                    extra={
                        "en": "I couldn't find that exact product. Please pick one from our available menu (or type 'cancel' to exit).",
                        "mr": "हा प्रॉडक्ट सापडला नाही. कृपया आमच्या उपलब्ध मेनूमधून नाव निवडा (रद्द करण्यासाठी 'cancel' लिहा).",
                        "hi": "यह प्रोडक्ट नहीं मिला। कृपया उपलब्ध मेन्यू से नाम चुनें (रद्द करने के लिए 'cancel' लिखें)।",
                    }[lang],
                ),
                "new_state": state,
                "intent": "order_booking",
                "order_summary": None,
                "whatsapp_url": None,
            }
        state.update({
            "product_id": matched["id"],
            "product_name": matched["name"],
            "retail_min_qty": int(matched.get("retail_min_qty") or 10),
            "wholesale_min_qty": int(matched.get("wholesale_min_qty") or 100),
            "step": "quantity",
        })
        return {
            "reply": _prompt_for_step("quantity", state, lang),
            "new_state": state,
            "intent": "order_booking",
            "order_summary": None,
            "whatsapp_url": None,
        }

    if step == "quantity":
        num_match = re.search(r"\d+", text)
        if not num_match:
            return {
                "reply": _prompt_for_step(
                    "quantity",
                    state,
                    lang,
                    extra={
                        "en": "Please enter a valid number of pieces (e.g., 10, 50, 100).",
                        "mr": "कृपया योग्य संख्या लिहा (उदा. 10, 50, 100).",
                        "hi": "कृपया सही संख्या लिखें (जैसे 10, 50, 100)।",
                    }[lang],
                ),
                "new_state": state,
                "intent": "order_booking",
                "order_summary": None,
                "whatsapp_url": None,
            }
        qty = int(num_match.group(0))
        rt_min = int(state.get("retail_min_qty") or 10)
        if qty < rt_min:
            return {
                "reply": _prompt_for_step(
                    "quantity",
                    state,
                    lang,
                    extra={
                        "en": f"Minimum retail order quantity for {state['product_name']} is {rt_min} pieces per product.",
                        "mr": f"{state['product_name']} साठी रिटेल किमान ऑर्डर {rt_min} नग आहे.",
                        "hi": f"{state['product_name']} के लिए न्यूनतम रिटेल ऑर्डर {rt_min} पीस है।",
                    }[lang],
                ),
                "new_state": state,
                "intent": "order_booking",
                "order_summary": None,
                "whatsapp_url": None,
            }
        if qty > 50000:
            return {
                "reply": "For orders above 50,000 pieces, please contact our team directly on WhatsApp (+91 70204 94844).",
                "new_state": state,
                "intent": "order_booking",
                "order_summary": None,
                "whatsapp_url": None,
            }
        state["quantity"] = qty
        state["step"] = "order_type"
        return {
            "reply": _prompt_for_step("order_type", state, lang),
            "new_state": state,
            "intent": "order_booking",
            "order_summary": None,
            "whatsapp_url": None,
        }

    if step == "order_type":
        ws_min = int(state.get("wholesale_min_qty") or 100)
        qty = int(state.get("quantity") or 10)
        if any(w in t_low for w in ("wholesale", "bulk", "होलसेल", "थोक", "ws")):
            state["order_type"] = "Wholesale" if qty >= ws_min else "Retail"
            note = ""
            if qty < ws_min:
                note = {
                    "en": f"Note: Since {qty} pcs is below the {ws_min} pcs wholesale minimum for {state['product_name']}, **Retail pricing** applies automatically.",
                    "mr": f"टीप: {qty} नग हे {state['product_name']} च्या {ws_min} नग होलसेल मर्यादेपेक्षा कमी असल्याने **रिटेल दर** लागू होतील.",
                    "hi": f"नोट: {qty} पीस {state['product_name']} के {ws_min} पीस होलसेल न्यूनतम से कम हैं, इसलिए **रिटेल रेट** लागू होगा।",
                }[lang]
        elif any(w in t_low for w in ("retail", "रिटेल", "किरकोळ")):
            state["order_type"] = "Retail"
            note = ""
        else:
            return {
                "reply": _prompt_for_step("order_type", state, lang),
                "new_state": state,
                "intent": "order_booking",
                "order_summary": None,
                "whatsapp_url": None,
            }
        state["step"] = "customer_name"
        return {
            "reply": _prompt_for_step("customer_name", state, lang, extra=note),
            "new_state": state,
            "intent": "order_booking",
            "order_summary": None,
            "whatsapp_url": None,
        }

    if step == "customer_name":
        if len(text.strip()) < 2:
            return {"reply": _prompt_for_step("customer_name", state, lang), "new_state": state, "intent": "order_booking", "order_summary": None, "whatsapp_url": None}
        state["customer_name"] = text.strip()[:80]
        state["step"] = "customer_phone"
        return {"reply": _prompt_for_step("customer_phone", state, lang), "new_state": state, "intent": "order_booking", "order_summary": None, "whatsapp_url": None}

    if step == "customer_phone":
        digits = re.sub(r"\D+", "", text)
        if len(digits) < 10:
            return {
                "reply": _prompt_for_step(
                    "customer_phone",
                    state,
                    lang,
                    extra={"en": "Please enter a valid 10-digit mobile number.", "mr": "कृपया वैध 10 अंकी मोबाईल नंबर द्या.", "hi": "कृपया सही 10 अंकों का मोबाइल नंबर दें।"}[lang],
                ),
                "new_state": state,
                "intent": "order_booking",
                "order_summary": None,
                "whatsapp_url": None,
            }
        state["customer_phone"] = digits[-12:]
        state["step"] = "delivery_address"
        return {"reply": _prompt_for_step("delivery_address", state, lang), "new_state": state, "intent": "order_booking", "order_summary": None, "whatsapp_url": None}

    if step == "delivery_address":
        if len(text.strip()) < 6:
            return {
                "reply": _prompt_for_step(
                    "delivery_address",
                    state,
                    lang,
                    extra={"en": "Please enter a slightly more complete address.", "mr": "कृपया थोडा अधिक पूर्ण पत्ता द्या.", "hi": "कृपया थोड़ा पूरा पता लिखें।"}[lang],
                ),
                "new_state": state,
                "intent": "order_booking",
                "order_summary": None,
                "whatsapp_url": None,
            }
        state["delivery_address"] = text.strip()[:260]
        state["step"] = "delivery_date"
        return {"reply": _prompt_for_step("delivery_date", state, lang), "new_state": state, "intent": "order_booking", "order_summary": None, "whatsapp_url": None}

    if step == "delivery_date":
        state["delivery_date"] = text.strip()[:60] or "Flexible"
        state["step"] = "delivery_time"
        return {"reply": _prompt_for_step("delivery_time", state, lang), "new_state": state, "intent": "order_booking", "order_summary": None, "whatsapp_url": None}

    if step == "delivery_time":
        state["delivery_time"] = text.strip()[:60] or "Flexible"
        state["step"] = "review"
        product = next((p for p in ctx["active_products"] if p["id"] == state.get("product_id")), None)
        summary = _build_order_summary_dict(state, product)
        reply_map = {
            "en": "Please review your complete order summary below before confirming. Click **Confirm & Send on WhatsApp** to proceed (orders remain *Pending* until confirmed by our team).",
            "mr": "कृपया कन्फर्म करण्यापूर्वी तुमचा संपूर्ण ऑर्डर सारांश तपासा. पुढे जाण्यासाठी **Confirm & Send on WhatsApp** वर क्लिक करा (आमची टीम कन्फर्म करेपर्यंत ऑर्डर *Pending* राहील).",
            "hi": "कन्फर्म करने से पहले कृपया अपना पूरा ऑर्डर सारांश देखें। आगे बढ़ने के लिए **Confirm & Send on WhatsApp** दबाएँ (टीम कन्फर्म करने तक ऑर्डर *Pending* रहेगा)।",
        }
        return {
            "reply": reply_map[lang],
            "new_state": state,
            "intent": "order_review",
            "order_summary": summary,
            "whatsapp_url": None,
        }

    return {"reply": _prompt_for_step("product", state, lang), "new_state": {"step": "product"}, "intent": "order_booking", "order_summary": None, "whatsapp_url": None}


def process_chat_message(
    conn,
    session_row: dict[str, Any],
    user_message: str,
    action: str = "",
) -> dict[str, Any]:
    """Main entry point processing one customer turn securely."""
    ctx = load_live_context(conn)
    cb = ctx["cb"]
    site = ctx["site"]
    active_products = ctx["active_products"]
    prev_lang = session_row.get("language") or "en"
    lang = detect_language(user_message, prev_lang) if user_message and not action else prev_lang
    state = json.loads(session_row.get("order_state_json") or "{}")
    used_ai = 0
    order_summary = None
    order_code = None
    whatsapp_url = None
    handoff = False
    intent = "general"

    t_low = (user_message or "").strip().lower()

    # Check if customer is currently inside order booking flow or explicitly confirming/cancelling
    if action in ("confirm_order", "cancel_order") or (state.get("step") and action in ("", "send_message")):
        res = _handle_order_flow(conn, ctx, state, user_message, action, lang)
        state = res["new_state"]
        reply = res["reply"]
        intent = res["intent"]
        order_summary = res.get("order_summary")
        order_code = res.get("order_code")
        whatsapp_url = res.get("whatsapp_url")
    elif action == "start_order" or (any(k in t_low for k in ("place an order", "place order", "book order", "i want to order", "order karaychi", "ऑर्डर करायची", "ऑर्डर करना")) and len(t_low) < 60):
        matched = match_product(user_message, active_products)
        if matched:
            state = {
                "product_id": matched["id"],
                "product_name": matched["name"],
                "retail_min_qty": int(matched.get("retail_min_qty") or 10),
                "wholesale_min_qty": int(matched.get("wholesale_min_qty") or 100),
                "step": "quantity",
            }
            reply = _prompt_for_step("quantity", state, lang)
        else:
            state = {"step": "product"}
            reply = _prompt_for_step("product", state, lang)
        intent = "order_booking"
    elif action == "view_prices" or any(k in t_low for k in ("price list", "all prices", "menu", "rates", "दर यादी", "सगळे दर", "सभी रेट", "सभी दाम", "कीमत सूची")):
        reply = _format_price_list(active_products, lang)
        intent = "prices"
    elif action == "wholesale_enquiry" or any(k in t_low for k in ("wholesale", "bulk order", "bulk", "होलसेल", "थोक")):
        intent = "wholesale"
        reply = {
            "en": (
                "Wholesale Order Rules:\n"
                "• Chapati, Regular Bhakri, Kadak Bhakri, Modak, Paratha: **Min 100 pcs per product**\n"
                "• Puran Poli: **Min 50 pcs per variety**\n"
                "• Different products cannot be combined to reach wholesale minimums.\n"
                "• Orders below wholesale minimum are billed at Retail rates.\n"
                "• **FREE home delivery** on all orders.\n\n"
                "Ask me any product name for its exact live wholesale rate, or click **Place an Order**."
            ),
            "mr": (
                "होलसेल ऑर्डर नियम:\n"
                "• चपाती, भाकरी, कडक भाकरी, मोदक, पराठा: **किमान 100 नग प्रति प्रॉडक्ट**\n"
                "• पुरणपोळी: **किमान 50 नग प्रति प्रकार**\n"
                "• वेगवेगळे प्रॉडक्ट्स एकत्र करून होलसेल मर्यादा मोजली जात नाही.\n"
                "• किमान होलसेलपेक्षा कमी ऑर्डरला रिटेल दर लागू होतात.\n"
                "• सर्व ऑर्डर्सवर **मोफत होम डिलिव्हरी**.\n\n"
                "अचूक दरासाठी प्रॉडक्टचे नाव विचारा किंवा **Place an Order** निवडा."
            ),
            "hi": (
                "होलसेल ऑर्डर नियम:\n"
                "• चपाती, भाकरी, कड़क भाकरी, मोदक, पराठा: **न्यूनतम 100 पीस प्रति प्रोडक्ट**\n"
                "• पूरन पोली: **न्यूनतम 50 पीस प्रति वेरायटी**\n"
                "• अलग-अलग प्रोडक्ट मिलाकर होलसेल मात्रा नहीं गिनी जाती।\n"
                "• होलसेल न्यूनतम से कम ऑर्डर पर रिटेल रेट लागू होते हैं।\n"
                "• सभी ऑर्डर्स पर **मुफ्त होम डिलीवरी**।\n\n"
                "सटीक रेट जानने के लिए प्रोडक्ट का नाम लिखें या **Place an Order** चुनें।"
            ),
        }[lang]
    elif action == "retail_enquiry" or any(k in t_low for k in ("retail", "रिटेल", "किरकोळ")):
        intent = "retail"
        reply = {
            "en": (
                "Retail Order Rules:\n"
                "• Minimum **10 pieces per individual product**.\n"
                "• Orders below the wholesale minimum (100 pcs; 50 pcs for Puran Poli) use Retail rates.\n"
                "• **FREE home delivery** on all orders — zero delivery charges.\n\n"
                "Ask me any product name to check its live retail rate, or click **Place an Order**."
            ),
            "mr": (
                "रिटेल ऑर्डर नियम:\n"
                "• किमान **10 नग प्रति प्रॉडक्ट**.\n"
                "• होलसेल मर्यादेपेक्षा कमी (100 नग; पुरणपोळीसाठी 50 नग) ऑर्डरला रिटेल दर लागू होतात.\n"
                "• सर्व ऑर्डर्सवर **मोफत होम डिलिव्हरी**.\n\n"
                "अचूक रिटेल दरासाठी प्रॉडक्टचे नाव विचारा किंवा **Place an Order** निवडा."
            ),
            "hi": (
                "रिटेल ऑर्डर नियम:\n"
                "• न्यूनतम **10 पीस प्रति प्रोडक्ट**.\n"
                "• होलसेल न्यूनतम (100 पीस; पूरन पोली के लिए 50 पीस) से कम ऑर्डर पर रिटेल रेट लागू होते हैं।\n"
                "• सभी ऑर्डर्स पर **मुफ्त होम डिलीवरी**।\n\n"
                "सटीक रिटेल रेट के लिए प्रोडक्ट का नाम लिखें या **Place an Order** चुनें।"
            ),
        }[lang]
    elif action == "delivery_info" or any(k in t_low for k in ("delivery", "shipping", "charge", "डिलिव्हरी", "डिलीवरी", "घरपोच")):
        intent = "delivery"
        extra_time = f"\n• Delivery timings: {cb['delivery_time_note']}" if cb.get("delivery_time_note") else ""
        extra_area = f"\n• Service areas: {cb['service_areas_note']}" if cb.get("service_areas_note") else ""
        reply = {
            "en": f"Delivery Information:\n• **FREE home delivery** on all orders (no delivery charges).\n• Business Location: {site.get('address_line', 'Katraj, Pune, Maharashtra')}\n• Contact / WhatsApp: {site.get('phone_display', '+91 70204 94844')}{extra_time}{extra_area}",
            "mr": f"डिलिव्हरी माहिती:\n• सर्व ऑर्डर्सवर **मोफत होम डिलिव्हरी** (कोणतेही डिलिव्हरी शुल्क नाही).\n• पत्ता: {site.get('address_line', 'Katraj, Pune, Maharashtra')}\n• संपर्क / व्हॉट्सअॅप: {site.get('phone_display', '+91 70204 94844')}{extra_time}{extra_area}",
            "hi": f"डिलीवरी जानकारी:\n• सभी ऑर्डर्स पर **मुफ्त होम डिलीवरी** (कोई डिलीवरी चार्ज नहीं).\n• पता: {site.get('address_line', 'Katraj, Pune, Maharashtra')}\n• संपर्क / व्हाट्सएप: {site.get('phone_display', '+91 70204 94844')}{extra_time}{extra_area}",
        }[lang]
        if not cb.get("delivery_time_note") or not cb.get("service_areas_note"):
            reply += {
                "en": "\nFor exact delivery time or area confirmation, please chat with our team on WhatsApp.",
                "mr": "\nअचूक डिलिव्हरी वेळ किंवा परिसरासाठी कृपया व्हॉट्सअॅपवर आमच्या टीमशी संपर्क साधा.",
                "hi": "\nसटीक डिलीवरी समय या क्षेत्र की पुष्टि के लिए कृपया व्हाट्सएप पर हमारी टीम से बात करें।",
            }[lang]
    elif action == "contact_us" or any(k in t_low for k in ("contact", "phone", "number", "address", "location", "संपर्क", "नंबर", "पत्ता", "पता")):
        intent = "contact"
        reply = {
            "en": f"Sadguru Chapati Center\n• Location: {site.get('address_line', 'Katraj, Pune, Maharashtra')}\n• Phone / WhatsApp: {site.get('phone_display', '+91 70204 94844')}\n• Serving: Homes, Hotels, Restaurants, Catering, Events & Bulk Orders\n• Delivery: FREE Home Delivery",
            "mr": f"सद्गुरु चपाती सेंटर\n• पत्ता: {site.get('address_line', 'Katraj, Pune, Maharashtra')}\n• फोन / व्हॉट्सअॅप: {site.get('phone_display', '+91 70204 94844')}\n• सेवा: घरे, हॉटेल्स, रेस्टॉरंट्स, केटरिंग, कार्यक्रम आणि बल्क ऑर्डर्स\n• डिलिव्हरी: मोफत होम डिलिव्हरी",
            "hi": f"सद्गुरु चपाती सेंटर\n• पता: {site.get('address_line', 'Katraj, Pune, Maharashtra')}\n• फोन / व्हाट्सएप: {site.get('phone_display', '+91 70204 94844')}\n• सेवा: घर, होटल, रेस्टोरेंट, कैटरिंग, कार्यक्रम और बल्क ऑर्डर्स\n• डिलीवरी: मुफ्त होम डिलीवरी",
        }[lang]
    elif action == "human_support" or any(k in t_low for k in ("human", "agent", "person", "call me", "talk to", "मदत", "माणसाशी", "इंसान")):
        intent = "human_support"
        handoff = True
        wa_num = re.sub(r"\D+", "", site.get("whatsapp_number", "917020494844")) or "917020494844"
        whatsapp_url = f"https://wa.me/{wa_num}?text={urllib.parse.quote('Hello Sadguru Chapati Center, I would like to speak with your support team.')}"
        if cb.get("human_support_enabled", "1") == "1":
            reply = cb.get("human_support_note") or f"Please connect directly with our team on WhatsApp: {site.get('phone_display', '+91 70204 94844')}"
        else:
            reply = f"Direct WhatsApp contact: {site.get('phone_display', '+91 70204 94844')}"
    else:
        # Check live product match first (guaranteed zero hallucinated prices!)
        matched_prod = match_product(user_message, ctx["products"])
        faq = _match_faq(user_message, ctx["faqs"], lang)
        qty_m = re.search(r"\b(\d{1,5})\b", user_message or "")
        qty_hint = int(qty_m.group(1)) if qty_m else None

        if matched_prod and any(w in t_low for w in ("price", "rate", "cost", "how much", "kitna", "kiti", "bhav", "किंमत", "दर", "भाव", "किती", "कितना", "avail", "available", "उपलब्ध", "pcs", "piece", "नग", "पीस")):
            reply = _format_product_reply(matched_prod, lang, qty_hint=qty_hint)
            intent = "product_price"
        elif matched_prod and len(t_low.split()) <= 4:
            reply = _format_product_reply(matched_prod, lang, qty_hint=qty_hint)
            intent = "product_price"
        elif faq:
            reply = faq["answer"]
            intent = "faq"
        else:
            # Try optional external AI API (strictly backend env vars)
            recent_rows = conn.execute(
                "SELECT role, content FROM chatbot_messages WHERE session_id = ? ORDER BY id DESC LIMIT 6",
                (session_row["id"],),
            ).fetchall()
            history = [dict(r) for r in reversed(recent_rows)]
            ai_reply = call_external_ai(user_message, ctx, lang, history)
            if ai_reply:
                reply = ai_reply
                used_ai = 1
                intent = "ai_response"
            elif matched_prod:
                reply = _format_product_reply(matched_prod, lang, qty_hint=qty_hint)
                intent = "product_price"
            else:
                # Graceful helpful fallback in the customer's detected language
                reply = {
                    "en": (
                        f"I'm {cb.get('assistant_name', 'Sadguru AI Assistant')}! I can help you with:\n"
                        "• Live wholesale & retail prices for all products\n"
                        "• Minimum order quantities (10 retail / 100 wholesale / 50 for Puran Poli)\n"
                        "• Free home delivery & Katraj contact info\n"
                        "• Booking an order to send on WhatsApp\n\n"
                        "Tap any quick button below or ask a specific product name (e.g., Plain Chapati, Bajra Bhakri, Jaggery Puran Poli)."
                    ),
                    "mr": (
                        "मी **सद्गुरु एआय असिस्टंट** आहे! मी तुम्हाला यात मदत करू शकतो:\n"
                        "• सर्व प्रॉडक्ट्सचे ताजे होलसेल व रिटेल दर\n"
                        "• किमान ऑर्डर नियम (10 रिटेल / 100 होलसेल / पुरणपोळीसाठी 50)\n"
                        "• मोफत होम डिलिव्हरी व संपर्क माहिती\n"
                        "• व्हॉट्सअॅपवर ऑर्डर तयार करणे\n\n"
                        "खालील बटण वापरा किंवा कोणत्याही प्रॉडक्टचे नाव विचारा."
                    ),
                    "hi": (
                        "मैं **सद्गुरु एआई असिस्टंट** हूँ! मैं आपकी इनमें मदद कर सकता हूँ:\n"
                        "• सभी प्रोडक्ट्स के ताज़ा होलसेल और रिटेल रेट\n"
                        "• न्यूनतम ऑर्डर नियम (10 रिटेल / 100 होलसेल / पूरन पोली के लिए 50)\n"
                        "• मुफ्त होम डिलीवरी और संपर्क जानकारी\n"
                        "• व्हाट्सएप के लिए ऑर्डर तैयार करना\n\n"
                        "नीचे दिए गए बटन चुनें या किसी प्रोडक्ट का नाम पूछें।"
                    ),
                }[lang]
                intent = "fallback"

    # Persist conversation & update session state
    now = datetime.now().isoformat(timespec="seconds")
    if user_message:
        conn.execute(
            "INSERT INTO chatbot_messages (session_id, role, content, language, intent, used_ai, created_at) VALUES (?, 'user', ?, ?, ?, 0, ?)",
            (session_row["id"], user_message[:1000], lang, intent, now),
        )
    conn.execute(
        "INSERT INTO chatbot_messages (session_id, role, content, language, intent, used_ai, created_at) VALUES (?, 'assistant', ?, ?, ?, ?, ?)",
        (session_row["id"], reply, lang, intent, used_ai, now),
    )

    cust_label = state.get("customer_name") or session_row.get("customer_label") or "Website Visitor"
    new_handoff = 1 if (handoff or session_row.get("handoff_requested")) else 0
    new_handoff_status = "Open" if handoff else (session_row.get("handoff_status") or "None")

    conn.execute(
        """
        UPDATE chatbot_sessions
        SET language = ?, order_state_json = ?, customer_label = ?,
            message_count = message_count + 1,
            handoff_requested = ?, handoff_status = ?, updated_at = ?
        WHERE id = ?
        """,
        (lang, json.dumps(state), cust_label, new_handoff, new_handoff_status, now, session_row["id"]),
    )
    conn.commit()

    return {
        "reply": reply,
        "language": lang,
        "intent": intent,
        "used_ai": bool(used_ai),
        "in_order_flow": bool(state.get("step")),
        "order_step": state.get("step"),
        "order_summary": order_summary,
        "order_code": order_code,
        "whatsapp_url": whatsapp_url,
        "handoff": handoff,
    }

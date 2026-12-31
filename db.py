"""
Standalone SQLite database module for Sadguru Chapati Center Website.
Completely separate from any desktop/mobile application database.
"""

from __future__ import annotations

import os
import sqlite3
from datetime import datetime
from pathlib import Path
from typing import Any

from werkzeug.security import generate_password_hash

BASE_DIR = Path(__file__).resolve().parent
DATA_DIR = BASE_DIR / "data"
DB_PATH = Path(os.environ.get("SADGURU_WEB_DB_PATH", str(DATA_DIR / "sadguru_website.db")))


def get_connection() -> sqlite3.Connection:
    DATA_DIR.mkdir(parents=True, exist_ok=True)
    DB_PATH.parent.mkdir(parents=True, exist_ok=True)
    conn = sqlite3.connect(str(DB_PATH), timeout=15)
    conn.row_factory = sqlite3.Row
    conn.execute("PRAGMA foreign_keys = ON")
    conn.execute("PRAGMA journal_mode = WAL")
    return conn


def _ensure_column(conn: sqlite3.Connection, table: str, column: str, definition: str) -> None:
    cols = {row["name"] for row in conn.execute(f"PRAGMA table_info({table})").fetchall()}
    if column not in cols:
        conn.execute(f"ALTER TABLE {table} ADD COLUMN {column} {definition}")


def init_db() -> None:
    """Create schema, run idempotent migrations, and seed official master catalog & policies."""
    with get_connection() as conn:
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS admins (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                username TEXT NOT NULL UNIQUE,
                password_hash TEXT NOT NULL,
                full_name TEXT NOT NULL DEFAULT 'Administrator',
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS categories (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                slug TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                tagline TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '',
                hero_image TEXT NOT NULL DEFAULT '',
                display_order INTEGER NOT NULL DEFAULT 0,
                is_active INTEGER NOT NULL DEFAULT 1
            );

            CREATE TABLE IF NOT EXISTS products (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                category_id INTEGER NOT NULL,
                slug TEXT NOT NULL UNIQUE,
                name TEXT NOT NULL,
                short_description TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '',
                price REAL,
                wholesale_price REAL,
                retail_min_qty INTEGER NOT NULL DEFAULT 10,
                wholesale_min_qty INTEGER NOT NULL DEFAULT 100,
                unit TEXT NOT NULL DEFAULT 'per piece',
                image_url TEXT NOT NULL DEFAULT '',
                is_popular INTEGER NOT NULL DEFAULT 0,
                is_active INTEGER NOT NULL DEFAULT 1,
                display_order INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL,
                FOREIGN KEY (category_id) REFERENCES categories(id) ON DELETE RESTRICT
            );

            CREATE TABLE IF NOT EXISTS orders (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_code TEXT NOT NULL UNIQUE,
                customer_name TEXT NOT NULL,
                customer_phone TEXT NOT NULL,
                delivery_address TEXT NOT NULL,
                instructions TEXT NOT NULL DEFAULT '',
                total_amount REAL,
                has_unpriced_items INTEGER NOT NULL DEFAULT 0,
                status TEXT NOT NULL DEFAULT 'Pending',
                whatsapp_message TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS order_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                order_id INTEGER NOT NULL,
                product_id INTEGER,
                product_name TEXT NOT NULL,
                quantity INTEGER NOT NULL,
                unit_price REAL,
                price_tier TEXT NOT NULL DEFAULT 'Retail',
                line_total REAL,
                FOREIGN KEY (order_id) REFERENCES orders(id) ON DELETE CASCADE,
                FOREIGN KEY (product_id) REFERENCES products(id) ON DELETE SET NULL
            );

            CREATE TABLE IF NOT EXISTS enquiries (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                name TEXT NOT NULL,
                phone TEXT NOT NULL,
                email TEXT NOT NULL DEFAULT '',
                enquiry_type TEXT NOT NULL DEFAULT 'General',
                message TEXT NOT NULL DEFAULT '',
                status TEXT NOT NULL DEFAULT 'New',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS services (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                slug TEXT NOT NULL UNIQUE,
                title TEXT NOT NULL,
                short_description TEXT NOT NULL DEFAULT '',
                description TEXT NOT NULL DEFAULT '',
                icon_name TEXT NOT NULL DEFAULT 'check',
                image_url TEXT NOT NULL DEFAULT '',
                display_order INTEGER NOT NULL DEFAULT 0,
                is_active INTEGER NOT NULL DEFAULT 1
            );

            CREATE TABLE IF NOT EXISTS gallery_items (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                title TEXT NOT NULL,
                category TEXT NOT NULL DEFAULT 'Chapatis',
                caption TEXT NOT NULL DEFAULT '',
                image_url TEXT NOT NULL,
                display_order INTEGER NOT NULL DEFAULT 0,
                is_active INTEGER NOT NULL DEFAULT 1,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS testimonials (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                customer_name TEXT NOT NULL,
                role_or_area TEXT NOT NULL DEFAULT '',
                quote TEXT NOT NULL,
                rating INTEGER NOT NULL DEFAULT 5,
                is_active INTEGER NOT NULL DEFAULT 1,
                display_order INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS site_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL DEFAULT '',
                label TEXT NOT NULL DEFAULT '',
                group_name TEXT NOT NULL DEFAULT 'general',
                updated_at TEXT NOT NULL
            );
            """
        )

        # Idempotent schema migrations for existing DBs
        _ensure_column(conn, "products", "wholesale_price", "REAL")
        _ensure_column(conn, "products", "retail_min_qty", "INTEGER NOT NULL DEFAULT 10")
        _ensure_column(conn, "products", "wholesale_min_qty", "INTEGER NOT NULL DEFAULT 100")
        _ensure_column(conn, "order_items", "price_tier", "TEXT NOT NULL DEFAULT 'Retail'")

        # ------------------------------------------------------------------
        # Sadguru AI Assistant Chatbot Tables (additive — preserves all data)
        # ------------------------------------------------------------------
        conn.executescript(
            """
            CREATE TABLE IF NOT EXISTS chatbot_settings (
                key TEXT PRIMARY KEY,
                value TEXT NOT NULL DEFAULT '',
                label TEXT NOT NULL DEFAULT '',
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS chatbot_faqs (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                question TEXT NOT NULL,
                answer TEXT NOT NULL,
                language TEXT NOT NULL DEFAULT 'en',
                keywords TEXT NOT NULL DEFAULT '',
                is_active INTEGER NOT NULL DEFAULT 1,
                display_order INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS chatbot_sessions (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_token TEXT NOT NULL UNIQUE,
                customer_label TEXT NOT NULL DEFAULT 'Website Visitor',
                language TEXT NOT NULL DEFAULT 'en',
                order_state_json TEXT NOT NULL DEFAULT '{}',
                message_count INTEGER NOT NULL DEFAULT 0,
                handoff_requested INTEGER NOT NULL DEFAULT 0,
                handoff_status TEXT NOT NULL DEFAULT 'None',
                ip_hash TEXT NOT NULL DEFAULT '',
                created_at TEXT NOT NULL,
                updated_at TEXT NOT NULL
            );

            CREATE TABLE IF NOT EXISTS chatbot_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                session_id INTEGER NOT NULL,
                role TEXT NOT NULL,
                content TEXT NOT NULL,
                language TEXT NOT NULL DEFAULT 'en',
                intent TEXT NOT NULL DEFAULT 'general',
                used_ai INTEGER NOT NULL DEFAULT 0,
                created_at TEXT NOT NULL,
                FOREIGN KEY (session_id) REFERENCES chatbot_sessions(id) ON DELETE CASCADE
            );
            """
        )

        now = datetime.now().isoformat(timespec="seconds")

        # Seed default Chatbot Settings (safe INSERT OR IGNORE so admin edits persist)
        chatbot_settings_seed = [
            ("enabled", "1", "Enable Chatbot on Website"),
            ("assistant_name", "Sadguru AI Assistant", "Chatbot Display Name"),
            (
                "welcome_message",
                "Namaste! Welcome to Sadguru Chapati Center. I'm Sadguru AI Assistant — ask me about wholesale & retail prices, minimum quantities, free home delivery, or place an order in English, मराठी, or हिंदी.",
                "Welcome Message",
            ),
            ("human_support_enabled", "1", "Enable Talk to Human Support"),
            (
                "human_support_note",
                "Our Katraj team is happy to help directly on WhatsApp or call: +91 70204 94844.",
                "Human Support Message",
            ),
            ("delivery_time_note", "", "Configured Delivery Time / Slot Note (optional — leave blank to avoid promising unconfigured times)"),
            ("service_areas_note", "", "Configured Service Areas (optional — leave blank to avoid promising unconfigured areas)"),
            (
                "custom_knowledge",
                "Sadguru Chapati Center prepares hygienic, fresh Indian flatbreads and traditional Maharashtrian specialties in Katraj, Pune, Maharashtra. We serve homes, hotels, restaurants, catering, events, and bulk orders. All orders include FREE home delivery with zero delivery charges.",
                "Additional Business Knowledge / Notes",
            ),
        ]
        for key, value, label in chatbot_settings_seed:
            conn.execute(
                "INSERT OR IGNORE INTO chatbot_settings (key, value, label, updated_at) VALUES (?, ?, ?, ?)",
                (key, value, label, now),
            )

        # Seed starter FAQs only when empty
        if conn.execute("SELECT COUNT(*) FROM chatbot_faqs").fetchone()[0] == 0:
            starter_faqs = [
                (
                    "Do you offer free home delivery?",
                    "Yes! Sadguru Chapati Center offers FREE home delivery on all retail and wholesale orders — zero delivery charges.",
                    "en",
                    "free delivery,shipping,charge,charges,home delivery",
                    1,
                ),
                (
                    "What is the minimum order quantity?",
                    "Retail orders require a minimum of 10 pieces per individual product. Wholesale rates apply at 100 pieces per product (50 pieces per variety for Puran Poli). Different products cannot be combined to meet wholesale minimums.",
                    "en",
                    "minimum,moq,min qty,least,combine",
                    2,
                ),
                (
                    "होम डिलिव्हरी मोफत आहे का?",
                    "होय! सद्गुरु चपाती सेंटरच्या सर्व रिटेल आणि होलसेल ऑर्डर्सवर मोफत होम डिलिव्हरी उपलब्ध आहे. कोणतेही डिलिव्हरी शुल्क नाही.",
                    "mr",
                    "डिलिव्हरी,मोफत,चार्ज,घरपोच,delivery",
                    3,
                ),
                (
                    "क्या होम डिलीवरी फ्री है?",
                    "जी हाँ! सद्गुरु चपाती सेंटर के सभी रिटेल और होलसेल ऑर्डर्स पर बिल्कुल मुफ्त होम डिलीवरी है। कोई डिलीवरी चार्ज नहीं लगता।",
                    "hi",
                    "डिलीवरी,फ्री,मुफ्त,चार्ज,delivery",
                    4,
                ),
            ]
            for q, a, lang, kw, order in starter_faqs:
                conn.execute(
                    """
                    INSERT INTO chatbot_faqs (question, answer, language, keywords, is_active, display_order, created_at)
                    VALUES (?, ?, ?, ?, 1, ?, ?)
                    """,
                    (q, a, lang, kw, order, now),
                )

        # Seed default admin account only when none exist
        admin_count = conn.execute("SELECT COUNT(*) FROM admins").fetchone()[0]
        if admin_count == 0:
            default_user = os.environ.get("SADGURU_ADMIN_USER", "admin")
            default_pass = os.environ.get("SADGURU_ADMIN_PASS", "Sadguru@2026")
            conn.execute(
                "INSERT INTO admins (username, password_hash, full_name, created_at) VALUES (?, ?, ?, ?)",
                (default_user, generate_password_hash(default_pass), "Sadguru Website Admin", now),
            )

        # Official 6 categories (preserving existing slugs like 'bhakri' and 'puran-poli')
        categories = [
            (
                "chapati",
                "Chapati",
                "Soft, wholesome whole-wheat staples crafted fresh daily.",
                "Prepared from selected whole-wheat flour in our hygienic Katraj kitchen. Retail minimum 10 pcs per product; wholesale rate applies at 100+ pcs per product with FREE home delivery.",
                "/static/images/products/plain-chapati.jpg",
                1,
            ),
            (
                "bhakri",
                "Regular Bhakri",
                "Authentic Maharashtrian Jowar, Bajra & Rice bhakris.",
                "Traditional hand-patted Maharashtrian millet and rice flatbreads crafted fresh for daily meals and festive thalis. Retail minimum 10 pcs; wholesale rate applies at 100+ pcs per product.",
                "/static/images/products/jowar-bhakri.jpg",
                2,
            ),
            (
                "kadak-bhakri",
                "Kadak Bhakri",
                "Crisp, slow-roasted Jowar, Bajra, Nachni & Corn bhakris.",
                "Slow-roasted until crisp and golden for travel, snacks, gifting, and everyday accompaniment. Retail minimum 10 pcs; wholesale minimum 100 pcs per product at ₹15/piece.",
                "/static/images/products/kadak-bhakri.jpg",
                3,
            ),
            (
                "puran-poli",
                "Puran Poli",
                "Festive sweetness sealed inside golden, paper-soft layers.",
                "Prepared with slow-cooked chana dal, aromatic cardamom, nutmeg, and pure jaggery or sugar. Retail minimum 10 pcs; special wholesale minimum of just 50+ pcs per product.",
                "/static/images/products/jaggery-puran-poli.jpg",
                4,
            ),
            (
                "modak",
                "Modak",
                "Ready, Frozen & Flavoured authentic Ukdiche Modaks.",
                "Hand-pleated Maharashtrian modaks crafted for Ganesh Utsav, festive prasad, and catering. Retail minimum 10 pcs; wholesale rate applies at 100+ pcs per product.",
                "/static/images/products/ready-modak.jpg",
                5,
            ),
            (
                "paratha",
                "Paratha",
                "Aloo, Paneer & custom paratha varieties made to order.",
                "Flaky, generously stuffed whole-wheat parathas prepared fresh for households, hotels, and events. Retail minimum 10 pcs; wholesale rate applies at 100+ pcs per product.",
                "/static/images/products/parathas.jpg",
                6,
            ),
        ]
        for slug, name, tagline, desc, img, order in categories:
            conn.execute(
                """
                INSERT INTO categories (slug, name, tagline, description, hero_image, display_order, is_active)
                VALUES (?, ?, ?, ?, ?, ?, 1)
                ON CONFLICT(slug) DO UPDATE SET
                    name = excluded.name,
                    tagline = excluded.tagline,
                    description = excluded.description,
                    hero_image = excluded.hero_image,
                    display_order = excluded.display_order,
                    is_active = 1
                """,
                (slug, name, tagline, desc, img, order),
            )

        # Deactivate legacy 'other' category after migrating its items
        other_cat = conn.execute("SELECT id FROM categories WHERE slug = 'other'").fetchone()

        cat_map = {
            row["slug"]: row["id"]
            for row in conn.execute("SELECT id, slug FROM categories").fetchall()
        }

        # Official Master Product List (all prices in ₹ per piece)
        # (cat_slug, slug, name, short_desc, desc, wholesale_price, retail_price, retail_min, wholesale_min, unit, image_url, is_popular, order)
        master_products = [
            # Chapati
            (
                "chapati",
                "plain-chapati",
                "Plain Chapati",
                "Everyday soft whole-wheat chapati prepared fresh with consistent thickness.",
                "Crafted from clean whole-wheat atta and filtered water, our Plain Chapati is light, soft, and balanced for daily household meals, tiffins, hotels, and corporate kitchens.",
                7.0,
                10.0,
                10,
                100,
                "per piece",
                "/static/images/products/plain-chapati.jpg",
                1,
                1,
            ),
            (
                "chapati",
                "ghadi-chapati",
                "Ghadi Chapati (Layered)",
                "Traditional Maharashtrian folded layered chapati that stays soft for hours.",
                "Folded in classic triangular layers (ghadi) and roasted gently for delicate softness inside and light warmth outside. Preferred for tiffins, travel, and family lunches.",
                8.0,
                10.0,
                10,
                100,
                "per piece",
                "/static/images/products/ghadi-chapati.jpg",
                1,
                2,
            ),
            (
                "chapati",
                "phulka",
                "Phulka",
                "Light, airy flame-puffed whole-wheat roti made without excess oil.",
                "Thin, feathery whole-wheat rotis puffed directly to achieve soft blisters and a clean homely taste. Ideal for light dinners, health-conscious households, and restaurant service.",
                6.0,
                9.0,
                10,
                100,
                "per piece",
                "/static/images/products/phulka.jpg",
                1,
                3,
            ),
            # Regular Bhakri
            (
                "bhakri",
                "jowar-bhakri",
                "Jowar Bhakri",
                "Wholesome sorghum flatbread hand-patted for classic Maharashtrian flavour.",
                "Prepared from fresh jowar (sorghum) flour and roasted evenly for a soft interior with rustic edges. Naturally gluten-free grain choice suited for everyday balanced meals.",
                22.0,
                25.0,
                10,
                100,
                "per piece",
                "/static/images/products/jowar-bhakri.jpg",
                1,
                4,
            ),
            (
                "bhakri",
                "bajra-bhakri",
                "Bajra Bhakri",
                "Soft, nutritious pearl millet flatbread prepared fresh in authentic Maharashtrian style.",
                "Hearty, earthy bajra bhakri crafted in traditional Maharashtrian style and roasted gently on the tawa for soft, pliable texture. Pairs wonderfully with pitla, thecha, and seasonal vegetable curries.",
                22.0,
                25.0,
                10,
                100,
                "per piece",
                "/static/images/products/bajra-bhakri.jpg",
                1,
                5,
            ),
            (
                "bhakri",
                "rice-bhakri",
                "Rice Bhakri",
                "Soft, delicate white rice-flour bhakri (Tandalachi Bhakri).",
                "Made from fine steamed rice flour dough for a tender, velvety texture with subtly crisp edges. Loved alongside traditional Maharashtrian gravies and coastal curries.",
                22.0,
                25.0,
                10,
                100,
                "per piece",
                "/static/images/products/rice-bhakri.jpg",
                0,
                6,
            ),
            # Kadak Bhakri
            (
                "kadak-bhakri",
                "kadak-jowar-bhakri",
                "Kadak Jowar Bhakri",
                "Crisp, slow-roasted dry jowar bhakri with authentic rustic crunch.",
                "Carefully dry-roasted sorghum flatbread for extended freshness and crisp bite. Ideal for travel, snacks, tiffins, and traditional dry Maharashtrian accompaniments.",
                15.0,
                15.0,
                10,
                100,
                "per piece",
                "/static/images/products/kadak-bhakri.jpg",
                0,
                7,
            ),
            (
                "kadak-bhakri",
                "kadak-bajra-bhakri",
                "Kadak Bajra Bhakri",
                "Crunchy dry-roasted pearl millet bhakri with wholesome earthy flavour.",
                "Thin, crisp bajra bhakri roasted evenly for long shelf feel. Delicious with chutney, ghee, thecha, or warm tea.",
                15.0,
                15.0,
                10,
                100,
                "per piece",
                "/static/images/products/kadak-bhakri.jpg",
                0,
                8,
            ),
            (
                "kadak-bhakri",
                "kadak-nachni-bhakri",
                "Kadak Nachni Bhakri",
                "Nutritious crisp finger-millet (ragi) bhakri roasted to perfection.",
                "Naturally rich nachni (ragi) flatbread slow-roasted until crisp and light. A favourite wholesome crunch for health-conscious households.",
                15.0,
                15.0,
                10,
                100,
                "per piece",
                "/static/images/products/kadak-bhakri.jpg",
                0,
                9,
            ),
            (
                "kadak-bhakri",
                "kadak-corn-bhakri",
                "Kadak Corn Bhakri",
                "Golden crisp makka (corn) bhakri with mild natural sweetness.",
                "Lightly toasted corn flour kadak bhakri offering a distinct golden aroma and satisfying crisp texture for meals and snacks.",
                15.0,
                15.0,
                10,
                100,
                "per piece",
                "/static/images/products/kadak-bhakri.jpg",
                0,
                10,
            ),
            # Puran Poli
            (
                "puran-poli",
                "jaggery-puran-poli",
                "Jaggery Puran Poli",
                "Rich golden puran poli filled with chana dal, pure jaggery & cardamom.",
                "Our signature Gulachi Puran Poli features smooth, slow-cooked chana dal sweetened with rich traditional jaggery and fragrant nutmeg-cardamom inside thin, soft dough layers. Wholesale rate starts at 50 pcs.",
                30.0,
                35.0,
                10,
                50,
                "per piece",
                "/static/images/products/jaggery-puran-poli.jpg",
                1,
                11,
            ),
            (
                "puran-poli",
                "sugar-puran-poli",
                "Sugar Puran Poli",
                "Delicate pale-golden sweet poli stuffed with aromatic sugar-dal puran.",
                "Soft, evenly stuffed Sakhar Puran Poli prepared with finely ground chana dal, pure sugar, and warm spices. Crafted freshly for festivals, weddings, and family celebrations. Wholesale rate starts at 50 pcs.",
                30.0,
                35.0,
                10,
                50,
                "per piece",
                "/static/images/products/sugar-puran-poli.jpg",
                0,
                12,
            ),
            # Modak
            (
                "modak",
                "ready-ukdicha-modak",
                "Ready Ukdiche Modak",
                "Freshly steamed hand-pleated rice-flour modaks filled with coconut & jaggery.",
                "Traditional Maharashtrian steamed modaks shaped with fine pleats and filled with freshly grated coconut, pure jaggery, and cardamom. Ideal for Ganesh Utsav and festive prasad.",
                35.0,
                35.0,
                10,
                100,
                "per piece",
                "/static/images/products/ready-modak.jpg",
                1,
                13,
            ),
            (
                "modak",
                "frozen-ukdicha-modak",
                "Frozen Ukdiche Modak",
                "Hygienically packed ready-to-steam modaks for effortless festive serving.",
                "Hand-pleated Ukdiche Modaks chilled and sealed in clean food-grade packaging so households, caterers, and hotels can steam fresh authentic modaks whenever needed.",
                29.0,
                31.0,
                10,
                100,
                "per piece",
                "/static/images/products/frozen-modak.jpg",
                0,
                14,
            ),
            (
                "modak",
                "flavoured-modak",
                "Flavoured Modak",
                "Festive specialty ukdiche modaks crafted in rich seasonal flavours.",
                "Artisanal flavoured modaks prepared with the same delicate hand-pleating and hygienic standard — ideal for festive gifting, catering platters, and family occasions.",
                40.0,
                41.0,
                10,
                100,
                "per piece",
                "/static/images/products/ready-modak.jpg",
                0,
                15,
            ),
            # Paratha
            (
                "paratha",
                "aloo-paratha",
                "Aloo Paratha",
                "Hearty whole-wheat paratha stuffed with spiced homestyle potato filling.",
                "Freshly rolled whole-wheat Aloo Paratha filled generously with seasoned mashed potato, herbs, and balanced spices. Prepared cleanly for homes, hotels, and catering orders.",
                40.0,
                40.0,
                10,
                100,
                "per piece",
                "/static/images/products/parathas.jpg",
                1,
                16,
            ),
            (
                "paratha",
                "paneer-paratha",
                "Paneer Paratha",
                "Protein-rich whole-wheat paratha filled with soft seasoned cottage cheese.",
                "Soft, freshly prepared Paneer Paratha generously stuffed with finely crumbled cottage cheese and mild aromatic Indian spices. Ideal for restaurants, tiffins, and family meals.",
                60.0,
                70.0,
                10,
                100,
                "per piece",
                "/static/images/products/parathas.jpg",
                0,
                17,
            ),
            (
                "paratha",
                "assorted-parathas",
                "Other Parathas",
                "Custom paratha varieties prepared on request for retail & bulk orders.",
                "Looking for methi, masala, mixed-veg, layered, or custom stuffing parathas? Custom varieties are prepared fresh on request — contact us on WhatsApp for pricing and availability.",
                None,
                None,
                10,
                100,
                "per piece",
                "/static/images/products/parathas.jpg",
                0,
                18,
            ),
        ]

        for (
            cat_slug,
            slug,
            name,
            short_desc,
            desc,
            ws_price,
            rt_price,
            rt_min,
            ws_min,
            unit,
            img,
            popular,
            order,
        ) in master_products:
            conn.execute(
                """
                INSERT INTO products
                (category_id, slug, name, short_description, description, price, wholesale_price, retail_min_qty, wholesale_min_qty, unit, image_url, is_popular, is_active, display_order, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, 1, ?, ?, ?)
                ON CONFLICT(slug) DO UPDATE SET
                    category_id = excluded.category_id,
                    name = excluded.name,
                    short_description = excluded.short_description,
                    description = excluded.description,
                    price = excluded.price,
                    wholesale_price = excluded.wholesale_price,
                    retail_min_qty = excluded.retail_min_qty,
                    wholesale_min_qty = excluded.wholesale_min_qty,
                    unit = excluded.unit,
                    is_popular = excluded.is_popular,
                    is_active = 1,
                    display_order = excluded.display_order,
                    updated_at = excluded.updated_at
                """,
                (
                    cat_map[cat_slug],
                    slug,
                    name,
                    short_desc,
                    desc,
                    rt_price,
                    ws_price,
                    rt_min,
                    ws_min,
                    unit,
                    img,
                    popular,
                    order,
                    now,
                    now,
                ),
            )

        # Remove superseded generic 'kadak-bhakri' product now replaced by the 4 explicit Kadak variants
        conn.execute("UPDATE products SET is_active = 0 WHERE slug = 'kadak-bhakri'")
        if other_cat:
            conn.execute("UPDATE categories SET is_active = 0 WHERE id = ?", (other_cat["id"],))

        # Seed 8 Services
        services = [
            (
                "daily-chapati-supply",
                "Daily Chapati Supply",
                "Consistent morning and evening batches prepared fresh for households, messes, and tiffin services with FREE delivery.",
                "Dependable daily production schedules with uniform weight, softness, and clean food-grade packing. Retail minimum 10 pcs per product; wholesale rates at 100+ pcs.",
                "calendar",
                "/static/images/products/plain-chapati.jpg",
                1,
            ),
            (
                "bulk-chapati-orders",
                "Bulk Chapati Orders",
                "High-volume fresh chapati manufacturing at wholesale rates (100+ pcs per product).",
                "Planned batch cooking designed for corporate canteens, hostels, community kitchens, and institutional meal programs across Pune with zero delivery charges.",
                "layers",
                "/static/images/services/bulk-orders.jpg",
                2,
            ),
            (
                "hotel-restaurant-supply",
                "Hotel & Restaurant Supply",
                "Reliable B2B flatbread partner for restaurants, cloud kitchens, and hospitality brands.",
                "Standardised sizes, wholesale rates on minimum quantities, punctual dispatch, and hygienic handling help hospitality kitchens stay consistent during peak hours.",
                "building",
                "/static/images/services/kitchen-prep.jpg",
                3,
            ),
            (
                "catering-orders",
                "Catering Orders",
                "Tailored quantities of chapati, bhakri, puran poli, modaks, and parathas for caterers.",
                "Coordinate batch counts, product assortments, and delivery windows directly with our Katraj production team for smooth event execution.",
                "utensils",
                "/static/images/services/packaging.jpg",
                4,
            ),
            (
                "event-function-orders",
                "Event & Function Orders",
                "Traditional Indian breads crafted for weddings, pujas, festivals, and family gatherings.",
                "From soft ghadi chapatis to festive jaggery puran poli (wholesale MOQ 50 pcs) and steamed ukdiche modaks, we prepare fresh orders scaled to your guest list.",
                "sparkles",
                "/static/images/products/jaggery-puran-poli.jpg",
                5,
            ),
            (
                "frozen-chapati-supply",
                "Frozen Chapati & Modak Supply",
                "Chilled and neatly packed flatbreads and Frozen Ukdiche Modaks for convenient storage.",
                "Hygienically packed frozen products prepared for retailers, caterers, and families seeking authentic taste on demand.",
                "snowflake",
                "/static/images/products/frozen-modak.jpg",
                6,
            ),
            (
                "bhakri-puran-poli-orders",
                "Bhakri & Puran Poli Orders",
                "Authentic Jowar, Bajra, Rice, Kadak Bhakris (Jowar/Bajra/Nachni/Corn), and festive Puran Poli.",
                "Specialised traditional preparation led by experienced hands to bring genuine regional character to every thali and celebration.",
                "award",
                "/static/images/products/jowar-bhakri.jpg",
                7,
            ),
            (
                "home-delivery-pune",
                "Free Home Delivery Across Pune",
                "FREE home delivery on all retail and wholesale orders — no delivery charges apply.",
                "Place orders effortlessly through WhatsApp (min. 10 pcs per product) and enjoy free, cleanly packed doorstep delivery from Katraj across Pune.",
                "truck",
                "/static/images/services/packaging.jpg",
                8,
            ),
        ]

        for slug, title, short_desc, desc, icon, img, order in services:
            conn.execute(
                """
                INSERT INTO services
                (slug, title, short_description, description, icon_name, image_url, display_order, is_active)
                VALUES (?, ?, ?, ?, ?, ?, ?, 1)
                ON CONFLICT(slug) DO UPDATE SET
                    title = excluded.title,
                    short_description = excluded.short_description,
                    description = excluded.description,
                    icon_name = excluded.icon_name,
                    image_url = excluded.image_url,
                    display_order = excluded.display_order,
                    is_active = 1
                """,
                (slug, title, short_desc, desc, icon, img, order),
            )

        # Seed Gallery items only if table empty (preserves admin deletions & custom uploads)
        gallery_count = conn.execute("SELECT COUNT(*) FROM gallery_items").fetchone()[0]
        if gallery_count == 0:
            gallery_seed = [
                ("Fresh Whole-Wheat Chapatis", "Chapatis", "Warm whole-wheat chapatis plated fresh off the tawa.", "/static/images/hero/hero-chapati.jpg", 1),
                ("Soft Plain Chapati Stack", "Chapatis", "Uniform thickness and gentle golden roasting for everyday meals.", "/static/images/products/plain-chapati.jpg", 2),
                ("Traditional Ghadi Chapati", "Chapatis", "Folded Maharashtrian layered chapati brushed lightly with ghee.", "/static/images/products/ghadi-chapati.jpg", 3),
                ("Airy Flame-Puffed Phulka", "Chapatis", "Light, tender phulkas resting in lined woven cotton baskets.", "/static/images/products/phulka.jpg", 4),
                ("Hand-Patted Jowar Bhakri", "Bhakri", "Classic Maharashtrian sorghum flatbread with rustic texture.", "/static/images/products/jowar-bhakri.jpg", 5),
                ("Earthy Bajra Bhakri", "Bhakri", "Soft pearl millet bhakri roasted gently in traditional Maharashtrian style.", "/static/images/products/bajra-bhakri.jpg", 6),
                ("Delicate Rice Bhakri", "Bhakri", "Tender snow-white Tandalachi Bhakri with crisp delicate edges.", "/static/images/products/rice-bhakri.jpg", 7),
                ("Crisp Kadak Bhakri", "Bhakri", "Dry-roasted Jowar, Bajra, Nachni & Corn kadak bhakri varieties.", "/static/images/products/kadak-bhakri.jpg", 8),
                ("Jaggery Puran Poli", "Puran Poli", "Golden festive Gulachi Puran Poli served with pure ghee.", "/static/images/products/jaggery-puran-poli.jpg", 9),
                ("Sugar Puran Poli", "Puran Poli", "Soft sweet Sakhar Puran Poli filled with fragrant chana dal.", "/static/images/products/sugar-puran-poli.jpg", 10),
                ("Steamed Ukdiche Modak", "Modak", "Hand-pleated rice-flour modaks on a fresh banana leaf.", "/static/images/products/ready-modak.jpg", 11),
                ("Frozen Ukdiche Modak Pack", "Modak", "Cleanly tray-packed ready-to-steam modaks for festive convenience.", "/static/images/products/frozen-modak.jpg", 12),
                ("Aloo, Paneer & Custom Parathas", "Chapatis", "Flaky whole-wheat parathas prepared fresh to retail and bulk demand.", "/static/images/products/parathas.jpg", 13),
                ("Hygienic Food Preparation", "Preparation", "Disciplined, spotless stainless-steel Indian flatbread preparation.", "/static/images/services/kitchen-prep.jpg", 14),
                ("Food-Grade Packaging", "Packaging", "Clean, heat-safe kraft and food-grade packs for fresh delivery.", "/static/images/services/packaging.jpg", 15),
                ("Bulk & Catering Batches", "Bulk Orders", "Large neatly stacked batches ready for hotels, caterers, and events.", "/static/images/services/bulk-orders.jpg", 16),
            ]
            for title, cat, caption, img, order in gallery_seed:
                conn.execute(
                    """
                    INSERT INTO gallery_items (title, category, caption, image_url, display_order, is_active, created_at)
                    VALUES (?, ?, ?, ?, ?, 1, ?)
                    """,
                    (title, cat, caption, img, order, now),
                )

        # Seed / update CMS Site Settings
        settings_seed = [
            ("business_name", "Sadguru Chapati Center", "Business Name", "brand"),
            ("tagline", "Purity of Tradition, Grandeur of Freshness", "Brand Tagline", "brand"),
            ("whatsapp_number", "917020494844", "WhatsApp Number (digits with country code)", "contact"),
            ("phone_display", "+91 70204 94844", "Display Phone Number", "contact"),
            ("email", "", "Business Email (optional)", "contact"),
            ("address_line", "Katraj, Pune, Maharashtra, India", "Business Address", "contact"),
            ("hours", "FREE Home Delivery on All Orders • Advance Bulk Bookings Welcome", "Delivery & Booking Note", "contact"),
            ("customer_types", "Homes, Hotels, Restaurants, Catering, Events and Bulk Orders", "Customer Types Served", "contact"),
            ("maps_embed_url", "https://maps.google.com/maps?q=Katraj,%20Pune,%20Maharashtra,%20India&t=&z=14&ie=UTF8&iwloc=&output=embed", "Google Maps Embed URL", "contact"),
            ("maps_link_url", "https://maps.google.com/?q=Katraj,+Pune,+Maharashtra,+India", "Google Maps Direct Link", "contact"),
            ("google_reviews_url", "https://share.google/s9zNKkwDyV5wynQsT", "Google Reviews Link", "contact"),
            ("hero_eyebrow", "KATRAJ, PUNE  •  FREE HOME DELIVERY ON ALL ORDERS", "Hero Eyebrow Text", "homepage"),
            ("hero_headline", "Freshness You Can Taste, Tradition You Can Trust.", "Hero Headline", "homepage"),
            ("hero_subheadline", "Freshly prepared chapatis, regular & kadak bhakris, festive puran poli, ukdiche modaks, and parathas — crafted hygienically every day with transparent retail & wholesale rates and FREE home delivery across Pune.", "Hero Description", "homepage"),
            ("hero_image", "/static/images/hero/hero-chapati.jpg", "Hero Banner Image URL", "homepage"),
            ("home_about_title", "Traditional Craftsmanship, Modern Kitchen Hygiene", "Home About Title", "homepage"),
            ("home_about_body", "Based in Katraj, Pune, Sadguru Chapati Center serves homes, hotels, restaurants, catering teams, events, and bulk buyers with honest whole-grain freshness. Enjoy transparent retail & wholesale pricing (per piece) and FREE home delivery on every order.", "Home About Description", "homepage"),
            ("home_bulk_title", "Wholesale Rates for Hotels, Caterers & Bulk Events", "Bulk Order CTA Title", "homepage"),
            ("home_bulk_body", "Unlock automatic wholesale pricing at 100+ pieces per product (50+ pieces for Puran Poli). Retail minimum is just 10 pieces per product — with zero delivery charges anywhere on all orders.", "Bulk Order CTA Description", "homepage"),
            ("home_cta_title", "Ready to Order Fresh Flatbreads Today?", "Bottom WhatsApp CTA Title", "homepage"),
            ("home_cta_body", "Select your quantities in the cart to automatically apply retail or wholesale pricing, then confirm directly on WhatsApp — FREE home delivery on all orders.", "Bottom WhatsApp CTA Description", "homepage"),
            ("about_story", "Sadguru Chapati Center was founded in Katraj, Pune with a straightforward belief: everyday Indian staples deserve the same respect, purity, and consistency as festive delicacies. Today, our dedicated kitchen serves homes, hotels, restaurants, caterers, events, and bulk buyers across Pune.", "Our Story", "about"),
            ("about_mission", "To prepare fresh, hygienic, and authentic Indian flatbreads and traditional specialties every day — offered at honest retail and wholesale prices with free home delivery.", "Our Mission", "about"),
            ("about_vision", "To stand as Pune's most trusted Indian food manufacturing brand, admired for uncompromising hygiene, traditional Maharashtrian craft, punctual supply, and enduring customer relationships.", "Our Vision", "about"),
            ("about_quality", "Every batch begins with inspected whole grains, clean flour handling, filtered water, and balanced roasting. All prices are transparently listed per piece in Indian Rupees (₹).", "Commitment to Quality", "about"),
            ("about_hygiene", "Clean preparation surfaces, disciplined staff hygiene, temperature-conscious cooling, and food-grade packaging form the backbone of our kitchen in Katraj — from first knead to final free doorstep delivery.", "Hygiene & Freshness", "about"),
            ("about_tradition", "Whether it is the delicate fold of a Ghadi Chapati, soft or crisp Bhakri, rich Jaggery Puran Poli, hand-pleated Ukdiche Modaks, or Aloo & Paneer Parathas, our methods honour authentic regional traditions.", "Traditional Preparation", "about"),
            ("about_image", "/static/images/services/kitchen-prep.png", "About Page Feature Image URL", "about"),
            ("footer_note", "Authentic Indian flatbread manufacturing with FREE home delivery across Katraj, Pune, Maharashtra. Serving homes, hotels, restaurants, catering & events.", "Footer Description", "brand"),
            ("policy_delivery", "FREE for all orders", "Delivery Policy", "policies"),
            ("policy_retail_moq", "Minimum 10 pieces per product", "Retail Minimum Order Policy", "policies"),
            ("policy_wholesale_moq", "100 pieces per product (50 pieces for Puran Poli)", "Wholesale Minimum Order Policy", "policies"),
            ("policy_note", "Wholesale rates apply only after reaching the minimum quantity per individual product. Different products cannot be combined to meet wholesale minimums. Orders below wholesale minimum are charged at retail rates.", "Wholesale & Retail Terms Summary", "policies"),
        ]
        # Ensure about_image uses .jpg
        settings_seed = [
            (k, v.replace(".png", ".jpg") if k == "about_image" else v, lbl, grp)
            for (k, v, lbl, grp) in settings_seed
        ]

        # Insert new keys; update delivery/policy hero copy if it still holds old placeholder copy
        for key, value, label, group_name in settings_seed:
            conn.execute(
                """
                INSERT OR IGNORE INTO site_settings (key, value, label, group_name, updated_at)
                VALUES (?, ?, ?, ?, ?)
                """,
                (key, value, label, group_name, now),
            )
            if key in (
                "hero_eyebrow",
                "hero_subheadline",
                "home_about_body",
                "home_bulk_title",
                "home_bulk_body",
                "home_cta_body",
                "hours",
                "footer_note",
                "about_image",
            ):
                conn.execute(
                    "UPDATE site_settings SET value = ?, updated_at = ? WHERE key = ?",
                    (value, now, key),
                )

        # Seed verified customer testimonials (provided by owner) only when table is empty
        if conn.execute("SELECT COUNT(*) FROM testimonials").fetchone()[0] == 0:
            real_testimonials = [
                ("Yogita Ghorpade", "Verified Customer • 4 months ago", "Very good chapatis, timely delivery and very humble people. I ordered chapatis for one week as I couldn't cook because of medical reasons and it was great experience. Their chapatis remain soft for too many hours. It was like ghar jaisa khana. Thank you Sadguru Chapati Centre.", 5, 1),
                ("Priyanka Deshmukh", "Verified Customer • 5 months ago", "The chapatis were excellent! Even though they were made in the morning, they remained soft and fresh until the evening. The quality was good. I'm very happy with my order and will definitely order again. Highly recommended!", 5, 2),
                ("Akash Badave", "Local Guide • 3 weeks ago", "Good quality chapati. I ordered 50 chapati for my family train journey. Chapatis were soft and fresh.", 5, 3),
                ("Sachin Salunke", "Verified Customer • 2 months ago", "We ordered 200 bhakari and 70 chapatis from Sadguru chapati centre today for our society's program, quality of the bhakari and chapati is very good and size also big. We got door delivery service. Thanks to Team Sadguru.", 5, 4),
                ("Pratiksha Pawar", "Verified Customer • 11 months ago", "Eekdam gharchya chapati sarkhi tumchi Chapati ahe next time pn nakic order karu & we prefer to all of you tumhala aai chya hatchi chapati khaychi asel tr sadguru chapati centre la naki visit kara. Thank you.", 5, 5),
                ("Shyam Khandalkar", "Local Guide • 8 months ago", "The quality of your polyas is very good. It is surprising that Pune gets such good polyas. Now I want to eat your Puran polyas once.", 5, 6),
                ("Rajashree Mehta", "Verified Customer • 7 months ago", "Very soft & fresh chapaties like home made also they delivered us at home thank you so much.", 5, 7),
                ("Hitesh Saraf", "Verified Customer • 7 months ago", "Home made Chapatis were of Good quality, soft, fresh and warm. Delivery was on time. Highly recommend.", 5, 8),
                ("Deepti Shelar", "Local Guide • 2 years ago", "Recently ordered chapatis in bulk. They served us on short notice. The chapatis were very soft and fresh. Homely taste and feel. The size was also good. Happy with the service. Highly recommend.", 5, 9),
                ("Ajit Supekar", "Local Guide • a year ago", "Quality superb. Delivery 10/10 stars. Service 10/10.", 5, 10),
            ]
            for name, role, quote, rating, order in real_testimonials:
                conn.execute(
                    """
                    INSERT INTO testimonials (customer_name, role_or_area, quote, rating, is_active, display_order, created_at)
                    VALUES (?, ?, ?, ?, 1, ?, ?)
                    """,
                    (name, role, quote, rating, order, now),
                )

        conn.commit()


def get_settings(conn: sqlite3.Connection) -> dict[str, str]:
    rows = conn.execute("SELECT key, value FROM site_settings").fetchall()
    return {r["key"]: r["value"] for r in rows}


def get_all_settings_grouped(conn: sqlite3.Connection) -> dict[str, list[dict[str, Any]]]:
    rows = conn.execute(
        "SELECT key, value, label, group_name, updated_at FROM site_settings ORDER BY group_name, rowid"
    ).fetchall()
    grouped: dict[str, list[dict[str, Any]]] = {}
    for row in rows:
        g = row["group_name"]
        grouped.setdefault(g, []).append(dict(row))
    return grouped


def generate_order_code(conn: sqlite3.Connection) -> str:
    year = datetime.now().year
    last = conn.execute(
        "SELECT order_code FROM orders WHERE order_code LIKE ? ORDER BY id DESC LIMIT 1",
        (f"SGW-{year}-%",),
    ).fetchone()
    next_num = 1
    if last:
        try:
            next_num = int(last["order_code"].split("-")[-1]) + 1
        except (ValueError, IndexError):
            next_num = conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0] + 1
    return f"SGW-{year}-{next_num:04d}"

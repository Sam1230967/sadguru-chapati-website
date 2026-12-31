"""
Sadguru Chapati Center — Standalone Premium Business Website
Completely separate Flask application, SQLite database, and Admin Panel.
Do not merge with the desktop/mobile operations app.
"""

from __future__ import annotations

import os
import re
import secrets
import urllib.parse
from datetime import datetime
from functools import wraps
from pathlib import Path
from typing import Any

from flask import (
    Flask,
    abort,
    flash,
    jsonify,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from werkzeug.security import check_password_hash, generate_password_hash
from werkzeug.utils import secure_filename

import db
import chatbot

BASE_DIR = Path(__file__).resolve().parent
UPLOAD_DIR = BASE_DIR / "static" / "uploads"
UPLOAD_DIR.mkdir(parents=True, exist_ok=True)

ALLOWED_EXTENSIONS = {"png", "jpg", "jpeg", "webp"}
ORDER_STATUSES = ["Pending", "Confirmed", "Preparing", "Delivered", "Cancelled"]
ENQUIRY_STATUSES = ["New", "Contacted", "Quoted", "Closed"]
GALLERY_CATEGORIES = [
    "Chapatis",
    "Bhakri",
    "Puran Poli",
    "Modak",
    "Preparation",
    "Packaging",
    "Bulk Orders",
]

app = Flask(__name__)
app.config["SECRET_KEY"] = os.environ.get(
    "SADGURU_WEB_SECRET_KEY",
    "sadguru-website-standalone-secret-change-in-production-2026",
)
app.config["SESSION_COOKIE_NAME"] = "sadguru_web_session"
app.config["SESSION_COOKIE_HTTPONLY"] = True
app.config["SESSION_COOKIE_SAMESITE"] = "Lax"
app.config["MAX_CONTENT_LENGTH"] = 8 * 1024 * 1024  # 8 MB upload limit
app.config["TEMPLATES_AUTO_RELOAD"] = True
app.config["SEND_FILE_MAX_AGE_DEFAULT"] = 0

db.init_db()


# ---------------------------------------------------------------------------
# Helpers
# ---------------------------------------------------------------------------

def allowed_file(filename: str) -> bool:
    return "." in filename and filename.rsplit(".", 1)[1].lower() in ALLOWED_EXTENSIONS


def save_uploaded_image(file_storage) -> str | None:
    """Validate and save an uploaded image into static/uploads, returning its public URL."""
    if not file_storage or not file_storage.filename:
        return None
    if not allowed_file(file_storage.filename):
        raise ValueError("Please upload a PNG, JPG, JPEG, or WebP image file.")
    ext = secure_filename(file_storage.filename).rsplit(".", 1)[1].lower()
    unique_name = f"sgw_{datetime.now().strftime('%Y%m%d_%H%M%S')}_{secrets.token_hex(4)}.{ext}"
    dest = UPLOAD_DIR / unique_name
    file_storage.save(str(dest))
    return f"/static/uploads/{unique_name}"


def slugify(text: str) -> str:
    slug = re.sub(r"[^a-z0-9]+", "-", text.lower()).strip("-")
    return slug or f"item-{secrets.token_hex(3)}"


def format_inr(amount: float | None) -> str:
    if amount is None:
        return "Price on Request"
    if float(amount).is_integer():
        return f"₹{int(amount)}"
    return f"₹{amount:.2f}"


def sanitize_whatsapp_number(raw: str) -> str:
    digits = re.sub(r"\D+", "", raw or "")
    return digits or "917020494844"


def build_whatsapp_url(number: str, message: str) -> str:
    digits = sanitize_whatsapp_number(number)
    return f"https://wa.me/{digits}?text={urllib.parse.quote(message)}"


def get_csrf_token() -> str:
    if "csrf_token" not in session:
        session["csrf_token"] = secrets.token_hex(24)
    return session["csrf_token"]


def verify_csrf() -> bool:
    submitted = request.form.get("csrf_token") or request.headers.get("X-CSRF-Token")
    expected = session.get("csrf_token")
    return bool(submitted and expected and secrets.compare_digest(submitted, expected))


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if not session.get("admin_id"):
            flash("Please sign in to access the Admin Panel.", "warning")
            return redirect(url_for("admin_login"))
        return view(*args, **kwargs)

    return wrapped


app.jinja_env.filters["inr"] = format_inr
app.jinja_env.globals["csrf_token"] = get_csrf_token
app.jinja_env.globals["ORDER_STATUSES"] = ORDER_STATUSES
app.jinja_env.globals["ENQUIRY_STATUSES"] = ENQUIRY_STATUSES
app.jinja_env.globals["GALLERY_CATEGORIES"] = GALLERY_CATEGORIES


@app.context_processor
def inject_site_globals() -> dict[str, Any]:
    with db.get_connection() as conn:
        settings = db.get_settings(conn)
        nav_categories = conn.execute(
            "SELECT id, slug, name FROM categories WHERE is_active = 1 ORDER BY display_order, id"
        ).fetchall()
        cb_rows = conn.execute("SELECT key, value FROM chatbot_settings").fetchall()
        cb_cfg = {r["key"]: r["value"] for r in cb_rows}
    wa_number = sanitize_whatsapp_number(settings.get("whatsapp_number", "917020494844"))
    default_wa_msg = (
        f"Hello {settings.get('business_name', 'Sadguru Chapati Center')}, "
        "I would like to enquire about fresh chapatis / bhakris / puran poli."
    )
    return {
        "site": settings,
        "nav_categories": [dict(c) for c in nav_categories],
        "wa_number": wa_number,
        "wa_quick_url": build_whatsapp_url(wa_number, default_wa_msg),
        "chatbot_enabled": cb_cfg.get("enabled", "1") == "1",
        "chatbot_name": cb_cfg.get("assistant_name", "Sadguru AI Assistant"),
        "current_year": datetime.now().year,
    }


@app.after_request
def apply_security_headers(response):
    response.headers.setdefault("X-Content-Type-Options", "nosniff")
    response.headers.setdefault("X-Frame-Options", "SAMEORIGIN")
    response.headers.setdefault("Referrer-Policy", "strict-origin-when-cross-origin")
    return response


# ---------------------------------------------------------------------------
# Public Website Routes
# ---------------------------------------------------------------------------

@app.route("/")
def home():
    with db.get_connection() as conn:
        popular_products = conn.execute(
            """
            SELECT p.*, c.slug AS category_slug, c.name AS category_name
            FROM products p
            JOIN categories c ON c.id = p.category_id
            WHERE p.is_active = 1 AND c.is_active = 1
            ORDER BY p.is_popular DESC, p.display_order ASC, p.id ASC
            LIMIT 8
            """
        ).fetchall()
        categories = conn.execute(
            "SELECT * FROM categories WHERE is_active = 1 ORDER BY display_order, id"
        ).fetchall()
        services = conn.execute(
            "SELECT * FROM services WHERE is_active = 1 ORDER BY display_order, id LIMIT 6"
        ).fetchall()
        gallery = conn.execute(
            "SELECT * FROM gallery_items WHERE is_active = 1 ORDER BY display_order, id LIMIT 6"
        ).fetchall()
        testimonials = conn.execute(
            "SELECT * FROM testimonials WHERE is_active = 1 ORDER BY display_order, id DESC LIMIT 12"
        ).fetchall()
    return render_template(
        "home.html",
        popular_products=popular_products,
        categories=categories,
        services=services,
        gallery=gallery,
        testimonials=testimonials,
    )


@app.route("/about")
def about():
    with db.get_connection() as conn:
        services = conn.execute(
            "SELECT * FROM services WHERE is_active = 1 ORDER BY display_order, id LIMIT 4"
        ).fetchall()
    return render_template("about.html", services=services)


@app.route("/products")
def products():
    selected_cat = request.args.get("category", "").strip().lower()
    search_q = request.args.get("q", "").strip()
    with db.get_connection() as conn:
        categories = conn.execute(
            "SELECT * FROM categories WHERE is_active = 1 ORDER BY display_order, id"
        ).fetchall()
        query = """
            SELECT p.*, c.slug AS category_slug, c.name AS category_name
            FROM products p
            JOIN categories c ON c.id = p.category_id
            WHERE p.is_active = 1 AND c.is_active = 1
        """
        params: list[Any] = []
        if selected_cat:
            query += " AND c.slug = ?"
            params.append(selected_cat)
        if search_q:
            query += " AND (p.name LIKE ? OR p.short_description LIKE ? OR p.description LIKE ?)"
            like = f"%{search_q}%"
            params.extend([like, like, like])
        query += " ORDER BY c.display_order ASC, p.display_order ASC, p.id ASC"
        product_rows = conn.execute(query, params).fetchall()

        grouped: dict[str, dict[str, Any]] = {}
        for row in product_rows:
            cs = row["category_slug"]
            if cs not in grouped:
                grouped[cs] = {"name": row["category_name"], "slug": cs, "items": []}
            grouped[cs]["items"].append(dict(row))

    return render_template(
        "products.html",
        categories=categories,
        products=product_rows,
        grouped_products=grouped,
        selected_cat=selected_cat,
        search_q=search_q,
    )


@app.route("/products/<category_slug>")
def category_detail(category_slug: str):
    if category_slug == "other":
        return redirect(url_for("products"))
    with db.get_connection() as conn:
        category = conn.execute(
            "SELECT * FROM categories WHERE slug = ? AND is_active = 1",
            (category_slug,),
        ).fetchone()
        if not category:
            abort(404)
        items = conn.execute(
            """
            SELECT p.*, c.slug AS category_slug, c.name AS category_name
            FROM products p
            JOIN categories c ON c.id = p.category_id
            WHERE p.category_id = ? AND p.is_active = 1
            ORDER BY p.display_order ASC, p.id ASC
            """,
            (category["id"],),
        ).fetchall()
        related = conn.execute(
            """
            SELECT p.*, c.slug AS category_slug, c.name AS category_name
            FROM products p
            JOIN categories c ON c.id = p.category_id
            WHERE p.category_id != ? AND p.is_active = 1 AND c.is_active = 1
            ORDER BY p.is_popular DESC, p.display_order ASC
            LIMIT 4
            """,
            (category["id"],),
        ).fetchall()
        all_categories = conn.execute(
            "SELECT * FROM categories WHERE is_active = 1 ORDER BY display_order, id"
        ).fetchall()
    return render_template(
        "category_detail.html",
        category=category,
        items=items,
        related=related,
        all_categories=all_categories,
    )


@app.route("/services")
def services():
    with db.get_connection() as conn:
        service_rows = conn.execute(
            "SELECT * FROM services WHERE is_active = 1 ORDER BY display_order, id"
        ).fetchall()
    return render_template("services.html", services=service_rows)


@app.route("/gallery")
def gallery():
    selected = request.args.get("category", "").strip()
    with db.get_connection() as conn:
        cats_rows = conn.execute(
            "SELECT DISTINCT category FROM gallery_items WHERE is_active = 1 ORDER BY category"
        ).fetchall()
        available_cats = [r["category"] for r in cats_rows]
        if selected:
            items = conn.execute(
                "SELECT * FROM gallery_items WHERE is_active = 1 AND category = ? ORDER BY display_order, id DESC",
                (selected,),
            ).fetchall()
        else:
            items = conn.execute(
                "SELECT * FROM gallery_items WHERE is_active = 1 ORDER BY display_order, id DESC"
            ).fetchall()
    return render_template(
        "gallery.html",
        items=items,
        available_cats=available_cats,
        selected_cat=selected,
    )


@app.route("/contact", methods=["GET", "POST"])
def contact():
    if request.method == "POST":
        if not verify_csrf():
            flash("Session expired. Please try submitting the form again.", "error")
            return redirect(url_for("contact"))
        name = request.form.get("name", "").strip()
        phone = request.form.get("phone", "").strip()
        email = request.form.get("email", "").strip()
        enquiry_type = request.form.get("enquiry_type", "General").strip()
        message = request.form.get("message", "").strip()

        if not name or not phone:
            flash("Please provide your name and mobile number.", "error")
            return redirect(url_for("contact"))

        now = datetime.now().isoformat(timespec="seconds")
        with db.get_connection() as conn:
            conn.execute(
                """
                INSERT INTO enquiries (name, phone, email, enquiry_type, message, status, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, 'New', ?, ?)
                """,
                (name, phone, email, enquiry_type, message, now, now),
            )
            conn.commit()
        flash("Thank you! Your enquiry has been received. Our team will reach out shortly.", "success")
        return redirect(url_for("contact"))

    preset_type = request.args.get("type", "General")
    return render_template("contact.html", preset_type=preset_type)


@app.route("/cart")
def cart():
    with db.get_connection() as conn:
        catalog = conn.execute(
            """
            SELECT p.id, p.name, p.slug, p.price, p.wholesale_price,
                   p.retail_min_qty, p.wholesale_min_qty, p.unit, p.image_url,
                   c.name AS category_name, c.slug AS category_slug
            FROM products p
            JOIN categories c ON c.id = p.category_id
            WHERE p.is_active = 1 AND c.is_active = 1
            ORDER BY p.display_order, p.id
            """
        ).fetchall()
    return render_template("cart.html", catalog=[dict(r) for r in catalog])


# ---------------------------------------------------------------------------
# Public JSON API (for dynamic cart price sync & WhatsApp order creation)
# ---------------------------------------------------------------------------

@app.route("/api/products")
def api_products():
    with db.get_connection() as conn:
        rows = conn.execute(
            """
            SELECT p.id, p.name, p.slug, p.price, p.wholesale_price,
                   p.retail_min_qty, p.wholesale_min_qty, p.unit, p.image_url,
                   c.name AS category_name, c.slug AS category_slug
            FROM products p
            JOIN categories c ON c.id = p.category_id
            WHERE p.is_active = 1 AND c.is_active = 1
            ORDER BY p.display_order, p.id
            """
        ).fetchall()
    return jsonify([dict(r) for r in rows])


def compute_line_pricing(product, qty: int) -> dict[str, Any]:
    """
    Apply Wholesale rate ONLY when this single product meets its own wholesale_min_qty.
    Different products are never combined to reach wholesale minimums.
    """
    rt_min = int(product["retail_min_qty"] or 10)
    ws_min = int(product["wholesale_min_qty"] or 100)
    rt_price = float(product["price"]) if product["price"] is not None else None
    ws_price = float(product["wholesale_price"]) if product["wholesale_price"] is not None else None

    is_wholesale = qty >= ws_min
    tier = "Wholesale" if is_wholesale else "Retail"
    unit_price = ws_price if (is_wholesale and ws_price is not None) else rt_price
    if is_wholesale and ws_price is None and rt_price is not None:
        unit_price = rt_price
        tier = "Retail"
    if rt_price is None and ws_price is None:
        tier = "On Request"

    line_total = round(unit_price * qty, 2) if unit_price is not None else None
    return {
        "tier": tier,
        "unit_price": unit_price,
        "line_total": line_total,
        "retail_min_qty": rt_min,
        "wholesale_min_qty": ws_min,
        "is_wholesale": is_wholesale,
    }


@app.route("/api/orders", methods=["POST"])
def api_create_order():
    data = request.get_json(silent=True) or {}
    customer_name = str(data.get("customer_name", "")).strip()
    customer_phone = str(data.get("customer_phone", "")).strip()
    delivery_address = str(data.get("delivery_address", "")).strip()
    instructions = str(data.get("instructions", "")).strip()
    items = data.get("items", [])

    if not customer_name or not customer_phone or not delivery_address:
        return jsonify({"error": "Please enter your name, mobile number, and delivery address."}), 400
    if not isinstance(items, list) or len(items) == 0:
        return jsonify({"error": "Your shopping cart is empty."}), 400

    with db.get_connection() as conn:
        settings = db.get_settings(conn)
        wa_number = sanitize_whatsapp_number(settings.get("whatsapp_number", "917020494844"))
        business_name = settings.get("business_name", "Sadguru Chapati Center")

        validated_items = []
        total_amount = 0.0
        has_unpriced = False

        for raw in items:
            try:
                pid = int(raw.get("product_id"))
                qty = int(raw.get("quantity", 1))
            except (TypeError, ValueError):
                continue
            if qty <= 0 or qty > 50000:
                continue
            product = conn.execute(
                """
                SELECT id, name, price, wholesale_price, retail_min_qty, wholesale_min_qty, unit
                FROM products WHERE id = ? AND is_active = 1
                """,
                (pid,),
            ).fetchone()
            if not product:
                continue

            rt_min = int(product["retail_min_qty"] or 10)
            if qty < rt_min:
                return jsonify({
                    "error": f'Minimum order quantity for "{product["name"]}" is {rt_min} pieces per product.'
                }), 400

            pricing = compute_line_pricing(product, qty)
            if pricing["unit_price"] is None:
                has_unpriced = True
            else:
                total_amount += pricing["line_total"]

            validated_items.append(
                {
                    "product_id": product["id"],
                    "product_name": product["name"],
                    "unit": product["unit"],
                    "quantity": qty,
                    "unit_price": pricing["unit_price"],
                    "price_tier": pricing["tier"],
                    "line_total": pricing["line_total"],
                }
            )

        if not validated_items:
            return jsonify({"error": "None of the selected products are currently available."}), 400

        order_code = db.generate_order_code(conn)
        now = datetime.now().isoformat(timespec="seconds")

        # Format clean WhatsApp order message
        lines = [
            f"*{business_name} — New Order*",
            f"Order Ref: *{order_code}*",
            "",
            "*Customer Details*",
            f"Name: {customer_name}",
            f"Mobile: {customer_phone}",
            f"Delivery Address: {delivery_address}",
            "",
            "*Order Items*",
        ]
        for idx, it in enumerate(validated_items, start=1):
            if it["unit_price"] is not None:
                lines.append(
                    f"{idx}. {it['product_name']} × {it['quantity']} pcs [{it['price_tier']}: {format_inr(it['unit_price'])}/pc] = {format_inr(it['line_total'])}"
                )
            else:
                lines.append(
                    f"{idx}. {it['product_name']} × {it['quantity']} pcs (Price on Request — quote needed)"
                )
        lines.append("")
        lines.append("*Home Delivery:* FREE (₹0)")
        if has_unpriced and total_amount > 0:
            lines.append(f"*Known Items Total:* {format_inr(total_amount)} + quote for On Request items")
        elif has_unpriced:
            lines.append("*Total Amount:* Please confirm total price on WhatsApp")
        else:
            lines.append(f"*Total Amount:* {format_inr(total_amount)}")

        if instructions:
            lines.append("")
            lines.append(f"*Special Instructions:* {instructions}")

        lines.append("")
        lines.append("Note: Wholesale rates apply per individual product minimum (100 pcs; 50 pcs for Puran Poli).")
        lines.append("Please confirm availability and delivery time. Thank you!")
        whatsapp_message = "\n".join(lines)
        whatsapp_url = build_whatsapp_url(wa_number, whatsapp_message)

        stored_total = None if (has_unpriced and total_amount == 0) else round(total_amount, 2)

        cur = conn.execute(
            """
            INSERT INTO orders
            (order_code, customer_name, customer_phone, delivery_address, instructions, total_amount, has_unpriced_items, status, whatsapp_message, created_at, updated_at)
            VALUES (?, ?, ?, ?, ?, ?, ?, 'Pending', ?, ?, ?)
            """,
            (
                order_code,
                customer_name,
                customer_phone,
                delivery_address,
                instructions,
                stored_total,
                1 if has_unpriced else 0,
                whatsapp_message,
                now,
                now,
            ),
        )
        order_id = cur.lastrowid
        for it in validated_items:
            conn.execute(
                """
                INSERT INTO order_items (order_id, product_id, product_name, quantity, unit_price, price_tier, line_total)
                VALUES (?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    order_id,
                    it["product_id"],
                    it["product_name"],
                    it["quantity"],
                    it["unit_price"],
                    it["price_tier"],
                    it["line_total"],
                ),
            )
        conn.commit()

    return jsonify(
        {
            "order_code": order_code,
            "total_amount": stored_total,
            "has_unpriced_items": has_unpriced,
            "whatsapp_message": whatsapp_message,
            "whatsapp_url": whatsapp_url,
        }
    )


# ---------------------------------------------------------------------------
# Admin Authentication Routes
# ---------------------------------------------------------------------------

@app.route("/admin")
def admin_root():
    if session.get("admin_id"):
        return redirect(url_for("admin_dashboard"))
    return redirect(url_for("admin_login"))


@app.route("/admin/login", methods=["GET", "POST"])
def admin_login():
    if session.get("admin_id"):
        return redirect(url_for("admin_dashboard"))

    if request.method == "POST":
        if not verify_csrf():
            flash("Invalid security token. Please try again.", "error")
            return redirect(url_for("admin_login"))
        username = request.form.get("username", "").strip()
        password = request.form.get("password", "")
        with db.get_connection() as conn:
            admin = conn.execute(
                "SELECT * FROM admins WHERE username = ?", (username,)
            ).fetchone()
        if admin and check_password_hash(admin["password_hash"], password):
            session.clear()
            session["admin_id"] = admin["id"]
            session["admin_username"] = admin["username"]
            session["admin_name"] = admin["full_name"]
            get_csrf_token()
            flash("Welcome back to Sadguru Website Admin.", "success")
            return redirect(url_for("admin_dashboard"))
        flash("Invalid username or password.", "error")

    return render_template("admin/login.html")


@app.route("/admin/logout", methods=["POST"])
@admin_required
def admin_logout():
    if not verify_csrf():
        abort(400)
    session.clear()
    flash("You have been logged out securely.", "success")
    return redirect(url_for("admin_login"))


# ---------------------------------------------------------------------------
# Admin Dashboard & Analytics
# ---------------------------------------------------------------------------

@app.route("/admin/dashboard")
@admin_required
def admin_dashboard():
    with db.get_connection() as conn:
        total_orders = conn.execute("SELECT COUNT(*) FROM orders").fetchone()[0]
        pending_orders = conn.execute(
            "SELECT COUNT(*) FROM orders WHERE status = 'Pending'"
        ).fetchone()[0]
        completed_orders = conn.execute(
            "SELECT COUNT(*) FROM orders WHERE status = 'Delivered'"
        ).fetchone()[0]
        total_sales_row = conn.execute(
            "SELECT COALESCE(SUM(total_amount), 0) FROM orders WHERE status != 'Cancelled' AND total_amount IS NOT NULL"
        ).fetchone()
        total_sales = float(total_sales_row[0] or 0)
        new_enquiries = conn.execute(
            "SELECT COUNT(*) FROM enquiries WHERE status = 'New'"
        ).fetchone()[0]
        total_products = conn.execute("SELECT COUNT(*) FROM products").fetchone()[0]
        unpriced_products = conn.execute(
            "SELECT COUNT(*) FROM products WHERE price IS NULL AND is_active = 1"
        ).fetchone()[0]
        popular_items = conn.execute(
            """
            SELECT product_name, SUM(quantity) AS total_qty, COUNT(DISTINCT order_id) AS order_count
            FROM order_items oi
            JOIN orders o ON o.id = oi.order_id
            WHERE o.status != 'Cancelled'
            GROUP BY product_name
            ORDER BY total_qty DESC
            LIMIT 6
            """
        ).fetchall()
        recent_orders = conn.execute(
            "SELECT * FROM orders ORDER BY id DESC LIMIT 6"
        ).fetchall()
        recent_enquiries = conn.execute(
            "SELECT * FROM enquiries ORDER BY id DESC LIMIT 5"
        ).fetchall()

    return render_template(
        "admin/dashboard.html",
        stats={
            "total_orders": total_orders,
            "pending_orders": pending_orders,
            "completed_orders": completed_orders,
            "total_sales": total_sales,
            "new_enquiries": new_enquiries,
            "total_products": total_products,
            "unpriced_products": unpriced_products,
        },
        popular_items=popular_items,
        recent_orders=recent_orders,
        recent_enquiries=recent_enquiries,
    )


# ---------------------------------------------------------------------------
# Admin — Products & Categories
# ---------------------------------------------------------------------------

@app.route("/admin/products")
@admin_required
def admin_products():
    cat_filter = request.args.get("category", "").strip()
    with db.get_connection() as conn:
        categories = conn.execute(
            "SELECT * FROM categories ORDER BY display_order, id"
        ).fetchall()
        if cat_filter:
            products_list = conn.execute(
                """
                SELECT p.*, c.name AS category_name, c.slug AS category_slug
                FROM products p
                JOIN categories c ON c.id = p.category_id
                WHERE c.slug = ?
                ORDER BY p.display_order, p.id
                """,
                (cat_filter,),
            ).fetchall()
        else:
            products_list = conn.execute(
                """
                SELECT p.*, c.name AS category_name, c.slug AS category_slug
                FROM products p
                JOIN categories c ON c.id = p.category_id
                ORDER BY c.display_order, p.display_order, p.id
                """
            ).fetchall()
    return render_template(
        "admin/products.html",
        categories=categories,
        products=products_list,
        cat_filter=cat_filter,
    )


@app.route("/admin/products/save", methods=["POST"])
@admin_required
def admin_product_save():
    if not verify_csrf():
        abort(400)
    product_id = request.form.get("product_id", "").strip()
    name = request.form.get("name", "").strip()
    category_id = request.form.get("category_id", "").strip()
    short_description = request.form.get("short_description", "").strip()
    description = request.form.get("description", "").strip()
    price_raw = request.form.get("price", "").strip()
    ws_price_raw = request.form.get("wholesale_price", "").strip()
    retail_min_qty = max(1, int(request.form.get("retail_min_qty") or 10))
    wholesale_min_qty = max(retail_min_qty, int(request.form.get("wholesale_min_qty") or 100))
    unit = request.form.get("unit", "per piece").strip() or "per piece"
    is_popular = 1 if request.form.get("is_popular") == "on" else 0
    is_active = 1 if request.form.get("is_active") == "on" else 0
    display_order = int(request.form.get("display_order") or 0)
    image_url_input = request.form.get("image_url", "").strip()

    if not name or not category_id:
        flash("Product name and category are required.", "error")
        return redirect(url_for("admin_products"))

    def parse_opt_price(raw: str, label: str) -> float | None:
        if raw == "":
            return None
        val = round(float(raw), 2)
        if val < 0:
            raise ValueError(f"{label} must be positive.")
        return val

    try:
        price = parse_opt_price(price_raw, "Retail price")
        wholesale_price = parse_opt_price(ws_price_raw, "Wholesale price")
    except ValueError:
        flash("Please enter valid positive numbers for prices (or leave blank for On Request).", "error")
        return redirect(url_for("admin_products"))

    try:
        uploaded = save_uploaded_image(request.files.get("image_file"))
    except ValueError as exc:
        flash(str(exc), "error")
        return redirect(url_for("admin_products"))

    now = datetime.now().isoformat(timespec="seconds")
    with db.get_connection() as conn:
        if product_id:
            existing = conn.execute("SELECT * FROM products WHERE id = ?", (product_id,)).fetchone()
            if not existing:
                flash("Product not found.", "error")
                return redirect(url_for("admin_products"))
            final_image = uploaded or image_url_input or existing["image_url"]
            conn.execute(
                """
                UPDATE products
                SET category_id = ?, name = ?, short_description = ?, description = ?,
                    price = ?, wholesale_price = ?, retail_min_qty = ?, wholesale_min_qty = ?,
                    unit = ?, image_url = ?, is_popular = ?, is_active = ?,
                    display_order = ?, updated_at = ?
                WHERE id = ?
                """,
                (
                    int(category_id),
                    name,
                    short_description,
                    description,
                    price,
                    wholesale_price,
                    retail_min_qty,
                    wholesale_min_qty,
                    unit,
                    final_image,
                    is_popular,
                    is_active,
                    display_order,
                    now,
                    int(product_id),
                ),
            )
            flash(f'Updated "{name}". Retail & wholesale rates are live on the website.', "success")
        else:
            slug = slugify(name)
            base_slug = slug
            counter = 1
            while conn.execute("SELECT 1 FROM products WHERE slug = ?", (slug,)).fetchone():
                counter += 1
                slug = f"{base_slug}-{counter}"
            final_image = uploaded or image_url_input or "/static/images/products/plain-chapati.jpg"
            conn.execute(
                """
                INSERT INTO products
                (category_id, slug, name, short_description, description, price, wholesale_price, retail_min_qty, wholesale_min_qty, unit, image_url, is_popular, is_active, display_order, created_at, updated_at)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (
                    int(category_id),
                    slug,
                    name,
                    short_description,
                    description,
                    price,
                    wholesale_price,
                    retail_min_qty,
                    wholesale_min_qty,
                    unit,
                    final_image,
                    is_popular,
                    is_active,
                    display_order,
                    now,
                    now,
                ),
            )
            flash(f'Added "{name}" to your website catalogue.', "success")
        conn.commit()
    return redirect(url_for("admin_products"))


@app.route("/admin/products/<int:product_id>/quick-price", methods=["POST"])
@admin_required
def admin_product_quick_price(product_id: int):
    if not verify_csrf():
        abort(400)
    price_raw = request.form.get("price", "").strip()
    ws_raw = request.form.get("wholesale_price", "").strip()
    try:
        price = round(float(price_raw), 2) if price_raw != "" else None
        ws_price = round(float(ws_raw), 2) if ws_raw != "" else None
        if (price is not None and price < 0) or (ws_price is not None and ws_price < 0):
            raise ValueError()
    except ValueError:
        flash("Invalid price value.", "error")
        return redirect(url_for("admin_products"))
    now = datetime.now().isoformat(timespec="seconds")
    with db.get_connection() as conn:
        conn.execute(
            "UPDATE products SET price = ?, wholesale_price = ?, updated_at = ? WHERE id = ?",
            (price, ws_price, now, product_id),
        )
        conn.commit()
    flash("Retail & wholesale prices updated immediately.", "success")
    return redirect(url_for("admin_products"))


@app.route("/admin/products/<int:product_id>/toggle", methods=["POST"])
@admin_required
def admin_product_toggle(product_id: int):
    if not verify_csrf():
        abort(400)
    now = datetime.now().isoformat(timespec="seconds")
    with db.get_connection() as conn:
        conn.execute(
            "UPDATE products SET is_active = CASE WHEN is_active = 1 THEN 0 ELSE 1 END, updated_at = ? WHERE id = ?",
            (now, product_id),
        )
        conn.commit()
    flash("Product visibility updated.", "success")
    return redirect(url_for("admin_products"))


@app.route("/admin/products/<int:product_id>/delete", methods=["POST"])
@admin_required
def admin_product_delete(product_id: int):
    if not verify_csrf():
        abort(400)
    with db.get_connection() as conn:
        conn.execute("DELETE FROM products WHERE id = ?", (product_id,))
        conn.commit()
    flash("Product removed from website.", "success")
    return redirect(url_for("admin_products"))


@app.route("/admin/categories/save", methods=["POST"])
@admin_required
def admin_category_save():
    if not verify_csrf():
        abort(400)
    cat_id = request.form.get("category_id", "").strip()
    name = request.form.get("name", "").strip()
    tagline = request.form.get("tagline", "").strip()
    description = request.form.get("description", "").strip()
    display_order = int(request.form.get("display_order") or 0)
    if not name:
        flash("Category name is required.", "error")
        return redirect(url_for("admin_products"))
    try:
        uploaded = save_uploaded_image(request.files.get("hero_image_file"))
    except ValueError as exc:
        flash(str(exc), "error")
        return redirect(url_for("admin_products"))
    with db.get_connection() as conn:
        if cat_id:
            existing = conn.execute("SELECT * FROM categories WHERE id = ?", (cat_id,)).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE categories SET name = ?, tagline = ?, description = ?, hero_image = ?, display_order = ?
                    WHERE id = ?
                    """,
                    (name, tagline, description, uploaded or existing["hero_image"], display_order, int(cat_id)),
                )
                flash(f'Category "{name}" updated.', "success")
        else:
            slug = slugify(name)
            conn.execute(
                """
                INSERT OR IGNORE INTO categories (slug, name, tagline, description, hero_image, display_order, is_active)
                VALUES (?, ?, ?, ?, ?, ?, 1)
                """,
                (slug, name, tagline, description, uploaded or "/static/images/products/plain-chapati.jpg", display_order),
            )
            flash(f'Category "{name}" added.', "success")
        conn.commit()
    return redirect(url_for("admin_products"))


# ---------------------------------------------------------------------------
# Admin — Orders
# ---------------------------------------------------------------------------

@app.route("/admin/orders")
@admin_required
def admin_orders():
    status_filter = request.args.get("status", "").strip()
    with db.get_connection() as conn:
        if status_filter in ORDER_STATUSES:
            orders_list = conn.execute(
                "SELECT * FROM orders WHERE status = ? ORDER BY id DESC",
                (status_filter,),
            ).fetchall()
        else:
            orders_list = conn.execute("SELECT * FROM orders ORDER BY id DESC").fetchall()

        enriched = []
        for ord_row in orders_list:
            items = conn.execute(
                "SELECT * FROM order_items WHERE order_id = ?", (ord_row["id"],)
            ).fetchall()
            d = dict(ord_row)
            d["items"] = [dict(i) for i in items]
            phone_digits = sanitize_whatsapp_number(ord_row["customer_phone"])
            if len(phone_digits) == 10:
                phone_digits = "91" + phone_digits
            d["customer_wa_url"] = build_whatsapp_url(
                phone_digits,
                f"Hello {ord_row['customer_name']}, regarding your Sadguru Chapati Center order {ord_row['order_code']} — status: {ord_row['status']}.",
            )
            enriched.append(d)

    return render_template(
        "admin/orders.html",
        orders=enriched,
        status_filter=status_filter,
    )


@app.route("/admin/orders/<int:order_id>/status", methods=["POST"])
@admin_required
def admin_order_status(order_id: int):
    if not verify_csrf():
        abort(400)
    new_status = request.form.get("status", "").strip()
    if new_status not in ORDER_STATUSES:
        flash("Invalid order status.", "error")
        return redirect(url_for("admin_orders"))
    now = datetime.now().isoformat(timespec="seconds")
    with db.get_connection() as conn:
        conn.execute(
            "UPDATE orders SET status = ?, updated_at = ? WHERE id = ?",
            (new_status, now, order_id),
        )
        conn.commit()
    flash(f"Order status updated to {new_status}.", "success")
    return redirect(url_for("admin_orders"))


# ---------------------------------------------------------------------------
# Admin — Customer Enquiries
# ---------------------------------------------------------------------------

@app.route("/admin/enquiries")
@admin_required
def admin_enquiries():
    status_filter = request.args.get("status", "").strip()
    with db.get_connection() as conn:
        if status_filter in ENQUIRY_STATUSES:
            rows = conn.execute(
                "SELECT * FROM enquiries WHERE status = ? ORDER BY id DESC", (status_filter,)
            ).fetchall()
        else:
            rows = conn.execute("SELECT * FROM enquiries ORDER BY id DESC").fetchall()
    return render_template("admin/enquiries.html", enquiries=rows, status_filter=status_filter)


@app.route("/admin/enquiries/<int:enquiry_id>/status", methods=["POST"])
@admin_required
def admin_enquiry_status(enquiry_id: int):
    if not verify_csrf():
        abort(400)
    new_status = request.form.get("status", "").strip()
    if new_status not in ENQUIRY_STATUSES:
        flash("Invalid status.", "error")
        return redirect(url_for("admin_enquiries"))
    now = datetime.now().isoformat(timespec="seconds")
    with db.get_connection() as conn:
        conn.execute(
            "UPDATE enquiries SET status = ?, updated_at = ? WHERE id = ?",
            (new_status, now, enquiry_id),
        )
        conn.commit()
    flash("Enquiry status updated.", "success")
    return redirect(url_for("admin_enquiries"))


@app.route("/admin/enquiries/<int:enquiry_id>/delete", methods=["POST"])
@admin_required
def admin_enquiry_delete(enquiry_id: int):
    if not verify_csrf():
        abort(400)
    with db.get_connection() as conn:
        conn.execute("DELETE FROM enquiries WHERE id = ?", (enquiry_id,))
        conn.commit()
    flash("Enquiry deleted.", "success")
    return redirect(url_for("admin_enquiries"))


# ---------------------------------------------------------------------------
# Admin — Website Content Management (CMS)
# ---------------------------------------------------------------------------

@app.route("/admin/content")
@admin_required
def admin_content():
    with db.get_connection() as conn:
        grouped_settings = db.get_all_settings_grouped(conn)
        services_list = conn.execute("SELECT * FROM services ORDER BY display_order, id").fetchall()
        gallery_list = conn.execute("SELECT * FROM gallery_items ORDER BY display_order, id DESC").fetchall()
        testimonials_list = conn.execute("SELECT * FROM testimonials ORDER BY display_order, id DESC").fetchall()
    return render_template(
        "admin/content.html",
        grouped_settings=grouped_settings,
        services=services_list,
        gallery=gallery_list,
        testimonials=testimonials_list,
    )


@app.route("/admin/content/settings", methods=["POST"])
@admin_required
def admin_settings_save():
    if not verify_csrf():
        abort(400)
    now = datetime.now().isoformat(timespec="seconds")
    with db.get_connection() as conn:
        keys = [r["key"] for r in conn.execute("SELECT key FROM site_settings").fetchall()]
        for key in keys:
            form_key = f"setting_{key}"
            if form_key in request.form:
                conn.execute(
                    "UPDATE site_settings SET value = ?, updated_at = ? WHERE key = ?",
                    (request.form.get(form_key, "").strip(), now, key),
                )
        # Optional hero / about banner uploads
        for upload_field, setting_key in [
            ("hero_image_file", "hero_image"),
            ("about_image_file", "about_image"),
        ]:
            file_obj = request.files.get(upload_field)
            if file_obj and file_obj.filename:
                try:
                    saved = save_uploaded_image(file_obj)
                    if saved:
                        conn.execute(
                            "UPDATE site_settings SET value = ?, updated_at = ? WHERE key = ?",
                            (saved, now, setting_key),
                        )
                except ValueError as exc:
                    flash(str(exc), "error")
        conn.commit()
    flash("Website content updated and published live.", "success")
    return redirect(url_for("admin_content"))


@app.route("/admin/content/services/save", methods=["POST"])
@admin_required
def admin_service_save():
    if not verify_csrf():
        abort(400)
    svc_id = request.form.get("service_id", "").strip()
    title = request.form.get("title", "").strip()
    short_desc = request.form.get("short_description", "").strip()
    description = request.form.get("description", "").strip()
    icon_name = request.form.get("icon_name", "check").strip()
    display_order = int(request.form.get("display_order") or 0)
    is_active = 1 if request.form.get("is_active") == "on" else 0
    if not title:
        flash("Service title is required.", "error")
        return redirect(url_for("admin_content") + "#services")
    try:
        uploaded = save_uploaded_image(request.files.get("image_file"))
    except ValueError as exc:
        flash(str(exc), "error")
        return redirect(url_for("admin_content") + "#services")

    with db.get_connection() as conn:
        if svc_id:
            existing = conn.execute("SELECT * FROM services WHERE id = ?", (svc_id,)).fetchone()
            if existing:
                conn.execute(
                    """
                    UPDATE services SET title = ?, short_description = ?, description = ?, icon_name = ?,
                    image_url = ?, display_order = ?, is_active = ? WHERE id = ?
                    """,
                    (title, short_desc, description, icon_name, uploaded or existing["image_url"], display_order, is_active, int(svc_id)),
                )
        else:
            slug = slugify(title)
            conn.execute(
                """
                INSERT OR IGNORE INTO services (slug, title, short_description, description, icon_name, image_url, display_order, is_active)
                VALUES (?, ?, ?, ?, ?, ?, ?, ?)
                """,
                (slug, title, short_desc, description, icon_name, uploaded or "/static/images/services/kitchen-prep.jpg", display_order, is_active),
            )
        conn.commit()
    flash("Service saved.", "success")
    return redirect(url_for("admin_content") + "#services")


@app.route("/admin/content/services/<int:svc_id>/delete", methods=["POST"])
@admin_required
def admin_service_delete(svc_id: int):
    if not verify_csrf():
        abort(400)
    with db.get_connection() as conn:
        conn.execute("DELETE FROM services WHERE id = ?", (svc_id,))
        conn.commit()
    flash("Service deleted.", "success")
    return redirect(url_for("admin_content") + "#services")


@app.route("/admin/content/gallery/add", methods=["POST"])
@admin_required
def admin_gallery_add():
    if not verify_csrf():
        abort(400)
    title = request.form.get("title", "").strip()
    category = request.form.get("category", "Chapatis").strip()
    caption = request.form.get("caption", "").strip()
    image_url_input = request.form.get("image_url", "").strip()
    try:
        uploaded = save_uploaded_image(request.files.get("image_file"))
    except ValueError as exc:
        flash(str(exc), "error")
        return redirect(url_for("admin_content") + "#gallery")
    final_url = uploaded or image_url_input
    if not title or not final_url:
        flash("Please provide a title and upload a photograph.", "error")
        return redirect(url_for("admin_content") + "#gallery")
    now = datetime.now().isoformat(timespec="seconds")
    with db.get_connection() as conn:
        conn.execute(
            """
            INSERT INTO gallery_items (title, category, caption, image_url, display_order, is_active, created_at)
            VALUES (?, ?, ?, ?, 0, 1, ?)
            """,
            (title, category, caption, final_url, now),
        )
        conn.commit()
    flash("Photograph added to Gallery.", "success")
    return redirect(url_for("admin_content") + "#gallery")


@app.route("/admin/content/gallery/<int:item_id>/delete", methods=["POST"])
@admin_required
def admin_gallery_delete(item_id: int):
    if not verify_csrf():
        abort(400)
    with db.get_connection() as conn:
        conn.execute("DELETE FROM gallery_items WHERE id = ?", (item_id,))
        conn.commit()
    flash("Gallery photograph removed.", "success")
    return redirect(url_for("admin_content") + "#gallery")


@app.route("/admin/content/testimonials/add", methods=["POST"])
@admin_required
def admin_testimonial_add():
    if not verify_csrf():
        abort(400)
    customer_name = request.form.get("customer_name", "").strip()
    role_or_area = request.form.get("role_or_area", "").strip()
    quote = request.form.get("quote", "").strip()
    rating = min(5, max(1, int(request.form.get("rating") or 5)))
    if not customer_name or not quote:
        flash("Customer name and genuine review text are required.", "error")
        return redirect(url_for("admin_content") + "#testimonials")
    now = datetime.now().isoformat(timespec="seconds")
    with db.get_connection() as conn:
        conn.execute(
            """
            INSERT INTO testimonials (customer_name, role_or_area, quote, rating, is_active, display_order, created_at)
            VALUES (?, ?, ?, ?, 1, 0, ?)
            """,
            (customer_name, role_or_area, quote, rating, now),
        )
        conn.commit()
    flash("Customer testimonial published.", "success")
    return redirect(url_for("admin_content") + "#testimonials")


@app.route("/admin/content/testimonials/<int:item_id>/delete", methods=["POST"])
@admin_required
def admin_testimonial_delete(item_id: int):
    if not verify_csrf():
        abort(400)
    with db.get_connection() as conn:
        conn.execute("DELETE FROM testimonials WHERE id = ?", (item_id,))
        conn.commit()
    flash("Testimonial removed.", "success")
    return redirect(url_for("admin_content") + "#testimonials")


# ---------------------------------------------------------------------------
# Admin — Account Security / Password Change
# ---------------------------------------------------------------------------

@app.route("/admin/settings", methods=["GET", "POST"])
@admin_required
def admin_settings():
    if request.method == "POST":
        if not verify_csrf():
            abort(400)
        current_pw = request.form.get("current_password", "")
        new_user = request.form.get("new_username", "").strip()
        new_name = request.form.get("full_name", "").strip()
        new_pw = request.form.get("new_password", "")
        confirm_pw = request.form.get("confirm_password", "")

        with db.get_connection() as conn:
            admin = conn.execute(
                "SELECT * FROM admins WHERE id = ?", (session["admin_id"],)
            ).fetchone()
            if not admin or not check_password_hash(admin["password_hash"], current_pw):
                flash("Current password is incorrect.", "error")
                return redirect(url_for("admin_settings"))

            if new_pw:
                if len(new_pw) < 8:
                    flash("New password must be at least 8 characters long.", "error")
                    return redirect(url_for("admin_settings"))
                if new_pw != confirm_pw:
                    flash("New password and confirmation do not match.", "error")
                    return redirect(url_for("admin_settings"))
                pw_hash = generate_password_hash(new_pw)
            else:
                pw_hash = admin["password_hash"]

            final_user = new_user or admin["username"]
            final_name = new_name or admin["full_name"]
            conn.execute(
                "UPDATE admins SET username = ?, full_name = ?, password_hash = ? WHERE id = ?",
                (final_user, final_name, pw_hash, admin["id"]),
            )
            conn.commit()
            session["admin_username"] = final_user
            session["admin_name"] = final_name
        flash("Admin account credentials updated securely.", "success")
        return redirect(url_for("admin_settings"))

    with db.get_connection() as conn:
        admin = conn.execute(
            "SELECT id, username, full_name, created_at FROM admins WHERE id = ?",
            (session["admin_id"],),
        ).fetchone()
    return render_template("admin/settings.html", admin=admin)


# ---------------------------------------------------------------------------
# Sadguru AI Assistant — Public Chatbot API (isolated per visitor token)
# ---------------------------------------------------------------------------

def _get_or_create_chat_session(conn, token: str | None) -> dict[str, Any]:
    clean_token = re.sub(r"[^a-zA-Z0-9_-]", "", (token or "").strip())
    if len(clean_token) >= 16:
        row = conn.execute(
            "SELECT * FROM chatbot_sessions WHERE session_token = ?", (clean_token,)
        ).fetchone()
        if row:
            return dict(row)
    new_token = secrets.token_urlsafe(24)
    now = datetime.now().isoformat(timespec="seconds")
    ip_hash = chatbot.hash_ip(request.headers.get("X-Forwarded-For", request.remote_addr or ""))
    conn.execute(
        """
        INSERT INTO chatbot_sessions (session_token, customer_label, language, order_state_json, message_count, handoff_requested, handoff_status, ip_hash, created_at, updated_at)
        VALUES (?, 'Website Visitor', 'en', '{}', 0, 0, 'None', ?, ?, ?)
        """,
        (new_token, ip_hash, now, now),
    )
    conn.commit()
    return dict(
        conn.execute("SELECT * FROM chatbot_sessions WHERE session_token = ?", (new_token,)).fetchone()
    )


@app.route("/api/chatbot/config")
def api_chatbot_config():
    with db.get_connection() as conn:
        rows = conn.execute("SELECT key, value FROM chatbot_settings").fetchall()
        cb = {r["key"]: r["value"] for r in rows}
    return jsonify(
        {
            "enabled": cb.get("enabled", "1") == "1",
            "assistant_name": cb.get("assistant_name", "Sadguru AI Assistant"),
            "welcome_message": cb.get("welcome_message", ""),
            "human_support_enabled": cb.get("human_support_enabled", "1") == "1",
            "quick_buttons": [
                {"label": "View Product Prices", "action": "view_prices"},
                {"label": "Place an Order", "action": "start_order"},
                {"label": "Wholesale Enquiry", "action": "wholesale_enquiry"},
                {"label": "Retail Enquiry", "action": "retail_enquiry"},
                {"label": "Delivery Information", "action": "delivery_info"},
                {"label": "Contact Us", "action": "contact_us"},
                {"label": "Talk to Human Support", "action": "human_support"},
            ],
        }
    )


@app.route("/api/chatbot/history")
def api_chatbot_history():
    token = request.args.get("session_token", "").strip()
    if len(token) < 16:
        return jsonify({"messages": []})
    with db.get_connection() as conn:
        sess = conn.execute(
            "SELECT id, language, order_state_json FROM chatbot_sessions WHERE session_token = ?",
            (token,),
        ).fetchone()
        if not sess:
            return jsonify({"messages": []})
        msgs = conn.execute(
            "SELECT role, content, language, intent, created_at FROM chatbot_messages WHERE session_id = ? ORDER BY id ASC LIMIT 60",
            (sess["id"],),
        ).fetchall()
    return jsonify({"messages": [dict(m) for m in msgs], "language": sess["language"]})


@app.route("/api/chatbot/message", methods=["POST"])
def api_chatbot_message():
    data = request.get_json(silent=True) or {}
    user_message = str(data.get("message", "")).strip()
    action = str(data.get("action", "")).strip()
    token = str(data.get("session_token", "")).strip()

    if not user_message and not action:
        return jsonify({"error": "Please enter a message."}), 400
    if len(user_message) > 1000:
        return jsonify({"error": "Message is too long. Please keep it under 1000 characters."}), 400

    ip_key = chatbot.hash_ip(request.headers.get("X-Forwarded-For", request.remote_addr or ""))
    if not chatbot.check_rate_limit(f"ip:{ip_key}"):
        return jsonify({"error": "You are sending messages too quickly. Please wait a moment."}), 429

    with db.get_connection() as conn:
        enabled_row = conn.execute(
            "SELECT value FROM chatbot_settings WHERE key = 'enabled'"
        ).fetchone()
        if enabled_row and enabled_row["value"] != "1":
            return jsonify({"error": "Chatbot is currently disabled by the administrator."}), 503

        sess = _get_or_create_chat_session(conn, token)
        if not chatbot.check_rate_limit(f"sess:{sess['session_token']}"):
            return jsonify({"error": "Please slow down slightly before sending another message."}), 429

        result = chatbot.process_chat_message(conn, sess, user_message, action=action)
        result["session_token"] = sess["session_token"]
        return jsonify(result)


@app.route("/api/chatbot/reset", methods=["POST"])
def api_chatbot_reset():
    data = request.get_json(silent=True) or {}
    token = str(data.get("session_token", "")).strip()
    if len(token) >= 16:
        with db.get_connection() as conn:
            conn.execute(
                "UPDATE chatbot_sessions SET order_state_json = '{}' WHERE session_token = ?",
                (token,),
            )
            conn.commit()
    return jsonify({"ok": True})


# ---------------------------------------------------------------------------
# Admin — Chatbot Management
# ---------------------------------------------------------------------------

@app.route("/admin/chatbot")
@admin_required
def admin_chatbot():
    with db.get_connection() as conn:
        cb_rows = conn.execute(
            "SELECT key, value, label, updated_at FROM chatbot_settings ORDER BY rowid"
        ).fetchall()
        cb_map = {r["key"]: r["value"] for r in cb_rows}
        faqs = conn.execute(
            "SELECT * FROM chatbot_faqs ORDER BY display_order, id"
        ).fetchall()
        sessions_list = conn.execute(
            "SELECT * FROM chatbot_sessions ORDER BY updated_at DESC LIMIT 40"
        ).fetchall()
        total_sessions = conn.execute("SELECT COUNT(*) FROM chatbot_sessions").fetchone()[0]
        total_messages = conn.execute("SELECT COUNT(*) FROM chatbot_messages").fetchone()[0]
        open_handoffs = conn.execute(
            "SELECT COUNT(*) FROM chatbot_sessions WHERE handoff_requested = 1 AND handoff_status = 'Open'"
        ).fetchone()[0]
        ai_responses = conn.execute(
            "SELECT COUNT(*) FROM chatbot_messages WHERE role = 'assistant' AND used_ai = 1"
        ).fetchone()[0]
        enquiries_count = conn.execute("SELECT COUNT(*) FROM enquiries").fetchone()[0]

        view_sid = request.args.get("session_id", "").strip()
        active_session = None
        active_messages = []
        if view_sid.isdigit():
            active_session = conn.execute(
                "SELECT * FROM chatbot_sessions WHERE id = ?", (int(view_sid),)
            ).fetchone()
            if active_session:
                active_messages = conn.execute(
                    "SELECT * FROM chatbot_messages WHERE session_id = ? ORDER BY id ASC",
                    (active_session["id"],),
                ).fetchall()

    ai_status = "Configured" if (os.environ.get("GEMINI_API_KEY") or os.environ.get("OPENAI_API_KEY")) else "Fallback Engine Active (no API key env var set)"
    return render_template(
        "admin/chatbot.html",
        cb_rows=cb_rows,
        cb_map=cb_map,
        faqs=faqs,
        sessions=sessions_list,
        active_session=active_session,
        active_messages=active_messages,
        ai_status=ai_status,
        stats={
            "total_sessions": total_sessions,
            "total_messages": total_messages,
            "open_handoffs": open_handoffs,
            "ai_responses": ai_responses,
            "enquiries_count": enquiries_count,
        },
    )


@app.route("/admin/chatbot/settings", methods=["POST"])
@admin_required
def admin_chatbot_settings_save():
    if not verify_csrf():
        abort(400)
    now = datetime.now().isoformat(timespec="seconds")
    with db.get_connection() as conn:
        keys = [r["key"] for r in conn.execute("SELECT key FROM chatbot_settings").fetchall()]
        for key in keys:
            if key in ("enabled", "human_support_enabled"):
                val = "1" if request.form.get(f"cb_{key}") == "on" else "0"
            elif f"cb_{key}" in request.form:
                val = request.form.get(f"cb_{key}", "").strip()
            else:
                continue
            conn.execute(
                "UPDATE chatbot_settings SET value = ?, updated_at = ? WHERE key = ?",
                (val, now, key),
            )
        conn.commit()
    flash("Sadguru AI Assistant settings updated live.", "success")
    return redirect(url_for("admin_chatbot"))


@app.route("/admin/chatbot/faqs/save", methods=["POST"])
@admin_required
def admin_chatbot_faq_save():
    if not verify_csrf():
        abort(400)
    question = request.form.get("question", "").strip()
    answer = request.form.get("answer", "").strip()
    language = request.form.get("language", "en").strip()
    keywords = request.form.get("keywords", "").strip()
    if language not in ("en", "mr", "hi"):
        language = "en"
    if not question or not answer:
        flash("FAQ question and answer are required.", "error")
        return redirect(url_for("admin_chatbot") + "#faqs")
    now = datetime.now().isoformat(timespec="seconds")
    with db.get_connection() as conn:
        conn.execute(
            """
            INSERT INTO chatbot_faqs (question, answer, language, keywords, is_active, display_order, created_at)
            VALUES (?, ?, ?, ?, 1, 0, ?)
            """,
            (question, answer, language, keywords, now),
        )
        conn.commit()
    flash("FAQ added to Sadguru AI Assistant knowledge base.", "success")
    return redirect(url_for("admin_chatbot") + "#faqs")


@app.route("/admin/chatbot/faqs/<int:faq_id>/delete", methods=["POST"])
@admin_required
def admin_chatbot_faq_delete(faq_id: int):
    if not verify_csrf():
        abort(400)
    with db.get_connection() as conn:
        conn.execute("DELETE FROM chatbot_faqs WHERE id = ?", (faq_id,))
        conn.commit()
    flash("FAQ removed.", "success")
    return redirect(url_for("admin_chatbot") + "#faqs")


@app.route("/admin/chatbot/sessions/<int:session_id>/resolve", methods=["POST"])
@admin_required
def admin_chatbot_session_resolve(session_id: int):
    if not verify_csrf():
        abort(400)
    with db.get_connection() as conn:
        conn.execute(
            "UPDATE chatbot_sessions SET handoff_status = 'Resolved' WHERE id = ?",
            (session_id,),
        )
        conn.commit()
    flash("Human support handoff marked as Resolved.", "success")
    return redirect(url_for("admin_chatbot", session_id=session_id) + "#conversations")


# ---------------------------------------------------------------------------
# Error Handlers
# ---------------------------------------------------------------------------

@app.errorhandler(404)
def not_found(error):
    return render_template("404.html"), 404


if __name__ == "__main__":
    port = int(os.environ.get("PORT", 5050))
    debug = os.environ.get("FLASK_DEBUG", "0") == "1"
    app.run(host="127.0.0.1", port=port, debug=debug)

"""
app.py
------
Online Shopping Cart System built with Flask + Flask-SQLAlchemy + SQLite.

Run locally / on Replit:
    python app.py
or
    flask --app app run

Everything is backed by Python/Flask. No other backend is used.
"""

import os
import re
import tempfile
import uuid
from decimal import Decimal, InvalidOperation, ROUND_HALF_UP
from functools import wraps

from flask import (
    Flask,
    abort,
    flash,
    redirect,
    render_template,
    request,
    session,
    url_for,
)
from sqlalchemy import func, or_, select
from sqlalchemy.exc import SQLAlchemyError
from werkzeug.utils import secure_filename

from models import (
    ORDER_STATUSES,
    PAYMENT_METHOD,
    PLACEHOLDER_IMAGE,
    Admin,
    Customer,
    Order,
    OrderItem,
    Product,
    db,
)

# ---------------------------------------------------------------------------
# Constants & configuration
# ---------------------------------------------------------------------------
BASE_DIR = os.path.abspath(os.path.dirname(__file__))
INSTANCE_DIR = os.path.join(BASE_DIR, "instance")
UPLOAD_FOLDER = os.path.join(BASE_DIR, "static", "images", "uploads")


def _safe_makedirs(path):
    """Create a directory; never crash on read-only filesystems (e.g. Vercel)."""
    try:
        os.makedirs(path, exist_ok=True)
        return True
    except OSError:
        return False


def _dir_writable(path):
    """True if we can create a file inside `path`."""
    if not os.path.isdir(path):
        if not _safe_makedirs(path):
            return False
    probe = os.path.join(path, ".write-test-%d" % os.getpid())
    try:
        with open(probe, "w") as f:
            f.write("ok")
        os.remove(probe)
        return True
    except OSError:
        return False


def _resolve_db_uri(app):
    """Choose the SQLite database location.

    Priority:
      1. explicit DATABASE_URI / SQLALCHEMY_DATABASE_URI env var,
      2. instance/shopping_cart.db when the instance dir is writable,
      3. <tempdir>/shopping_cart.db on read-only filesystems (e.g. Vercel).
    Always SQLite + Flask-SQLAlchemy; no external database required.
    """
    explicit = os.environ.get("DATABASE_URI") or os.environ.get("SQLALCHEMY_DATABASE_URI")
    if explicit:
        return explicit

    instance_db = os.path.join(app.instance_path, "shopping_cart.db")
    if _dir_writable(app.instance_path):
        return "sqlite:///" + instance_db

    # Read-only project dir (serverless): use an ephemeral writable temp DB.
    tmp_db = os.path.join(tempfile.gettempdir(), "shopping_cart.db")
    return "sqlite:///" + tmp_db

SHOP_NAME = os.environ.get("SHOP_NAME", "ShopCart")

MAX_PRICE = Decimal("99999999.99")
MAX_STOCK = 1_000_000_000
CENT = Decimal("0.01")
ZERO = Decimal("0.00")

ALLOWED_IMAGE_EXTENSIONS = {".png", ".jpg", ".jpeg", ".gif", ".webp"}
MAX_UPLOAD_BYTES = 4 * 1024 * 1024  # 4 MB per image

EMAIL_RE = re.compile(r"^[^@\s]+@[^@\s]+\.[^@\s]+$")
PHONE_RE = re.compile(r"^[0-9+\-\s().]{7,25}$")
INT_RE = re.compile(r"^\d+$")

# Fields we pre-fill on the "find my order" form.
ORDER_NUMBER_RE = re.compile(r"^[A-Za-z0-9\-]{1,32}$")


class OrderError(Exception):
    """Raised when an order cannot be placed (e.g. stock changed)."""


class StockError(Exception):
    """Raised when there isn't enough stock for an action."""


# ---------------------------------------------------------------------------
# App factory
# ---------------------------------------------------------------------------
def create_app(test_config=None):
    app = Flask(__name__, instance_path=INSTANCE_DIR)

    _safe_makedirs(app.instance_path)

    # Uploads go under static/images/uploads when writable; otherwise fall back
    # to a temp dir (e.g. serverless read-only filesystems). Bundled product
    # images in static/ always remain available.
    global UPLOAD_FOLDER
    if not _dir_writable(UPLOAD_FOLDER):
        UPLOAD_FOLDER = os.path.join(tempfile.gettempdir(), "shopcart-uploads")
        _safe_makedirs(UPLOAD_FOLDER)
    app.config["UPLOAD_FOLDER"] = UPLOAD_FOLDER

    app.config.update(
        SECRET_KEY=os.environ.get("SECRET_KEY", "dev-secret-change-me-in-production"),
        SQLALCHEMY_DATABASE_URI=_resolve_db_uri(app),
        SQLALCHEMY_TRACK_MODIFICATIONS=False,
        SQLALCHEMY_ENGINE_OPTIONS={"pool_pre_ping": True},
        MAX_CONTENT_LENGTH=MAX_UPLOAD_BYTES,
        SESSION_COOKIE_HTTPONLY=True,
        SESSION_COOKIE_SAMESITE="Lax",
        SESSION_COOKIE_SECURE=os.environ.get("SESSION_COOKIE_SECURE", "0") == "1",
        SHOP_NAME=SHOP_NAME,
        ORDER_STATUSES=ORDER_STATUSES,
    )

    if test_config:
        app.config.update(test_config)

    db.init_app(app)

    # ------------------------------------------------------------------
    # Template helpers
    # ------------------------------------------------------------------
    @app.template_filter("money")
    def money_filter(value):
        """Format a numeric value as a 2-decimal currency string."""
        try:
            d = Decimal(str(value)).quantize(CENT, rounding=ROUND_HALF_UP)
        except (InvalidOperation, ValueError, TypeError):
            d = ZERO
        return f"{d:,.2f}"

    @app.context_processor
    def inject_globals():
        cart = session.get("cart", {})
        try:
            cart_count = sum(int(q) for q in cart.values() if int(q) > 0)
        except (ValueError, TypeError):
            cart_count = 0
        return {
            "shop_name": app.config["SHOP_NAME"],
            "cart_count": cart_count,
            "admin": get_current_admin(),
            "order_statuses": ORDER_STATUSES,
        }

    # ------------------------------------------------------------------
    # Schema + seed data
    # ------------------------------------------------------------------
    with app.app_context():
        try:
            db.create_all()
        except SQLAlchemyError:
            app.logger.exception("db.create_all() failed (database may be read-only)")
        seed_database(app)

    register_routes(app)
    register_cli(app)
    register_error_handlers(app)

    return app


# ---------------------------------------------------------------------------
# Seeding
# ---------------------------------------------------------------------------
def _product_image(slug):
    """Prefer a real downloaded photo; fall back to a generated SVG; else placeholder."""
    base = os.path.join(BASE_DIR, "static", "images", "products", slug)
    for ext in (".jpg", ".jpeg", ".png", ".webp"):
        if os.path.exists(base + ext):
            return f"products/{slug}{ext}"
    if os.path.exists(base + ".svg"):
        return f"products/{slug}.svg"
    return PLACEHOLDER_IMAGE


def seed_database(app):
    """Create a default admin + sample products on first run."""
    try:
        if db.session.query(Admin).count() == 0:
            admin = Admin(username=os.environ.get("ADMIN_USERNAME", "admin"))
            admin.set_password(os.environ.get("ADMIN_PASSWORD", "admin123"))
            db.session.add(admin)

        if db.session.query(Product).count() == 0:
            samples = [
                ("wireless-headphones", "Wireless Bluetooth Headphones",
                 "Over-ear headphones with active noise cancelling, 30-hour battery and a comfortable fit for all-day listening.",
                 "79.99", 25),
                ("smart-watch", "Smart Watch Series 5",
                 "Fitness tracking, heart-rate monitor, sleep analysis and a bright always-on display. Water resistant.",
                 "129.00", 18),
                ("usb-c-charger", "USB-C Fast Charger 65W",
                 "Compact GaN charger with three ports. Charges laptops, tablets and phones up to 2x faster.",
                 "34.50", 50),
                ("mechanical-keyboard", "Mechanical Keyboard",
                 "RGB backlit mechanical keyboard with tactile switches, full N-key rollover and a detachable cable.",
                 "89.99", 30),
                ("wireless-mouse", "Wireless Optical Mouse",
                 "Ergonomic 2.4GHz wireless mouse with six buttons, adjustable DPI and a 12-month battery life.",
                 "24.99", 60),
                ("portable-ssd", "Portable SSD 1TB",
                 "USB-C external solid-state drive. Up to 1050MB/s read speed, shock resistant and no moving parts.",
                 "99.00", 22),
                ("4k-webcam", "4K Ultra HD Webcam",
                 "1080p/4K webcam with auto-focus, privacy shutter and a built-in dual microphone for clear calls.",
                 "59.99", 15),
                ("led-desk-lamp", "Studio LED Desk Lamp",
                 "Adjustable LED lamp with 5 brightness levels, 3 colour temperatures and a USB charging port.",
                 "44.99", 40),
            ]
            for slug, name, desc, price, stock in samples:
                db.session.add(Product(
                    name=name,
                    description=desc,
                    price=Decimal(price),
                    image=_product_image(slug),
                    stock_quantity=stock,
                ))
        db.session.commit()
    except SQLAlchemyError:
        db.session.rollback()
        app.logger.exception("Seeding database failed")


# ---------------------------------------------------------------------------
# Cart helpers (Flask session storage)
# ---------------------------------------------------------------------------
def get_cart():
    """Return the current cart dict {product_id(str): quantity(int)}."""
    cart = session.get("cart", {})
    # Defensive cleanup of any malformed data.
    clean = {}
    for key, value in cart.items():
        try:
            pid = int(key)
            qty = int(value)
        except (ValueError, TypeError):
            continue
        if pid > 0 and qty > 0:
            clean[str(pid)] = qty
    return clean


def save_cart(cart):
    session["cart"] = cart
    session.modified = True


def cart_items_and_total():
    """Build a list of cart line dicts + grand total (Decimal).

    Silently skips items whose product no longer exists; flags
    quantities that exceed current stock for display.
    """
    cart = get_cart()
    items = []
    total = ZERO
    for pid_str, qty in cart.items():
        product = db.session.get(Product, int(pid_str))
        if product is None:
            continue
        quantity = int(qty)
        subtotal = (product.price * quantity).quantize(CENT, rounding=ROUND_HALF_UP)
        total += subtotal
        items.append({
            "product": product,
            "quantity": quantity,
            "subtotal": subtotal,
            "exceeds_stock": quantity > product.stock_quantity,
            "available": product.stock_quantity,
        })
    total = total.quantize(CENT, rounding=ROUND_HALF_UP)
    return items, total


def is_safe_local_path(value):
    """True only for local absolute paths (blocks open redirects).

    Rejects scheme-relative URLs ('//host') and backslash tricks that
    browsers would otherwise normalise into '//host'. App-generated
    local paths never contain backslashes or control characters.
    """
    if not value:
        return False
    if any(ch in value for ch in ("\r", "\n", "\t", "\\")):
        return False
    if not value.startswith("/"):
        return False
    if value.startswith("//"):
        return False
    return True


def safe_next(default):
    """Only allow local redirect targets (prevent open redirects)."""
    for candidate in (request.form.get("next"), request.args.get("next")):
        if is_safe_local_path(candidate):
            return candidate
    return default


# ---------------------------------------------------------------------------
# Validation helpers
# ---------------------------------------------------------------------------
def parse_price(raw):
    """Parse a non-negative price; return Decimal or None if invalid."""
    if raw is None:
        return None
    s = str(raw).strip()
    if s == "":
        return None
    # Reject scientific notation / weird tokens Decimal would otherwise accept.
    if not re.fullmatch(r"\d+(\.\d+)?|\.\d+", s):
        return None
    try:
        value = Decimal(s)
    except InvalidOperation:
        return None
    if not value.is_finite() or value < 0:
        return None
    if value > MAX_PRICE:
        return None
    return value.quantize(CENT, rounding=ROUND_HALF_UP)


def parse_stock(raw):
    """Parse a non-negative integer stock; return int or None if invalid."""
    if raw is None:
        return None
    s = str(raw).strip()
    if s == "" or not INT_RE.fullmatch(s):
        return None
    value = int(s)
    if value < 0 or value > MAX_STOCK:
        return None
    return value


def parse_quantity(raw, minimum=1):
    """Parse a positive integer quantity; return int or None if invalid."""
    if raw is None:
        return None
    s = str(raw).strip()
    if s == "" or not INT_RE.fullmatch(s):
        return None
    value = int(s)
    if value < minimum:
        return None
    return value


def clean_text(raw, max_len, required=True):
    s = (raw or "").strip()
    if len(s) > max_len:
        s = s[:max_len]
    if required and s == "":
        return None
    return s


# ---------------------------------------------------------------------------
# Admin auth helpers
# ---------------------------------------------------------------------------
def get_current_admin():
    admin_id = session.get("admin_id")
    if not admin_id:
        return None
    try:
        return db.session.get(Admin, admin_id)
    except SQLAlchemyError:
        return None


def admin_required(view):
    @wraps(view)
    def wrapped(*args, **kwargs):
        if get_current_admin() is None:
            flash("Please log in as admin to continue.", "warning")
            return redirect(url_for("admin_login", next=request.full_path.rstrip("?")))
        return view(*args, **kwargs)
    return wrapped


# ---------------------------------------------------------------------------
# Routes
# ---------------------------------------------------------------------------
def register_routes(app):

    # ============================ PUBLIC ============================
    @app.route("/")
    def index():
        query = request.args.get("q", "", type=str).strip()
        products_query = db.session.query(Product)
        if query:
            # Escape LIKE wildcards so user input can't alter matching.
            safe_q = query.replace("\\", "\\\\").replace("%", "\\%").replace("_", "\\_")
            pattern = f"%{safe_q}%"
            products_query = products_query.filter(
                or_(
                    Product.name.ilike(pattern, escape="\\"),
                    Product.description.ilike(pattern, escape="\\"),
                )
            )
        products = products_query.order_by(Product.name.asc()).all()
        return render_template("index.html", products=products, query=query)

    @app.route("/products")
    def products():
        # Alias for the home page product listing.
        return redirect(url_for("index"))

    @app.route("/product/<int:product_id>")
    def product_detail(product_id):
        product = db.session.get(Product, product_id)
        if product is None:
            abort(404)
        return render_template("product_detail.html", product=product)

    # ============================ CART ==============================
    @app.route("/cart")
    def cart_view():
        items, total = cart_items_and_total()
        return render_template("cart.html", items=items, total=total)

    @app.route("/cart/add/<int:product_id>", methods=["POST"])
    def cart_add(product_id):
        product = db.session.get(Product, product_id)
        if product is None:
            abort(404)

        quantity = parse_quantity(request.form.get("quantity", "1"))
        if quantity is None:
            flash("Please enter a valid quantity (a whole number of 1 or more).", "error")
            return redirect(safe_next(url_for("product_detail", product_id=product_id)))

        if product.stock_quantity <= 0:
            flash(f"'{product.name}' is out of stock.", "error")
            return redirect(safe_next(url_for("product_detail", product_id=product_id)))

        cart = get_cart()
        current = cart.get(str(product_id), 0)
        if current + quantity > product.stock_quantity:
            available = product.stock_quantity - current
            if available <= 0:
                flash(f"You already have all available stock of '{product.name}' in your cart.", "error")
            else:
                flash(
                    f"Cannot add {quantity}. Only {available} more '{product.name}' available "
                    f"(you have {current} in your cart, {product.stock_quantity} in stock).",
                    "error",
                )
            return redirect(safe_next(url_for("product_detail", product_id=product_id)))

        cart[str(product_id)] = current + quantity
        save_cart(cart)
        flash(f"Added {quantity} x '{product.name}' to your cart.", "success")
        return redirect(safe_next(url_for("cart_view")))

    @app.route("/cart/update/<int:product_id>", methods=["POST"])
    def cart_update(product_id):
        product = db.session.get(Product, product_id)
        if product is None:
            abort(404)

        raw = request.form.get("quantity", "").strip()
        # Quantity must be a whole number of 1 or more; removal is a separate action.
        quantity = parse_quantity(raw)
        if quantity is None:
            flash("Please enter a valid whole number quantity of 1 or more.", "error")
            return redirect(url_for("cart_view"))

        if quantity > product.stock_quantity:
            flash(f"Only {product.stock_quantity} of '{product.name}' available.", "error")
            return redirect(url_for("cart_view"))

        cart = get_cart()
        if str(product_id) not in cart:
            flash("That item is not in your cart.", "error")
            return redirect(url_for("cart_view"))
        cart[str(product_id)] = quantity
        save_cart(cart)
        flash("Cart updated.", "success")
        return redirect(url_for("cart_view"))

    @app.route("/cart/increase/<int:product_id>", methods=["POST"])
    def cart_increase(product_id):
        product = db.session.get(Product, product_id)
        if product is None:
            abort(404)
        cart = get_cart()
        key = str(product_id)
        current = cart.get(key, 0)
        if key not in cart:
            flash("That item is not in your cart.", "error")
            return redirect(url_for("cart_view"))
        if current + 1 > product.stock_quantity:
            flash(f"Only {product.stock_quantity} of '{product.name}' available.", "error")
            return redirect(url_for("cart_view"))
        cart[key] = current + 1
        save_cart(cart)
        return redirect(url_for("cart_view"))

    @app.route("/cart/decrease/<int:product_id>", methods=["POST"])
    def cart_decrease(product_id):
        cart = get_cart()
        key = str(product_id)
        current = cart.get(key, 0)
        if key not in cart:
            flash("That item is not in your cart.", "error")
            return redirect(url_for("cart_view"))
        if current - 1 < 1:
            flash("Quantity cannot go below 1. Use Remove to take it out.", "warning")
            return redirect(url_for("cart_view"))
        cart[key] = current - 1
        save_cart(cart)
        return redirect(url_for("cart_view"))

    @app.route("/cart/remove/<int:product_id>", methods=["POST"])
    def cart_remove(product_id):
        cart = get_cart()
        removed = cart.pop(str(product_id), None)
        save_cart(cart)
        flash("Item removed from cart." if removed else "That item was not in your cart.",
              "info" if removed else "warning")
        return redirect(url_for("cart_view"))

    @app.route("/cart/clear", methods=["POST"])
    def cart_clear():
        save_cart({})
        flash("Your cart has been cleared.", "info")
        return redirect(url_for("cart_view"))

    # =========================== CHECKOUT ===========================
    @app.route("/checkout", methods=["GET", "POST"])
    def checkout():
        items, total = cart_items_and_total()

        if request.method == "POST":
            if not items:
                flash("Your cart is empty. Add products before checking out.", "error")
                return redirect(url_for("index"))

            # ---- Server-side form validation ----
            name = clean_text(request.form.get("name"), 150)
            email = clean_text(request.form.get("email"), 255)
            phone = clean_text(request.form.get("phone"), 50)
            address = clean_text(request.form.get("address"), 1000)

            errors = []
            if not name:
                errors.append("Customer name is required.")
            if not email:
                errors.append("Email address is required.")
            elif not EMAIL_RE.fullmatch(email):
                errors.append("Please enter a valid email address.")
            if not phone:
                errors.append("Phone number is required.")
            elif not PHONE_RE.fullmatch(phone):
                errors.append("Please enter a valid phone number.")
            if not address or len(address.strip()) < 5:
                errors.append("A valid delivery address is required.")

            # Reject any line that exceeds current stock before touching DB.
            for line in items:
                if line["exceeds_stock"]:
                    errors.append(
                        f"Only {line['available']} of '{line['product'].name}' available; "
                        f"you have {line['quantity']} in your cart."
                    )

            if errors:
                for e in errors:
                    flash(e, "error")
                return render_template(
                    "checkout.html",
                    items=items,
                    total=total,
                    payment_method=PAYMENT_METHOD,
                    form=request.form,
                )

            # ---- Transactional order placement ----
            cart = get_cart()
            try:
                order = place_order(
                    name=name,
                    email=email,
                    phone=phone,
                    address=address,
                    cart=cart,
                )
                db.session.commit()
            except OrderError as e:
                db.session.rollback()
                flash(str(e), "error")
                return redirect(url_for("cart_view"))
            except SQLAlchemyError:
                db.session.rollback()
                app.logger.exception("Failed to place order")
                flash("Something went wrong while placing your order. Please try again.", "error")
                return redirect(url_for("checkout"))

            # Success: clear cart, remember order in session history.
            save_cart({})
            history = session.get("order_history", [])
            history.append(order.order_number)
            session["order_history"] = history[-50:]
            session.modified = True

            flash(f"Order {order.order_number} placed successfully! Thank you.", "success")
            return redirect(url_for("order_success", order_number=order.order_number))

        # GET
        if not items:
            flash("Your cart is empty. Add products before checking out.", "info")
            return redirect(url_for("cart_view"))
        return render_template(
            "checkout.html",
            items=items,
            total=total,
            payment_method=PAYMENT_METHOD,
            form={},
        )

    def place_order(name, email, phone, address, cart):
        """Create customer + order + items and reduce stock. Caller commits."""
        if not cart:
            raise OrderError("Your cart is empty.")

        # Re-read products fresh & lock the rows we need (best-effort on SQLite).
        product_ids = []
        for pid_str, qty in cart.items():
            try:
                pid = int(pid_str)
                qty = int(qty)
            except (ValueError, TypeError):
                raise OrderError("Your cart contains an invalid item. Please review it.")
            if pid <= 0 or qty < 1:
                raise OrderError("Your cart contains an invalid item. Please review it.")
            product_ids.append(pid)

        products = {}
        if product_ids:
            rows = db.session.query(Product).filter(Product.id.in_(product_ids)).all()
            products = {p.id: p for p in rows}

        # Validate every line + compute total BEFORE mutating anything.
        total = ZERO
        lines = []
        for pid_str, qty in cart.items():
            pid = int(pid_str)
            qty = int(qty)
            product = products.get(pid)
            if product is None:
                raise OrderError("One of the products in your cart no longer exists.")
            if product.stock_quantity < qty:
                raise OrderError(
                    f"Sorry, only {product.stock_quantity} of '{product.name}' are available. "
                    f"Please adjust your cart."
                )
            unit_price = Decimal(str(product.price))
            subtotal = (unit_price * qty).quantize(CENT, rounding=ROUND_HALF_UP)
            total += subtotal
            lines.append((product, qty, unit_price, subtotal))

        total = total.quantize(CENT, rounding=ROUND_HALF_UP)

        # Reuse an existing customer with the same email (case-insensitive);
        # otherwise create a new customer. Existing details are not overwritten.
        email_norm = email.strip().lower()
        customer = db.session.query(Customer).filter(func.lower(Customer.email) == email_norm).first()
        if customer is None:
            customer = Customer(name=name, email=email, phone=phone, address=address)
            db.session.add(customer)
            db.session.flush()  # get customer.id

        order = Order(
            order_number="PENDING",
            customer_id=customer.id,
            total_amount=total,
            status="Pending",
            payment_method=PAYMENT_METHOD,
        )
        db.session.add(order)
        db.session.flush()  # get order.id

        order.order_number = f"ORD-{order.id:06d}"

        for product, qty, unit_price, subtotal in lines:
            # Re-validate stock immediately before decrementing (defensive).
            if product.stock_quantity < qty:
                raise OrderError(
                    f"Sorry, only {product.stock_quantity} of '{product.name}' are available."
                )
            product.stock_quantity -= qty
            db.session.add(OrderItem(
                order_id=order.id,
                product_id=product.id,
                product_name=product.name,
                unit_price=unit_price,
                quantity=qty,
                subtotal=subtotal,
            ))

        db.session.flush()
        return order

    # ======================== ORDER HISTORY =========================
    @app.route("/order/success/<order_number>")
    def order_success(order_number):
        order = get_order_or_404(order_number)
        return render_template("order_success.html", order=order, payment_method=PAYMENT_METHOD)

    @app.route("/orders")
    def orders():
        history_numbers = session.get("order_history", [])
        my_orders = []
        if history_numbers:
            rows = db.session.query(Order).filter(Order.order_number.in_(history_numbers)).all()
            by_number = {o.order_number: o for o in rows}
            my_orders = [by_number[n] for n in history_numbers if n in by_number]
            my_orders.reverse()
        return render_template("orders.html", my_orders=my_orders)

    @app.route("/orders/find", methods=["POST"])
    def order_find():
        order_number = (request.form.get("order_number") or "").strip().upper()
        email = (request.form.get("email") or "").strip().lower()

        if not order_number or not ORDER_NUMBER_RE.fullmatch(order_number):
            flash("Please enter a valid order number.", "error")
            return redirect(url_for("orders"))
        if not email or not EMAIL_RE.fullmatch(email):
            flash("Please enter the email used for the order.", "error")
            return redirect(url_for("orders"))

        order = db.session.query(Order).filter(func.upper(Order.order_number) == order_number).first()
        if order is None or order.customer is None or order.customer.email.strip().lower() != email:
            flash("No matching order found. Check your order number and email.", "error")
            return redirect(url_for("orders"))
        return redirect(url_for("order_detail", order_number=order.order_number))

    @app.route("/order/<order_number>")
    def order_detail(order_number):
        order = get_order_or_404(order_number)
        return render_template("order_detail.html", order=order)

    def get_order_or_404(order_number):
        order = db.session.query(Order).filter(Order.order_number == order_number).first()
        if order is None:
            # also allow numeric id lookup
            if order_number.isdigit():
                order = db.session.get(Order, int(order_number))
        if order is None:
            abort(404)
        return order

    # ============================= ADMIN ============================
    @app.route("/admin/login", methods=["GET", "POST"])
    def admin_login():
        if get_current_admin() is not None:
            return redirect(url_for("admin_dashboard"))

        if request.method == "POST":
            username = (request.form.get("username") or "").strip()
            password = request.form.get("password") or ""

            if not username or not password:
                flash("Please enter both username and password.", "error")
                return render_template("admin/login.html", username=username)

            admin = db.session.query(Admin).filter(Admin.username == username).first()
            if admin is None or not admin.check_password(password):
                flash("Invalid username or password.", "error")
                return render_template("admin/login.html", username=username)

            # Reset session on login (session-fixation protection) but keep cart.
            cart = session.get("cart")
            order_history = session.get("order_history")
            session.clear()
            session["admin_id"] = admin.id
            if cart:
                session["cart"] = cart
            if order_history:
                session["order_history"] = order_history
            session.modified = True
            flash(f"Welcome back, {admin.username}.", "success")
            next_url = request.form.get("next") or request.args.get("next") or ""
            if is_safe_local_path(next_url):
                return redirect(next_url)
            return redirect(url_for("admin_dashboard"))

        return render_template("admin/login.html", username="")

    @app.route("/admin/logout", methods=["POST", "GET"])
    def admin_logout():
        session.pop("admin_id", None)
        session.modified = True
        flash("You have been logged out.", "info")
        return redirect(url_for("admin_login"))

    @app.route("/admin")
    @admin_required
    def admin_dashboard():
        total_products = db.session.query(func.count(Product.id)).scalar() or 0
        total_orders = db.session.query(func.count(Order.id)).scalar() or 0
        total_customers = db.session.query(func.count(Customer.id)).scalar() or 0

        # Total sales = sum of total amounts across all orders.
        total_sales = db.session.query(func.coalesce(func.sum(Order.total_amount), 0)) \
            .scalar() or Decimal("0")

        recent_orders = db.session.query(Order).order_by(Order.order_date.desc(), Order.id.desc()).limit(8).all()
        low_stock = db.session.query(Product).filter(Product.stock_quantity <= 5) \
            .order_by(Product.stock_quantity.asc()).limit(8).all()

        return render_template(
            "admin/dashboard.html",
            total_products=total_products,
            total_orders=total_orders,
            total_customers=total_customers,
            total_sales=Decimal(str(total_sales)),
            recent_orders=recent_orders,
            low_stock=low_stock,
        )

    # --------------------- admin product management ---------------------
    @app.route("/admin/products")
    @admin_required
    def admin_products():
        products = db.session.query(Product).order_by(Product.id.desc()).all()
        return render_template("admin/products.html", products=products)

    @app.route("/admin/products/add", methods=["GET", "POST"])
    @admin_required
    def admin_product_add():
        if request.method == "POST":
            ok, errors, values = validate_product_form(request.form, request.files)
            if ok:
                product = Product(
                    name=values["name"],
                    description=values["description"],
                    price=values["price"],
                    image=values["image"],
                    stock_quantity=values["stock_quantity"],
                )
                try:
                    db.session.add(product)
                    db.session.commit()
                except SQLAlchemyError:
                    db.session.rollback()
                    app.logger.exception("Add product failed")
                    flash("Could not save the product. Please try again.", "error")
                    return render_template("admin/product_form.html", mode="add", form=request.form, errors=errors)
                flash(f"Product '{product.name}' added.", "success")
                return redirect(url_for("admin_products"))
            for e in errors:
                flash(e, "error")
            return render_template("admin/product_form.html", mode="add", form=request.form, errors=errors)

        return render_template("admin/product_form.html", mode="add", form={}, errors=[])

    @app.route("/admin/products/<int:product_id>/edit", methods=["GET", "POST"])
    @admin_required
    def admin_product_edit(product_id):
        product = db.session.get(Product, product_id)
        if product is None:
            abort(404)

        if request.method == "POST":
            ok, errors, values = validate_product_form(request.form, request.files, existing=product)
            if ok:
                try:
                    product.name = values["name"]
                    product.description = values["description"]
                    product.price = values["price"]
                    product.image = values["image"]
                    product.stock_quantity = values["stock_quantity"]
                    db.session.commit()
                except SQLAlchemyError:
                    db.session.rollback()
                    app.logger.exception("Edit product failed")
                    flash("Could not update the product. Please try again.", "error")
                    return render_template("admin/product_form.html", mode="edit", product=product,
                                           form=request.form, errors=errors)
                flash(f"Product '{product.name}' updated.", "success")
                return redirect(url_for("admin_products"))
            for e in errors:
                flash(e, "error")
            return render_template("admin/product_form.html", mode="edit", product=product,
                                   form=request.form, errors=errors)

        form = {
            "name": product.name,
            "description": product.description,
            "price": str(product.price),
            "image": product.image,
            "stock_quantity": str(product.stock_quantity),
        }
        return render_template("admin/product_form.html", mode="edit", product=product, form=form, errors=[])

    @app.route("/admin/products/<int:product_id>/delete", methods=["POST"])
    @admin_required
    def admin_product_delete(product_id):
        product = db.session.get(Product, product_id)
        if product is None:
            abort(404)
        name = product.name
        try:
            db.session.delete(product)
            db.session.commit()
        except SQLAlchemyError:
            db.session.rollback()
            app.logger.exception("Delete product failed")
            flash("Could not delete the product. Please try again.", "error")
            return redirect(url_for("admin_products"))
        flash(f"Product '{name}' deleted.", "success")
        return redirect(url_for("admin_products"))

    # --------------------- admin order management ---------------------
    @app.route("/admin/orders")
    @admin_required
    def admin_orders():
        status_filter = (request.args.get("status") or "").strip()
        query = db.session.query(Order).order_by(Order.order_date.desc(), Order.id.desc())
        if status_filter in ORDER_STATUSES:
            query = query.filter(Order.status == status_filter)
        orders_list = query.all()
        return render_template("admin/orders.html", orders=orders_list, status_filter=status_filter)

    @app.route("/admin/orders/<int:order_id>")
    @admin_required
    def admin_order_detail(order_id):
        order = db.session.get(Order, order_id)
        if order is None:
            abort(404)
        return render_template("admin/order_detail.html", order=order)

    @app.route("/admin/orders/<int:order_id>/status", methods=["POST"])
    @admin_required
    def admin_order_status(order_id):
        order = db.session.get(Order, order_id)
        if order is None:
            abort(404)

        new_status = (request.form.get("status") or "").strip()
        if new_status not in ORDER_STATUSES:
            flash("Invalid order status.", "error")
            return redirect(url_for("admin_order_detail", order_id=order_id))

        try:
            set_order_status(order, new_status)
            db.session.commit()
        except StockError as e:
            db.session.rollback()
            flash(str(e), "error")
            return redirect(url_for("admin_order_detail", order_id=order_id))
        except SQLAlchemyError:
            db.session.rollback()
            app.logger.exception("Status update failed")
            flash("Could not update order status. Please try again.", "error")
            return redirect(url_for("admin_order_detail", order_id=order_id))

        flash(f"Order {order.order_number} marked as {new_status}.", "success")
        return redirect(url_for("admin_order_detail", order_id=order_id))

    def set_order_status(order, new_status):
        """Update status; restore/re-deduct stock around 'Cancelled'."""
        old_status = order.status
        if old_status == new_status:
            return

        if new_status == "Cancelled" and old_status != "Cancelled":
            # Restore stock for every item.
            for item in order.items:
                if item.product is not None:
                    item.product.stock_quantity += item.quantity
        elif old_status == "Cancelled" and new_status != "Cancelled":
            # Re-validate stock before re-deducting.
            for item in order.items:
                if item.product is not None and item.product.stock_quantity < item.quantity:
                    raise StockError(
                        f"Cannot reactivate: only {item.product.stock_quantity} of "
                        f"'{item.product_name}' in stock."
                    )
            for item in order.items:
                if item.product is not None:
                    item.product.stock_quantity -= item.quantity

        order.status = new_status

    # --------------------- image upload handling ---------------------
    def handle_image(request_form, request_files, existing_image=None):
        """Return (image_reference, error). Uploaded file takes priority."""
        # File upload
        file_storage = request_files.get("image_file")
        if file_storage is not None and getattr(file_storage, "filename", ""):
            original = file_storage.filename
            ext = os.path.splitext(original)[1].lower()
            if ext not in ALLOWED_IMAGE_EXTENSIONS:
                return None, (f"Unsupported image type '{ext}'. Allowed: "
                              + ", ".join(sorted(ALLOWED_IMAGE_EXTENSIONS)) + ".")
            filename = secure_filename(original)
            base = os.path.splitext(filename)[0] or "image"
            unique = f"{base}-{uuid.uuid4().hex[:12]}{ext}"
            _safe_makedirs(UPLOAD_FOLDER)
            dest = os.path.join(UPLOAD_FOLDER, unique)
            try:
                file_storage.save(dest)
            except OSError:
                return None, "Could not save uploaded image."
            # When uploads fall back to a temp dir (read-only FS), the file
            # won't be under static/; reference it but note it's ephemeral.
            return f"uploads/{unique}", None

        # Plain image reference (URL or filename)
        raw = (request_form.get("image") or "").strip()
        if raw:
            if len(raw) > 500:
                return None, "Image reference is too long."
            if raw.startswith("http://") or raw.startswith("https://"):
                return raw, None
            # Reject traversal; keep it a simple local filename.
            cleaned = raw.replace("\\", "/").lstrip("/")
            if ".." in cleaned.split("/"):
                return None, "Invalid image path."
            return cleaned, None

        # No new image provided.
        if existing_image is not None:
            return existing_image, None
        return PLACEHOLDER_IMAGE, None

    def validate_product_form(form, files, existing=None):
        """Validate product input. Returns (ok, errors, values)."""
        errors = []

        name = clean_text(form.get("name"), 150)
        if not name:
            errors.append("Product name is required.")

        description = clean_text(form.get("description"), 2000, required=False) or ""

        price = parse_price(form.get("price"))
        if price is None:
            errors.append("Please enter a valid price (0 or more, numbers only).")

        stock = parse_stock(form.get("stock_quantity"))
        if stock is None:
            errors.append("Please enter a valid stock quantity (whole number, 0 or more).")

        image, image_error = handle_image(form, files,
                                          existing_image=(existing.image if existing else None))
        if image_error:
            errors.append(image_error)

        values = {
            "name": name or "",
            "description": description,
            "price": price if price is not None else Decimal("0.00"),
            "stock_quantity": stock if stock is not None else 0,
            "image": image or PLACEHOLDER_IMAGE,
        }
        return (len(errors) == 0), errors, values

    # ============================= MISC =============================
    @app.route("/healthz")
    def healthz():
        """Simple health check (also verifies DB connectivity)."""
        try:
            db.session.execute(select(1)).scalar()
            return {"status": "ok", "database": "ok"}
        except SQLAlchemyError:
            return {"status": "ok", "database": "error"}, 503

    # --------------------- robots (nice-to-have) ---------------------
    @app.route("/favicon.ico")
    def favicon():
        return redirect(url_for("static", filename="images/favicon.svg"))


# ---------------------------------------------------------------------------
# CLI commands
# ---------------------------------------------------------------------------
def register_cli(app):
    @app.cli.command("init-db")
    def init_db_command():
        """Create all tables."""
        db.create_all()
        click_echo("Initialised the database.")

    @app.cli.command("create-admin")
    def create_admin_command():
        """Create an admin user (reads ADMIN_USERNAME / ADMIN_PASSWORD env)."""
        username = os.environ.get("ADMIN_USERNAME", "admin")
        password = os.environ.get("ADMIN_PASSWORD", "admin123")
        admin = db.session.query(Admin).filter(Admin.username == username).first()
        if admin is None:
            admin = Admin(username=username)
            db.session.add(admin)
        admin.set_password(password)
        db.session.commit()
        click_echo(f"Admin '{username}' ready.")

    def click_echo(msg):
        print(msg)


# ---------------------------------------------------------------------------
# Error handling
# ---------------------------------------------------------------------------
def register_error_handlers(app):
    @app.errorhandler(400)
    def bad_request(e):
        return render_template("errors/400.html", message=getattr(e, "description", "")), 400

    @app.errorhandler(403)
    def forbidden(e):
        return render_template("errors/403.html"), 403

    @app.errorhandler(404)
    def not_found(e):
        return render_template("errors/404.html"), 404

    @app.errorhandler(405)
    def method_not_allowed(e):
        return render_template("errors/405.html"), 405

    @app.errorhandler(413)
    def too_large(e):
        return render_template("errors/413.html"), 413

    @app.errorhandler(500)
    def server_error(e):
        db.session.rollback()
        return render_template("errors/500.html"), 500

    @app.errorhandler(SQLAlchemyError)
    def database_error(e):
        db.session.rollback()
        app.logger.exception("Database error")
        return render_template("errors/500.html"), 500


# ---------------------------------------------------------------------------
# Entry point
# ---------------------------------------------------------------------------
app = create_app()

if __name__ == "__main__":
    port = int(os.environ.get("PORT", "5000"))
    host = os.environ.get("HOST", "0.0.0.0")
    debug = os.environ.get("FLASK_DEBUG", "0") == "1"
    app.run(host=host, port=port, debug=debug)

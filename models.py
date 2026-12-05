"""
models.py
---------
Database models for the Online Shopping Cart System.

Database tables (SQLite, via Flask-SQLAlchemy):

    1. Product    -> Products
    2. Customer   -> Customers
    3. Order      -> Orders
    4. OrderItem  -> OrderItems
    5. Admin      -> Admins

Primary keys are integer auto-increment ids. Foreign keys link
Order -> Customer, OrderItem -> Order and OrderItem -> Product.
"""

from datetime import datetime, timezone

from flask import url_for
from sqlalchemy import CheckConstraint, event
from sqlalchemy.engine import Engine

from flask_sqlalchemy import SQLAlchemy

db = SQLAlchemy()

# Valid order statuses shown in admin + public UI.
ORDER_STATUSES = ["Pending", "Processing", "Delivered", "Cancelled"]
PAYMENT_METHOD = "Cash on Delivery"

PLACEHOLDER_IMAGE = "placeholder.svg"


def utcnow():
    """Current UTC time as a naive datetime (SQLite friendly)."""
    return datetime.now(timezone.utc).replace(tzinfo=None)


# ---------------------------------------------------------------------------
# SQLite foreign-key enforcement
# ---------------------------------------------------------------------------
@event.listens_for(Engine, "connect")
def _enable_sqlite_foreign_keys(dbapi_connection, connection_record):
    """Turn on PRAGMA foreign_keys for every new SQLite connection."""
    try:
        cursor = dbapi_connection.cursor()
        cursor.execute("PRAGMA foreign_keys=ON")
        cursor.close()
    except Exception:
        # Not a SQLite connection; ignore.
        pass


# ---------------------------------------------------------------------------
# Products
# ---------------------------------------------------------------------------
class Product(db.Model):
    __tablename__ = "Products"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(150), nullable=False)
    description = db.Column(db.Text, nullable=False, default="", server_default="")
    price = db.Column(db.Numeric(10, 2), nullable=False, default=0)
    image = db.Column(db.String(500), nullable=False, default=PLACEHOLDER_IMAGE,
                      server_default=PLACEHOLDER_IMAGE)
    stock_quantity = db.Column(db.Integer, nullable=False, default=0, server_default="0")

    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)
    updated_at = db.Column(db.DateTime, nullable=False, default=utcnow, onupdate=utcnow)

    __table_args__ = (
        CheckConstraint("price >= 0", name="ck_product_price_non_negative"),
        CheckConstraint("stock_quantity >= 0", name="ck_product_stock_non_negative"),
    )

    def __repr__(self):  # pragma: no cover
        return f"<Product {self.id} {self.name!r}>"

    @property
    def in_stock(self):
        return self.stock_quantity > 0

    @property
    def image_url(self):
        """Resolve the stored image reference to a safe public URL."""
        img = (self.image or "").strip()
        if not img:
            img = PLACEHOLDER_IMAGE

        # Absolute external URLs are allowed.
        if img.startswith("http://") or img.startswith("https://"):
            return img

        # Local files live under static/images. Prevent path traversal.
        safe = img.replace("\\", "/").lstrip("/")
        while safe.startswith("./"):
            safe = safe[2:]
        parts = [p for p in safe.split("/") if p not in ("", ".", "..")]
        safe = "/".join(parts)
        if not safe:
            safe = PLACEHOLDER_IMAGE

        if safe.startswith("static/"):
            return url_for("static", filename=safe[len("static/"):])
        if safe.startswith("images/"):
            return url_for("static", filename=safe)
        return url_for("static", filename="images/" + safe)


# ---------------------------------------------------------------------------
# Customers
# ---------------------------------------------------------------------------
class Customer(db.Model):
    __tablename__ = "Customers"

    id = db.Column(db.Integer, primary_key=True)
    name = db.Column(db.String(150), nullable=False)
    email = db.Column(db.String(255), nullable=False, index=True)
    phone = db.Column(db.String(50), nullable=False)
    address = db.Column(db.Text, nullable=False)

    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    orders = db.relationship("Order", backref="customer", lazy="dynamic",
                             cascade="all, delete-orphan")

    def __repr__(self):  # pragma: no cover
        return f"<Customer {self.id} {self.name!r} {self.email!r}>"


# ---------------------------------------------------------------------------
# Orders
# ---------------------------------------------------------------------------
class Order(db.Model):
    __tablename__ = "Orders"

    id = db.Column(db.Integer, primary_key=True)
    order_number = db.Column(db.String(32), nullable=False, unique=True, index=True)

    customer_id = db.Column(db.Integer, db.ForeignKey("Customers.id", ondelete="CASCADE"),
                            nullable=False, index=True)

    order_date = db.Column(db.DateTime, nullable=False, default=utcnow)
    total_amount = db.Column(db.Numeric(10, 2), nullable=False, default=0)
    status = db.Column(db.String(32), nullable=False, default="Pending", server_default="Pending")
    payment_method = db.Column(db.String(50), nullable=False, default=PAYMENT_METHOD,
                               server_default=PAYMENT_METHOD)

    items = db.relationship("OrderItem", backref="order", lazy="select",
                            cascade="all, delete-orphan",
                            order_by="OrderItem.id")

    __table_args__ = (
        CheckConstraint("total_amount >= 0", name="ck_order_total_non_negative"),
    )

    def __repr__(self):  # pragma: no cover
        return f"<Order {self.order_number} {self.total_amount} {self.status}>"

    @property
    def item_count(self):
        return sum(item.quantity for item in self.items)


# ---------------------------------------------------------------------------
# Order items
# ---------------------------------------------------------------------------
class OrderItem(db.Model):
    __tablename__ = "OrderItems"

    id = db.Column(db.Integer, primary_key=True)
    order_id = db.Column(db.Integer, db.ForeignKey("Orders.id", ondelete="CASCADE"),
                         nullable=False, index=True)
    # Nullable: a product can later be deleted while order history remains.
    product_id = db.Column(db.Integer, db.ForeignKey("Products.id", ondelete="SET NULL"),
                           nullable=True, index=True)

    # Snapshot of what was bought (immune to later product edits/deletes).
    product_name = db.Column(db.String(150), nullable=False)
    unit_price = db.Column(db.Numeric(10, 2), nullable=False, default=0)
    quantity = db.Column(db.Integer, nullable=False, default=1)
    subtotal = db.Column(db.Numeric(10, 2), nullable=False, default=0)

    product = db.relationship("Product", backref=db.backref("order_items", lazy="select"))

    __table_args__ = (
        CheckConstraint("quantity > 0", name="ck_order_item_quantity_positive"),
        CheckConstraint("unit_price >= 0", name="ck_order_item_price_non_negative"),
        CheckConstraint("subtotal >= 0", name="ck_order_item_subtotal_non_negative"),
    )

    def __repr__(self):  # pragma: no cover
        return f"<OrderItem order={self.order_id} product={self.product_name!r} x{self.quantity}>"


# ---------------------------------------------------------------------------
# Admins
# ---------------------------------------------------------------------------
class Admin(db.Model):
    __tablename__ = "Admins"

    id = db.Column(db.Integer, primary_key=True)
    username = db.Column(db.String(80), nullable=False, unique=True, index=True)
    password_hash = db.Column(db.String(255), nullable=False)
    created_at = db.Column(db.DateTime, nullable=False, default=utcnow)

    def set_password(self, raw_password):
        from werkzeug.security import generate_password_hash
        self.password_hash = generate_password_hash(raw_password)

    def check_password(self, raw_password):
        from werkzeug.security import check_password_hash
        return check_password_hash(self.password_hash, raw_password)

    def __repr__(self):  # pragma: no cover
        return f"<Admin {self.username!r}>"

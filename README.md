# Online Shopping Cart System

A complete, beginner-friendly, **web-based Online Shopping Cart System** built with **Python 3 + Flask**, **Flask-SQLAlchemy**, **SQLite**, **Jinja2**, **HTML5**, **CSS3** and **Bootstrap 5**.

No Node.js, no other backend framework, no external database. Runs on any machine (including **Replit**).

---

## 1. Features

### Storefront (public)
- **Home page** – website name, navigation menu, product cards (image, name, price, description), **Add to Cart**, **search by name**.
- **Product detail** pages.
- **Shopping cart** (stored in Flask sessions):
  - add products, remove products,
  - increase / decrease quantity,
  - editable quantity field,
  - automatic **subtotal** + **total**,
  - **stock limits** – cannot add more than available stock,
  - clear cart.
- **Checkout** – customer name, email, phone, delivery address, order summary, total amount, **Place Order**, **Cash on Delivery** (no payment gateway).
- **Order history** + order details, order status (**Pending / Processing / Delivered / Cancelled**), "Find my order" by order number + email.

### Product management (admin)
- View all products, **add** new products, **edit**, **delete**.
- Fields: name, description, price, image (URL **or** file upload), stock quantity.
- Server-side validation: **no negative stock**, **no invalid prices**.

### Orders (admin)
- Orders saved in SQLite. Order history + order details.
- Order status update. **Stock is reduced when an order is placed**, restored if cancelled.
- **Customer** details stored.

### Admin dashboard
- **Total Products**, **Total Orders**, **Total Customers**, **Total Sales**.
- Manage Products, Manage Orders, low-stock alerts.
- **Admin login** with **password hashing** (Werkzeug `scrypt`), session-based auth.

### Security & quality
- **SQLAlchemy ORM** (parameterised queries – SQL-injection safe).
- **Password hashing**, login-protected admin area, open-redirect protection.
- **Input validation** on every form + DB `CHECK` constraints.
- **Foreign keys** enforced, **secure file uploads** (`secure_filename`, extension allow-list, size limit).
- Friendly **error pages** (400/403/404/405/413/500), flash messages, rollback on DB errors.
- **Persistent** SQLite database in `instance/shopping_cart.db`.

---

## 2. Project structure

```
app.py                 Flask application: config, routes, validation, order logic
models.py              SQLAlchemy models (Product, Customer, Order, OrderItem, Admin)
requirements.txt       Python dependencies
templates/             Jinja2 templates
    base.html          layout: navbar, footer, Bootstrap, flash messages
    index.html         home + product grid + search
    product_detail.html
    cart.html
    checkout.html
    order_success.html
    order_detail.html
    orders.html        order history
    _order_details.html
    admin/             login, dashboard, products, product_form, orders, order_detail
    errors/            400 / 403 / 404 / 405 / 413 / 500
static/
    css/style.css      custom styling
    js/main.js         basic frontend interactions
    images/            product images + placeholder + favicon
    images/uploads/    uploaded product images
instance/              SQLite database (auto-created): shopping_cart.db
```

---

## 3. Database design

| Table        | Key columns |
|--------------|-------------|
| `Products`   | `id` PK · `name` · `description` · `price` (≥0, 2dp) · `image` · `stock_quantity` (≥0) · timestamps |
| `Customers`  | `id` PK · `name` · `email` · `phone` · `address` · `created_at` |
| `Orders`     | `id` PK · `order_number` unique · `customer_id` FK→Customers · `order_date` · `total_amount` (≥0) · `status` · `payment_method` |
| `OrderItems` | `id` PK · `order_id` FK→Orders · `product_id` FK→Products (nullable) · `product_name` · `unit_price` · `quantity` (>0) · `subtotal` |
| `Admins`     | `id` PK · `username` unique · `password_hash` · `created_at` |

Foreign keys are enforced (`PRAGMA foreign_keys=ON`). Order items snapshot product name/price, so order history survives later product edits/deletion. See `models.py`.

---

## 4. Run it

### Local
```bash
pip install -r requirements.txt
python app.py
# open http://127.0.0.1:5000
```
Or with the Flask CLI:
```bash
pip install -r requirements.txt
flask --app app run
```

### Replit
1. Create a **Python** repl.
2. Add `requirements.txt`, `app.py`, `models.py`, `templates/`, `static/`.
3. Run `python app.py`. (Replit injects `PORT`; the app binds `0.0.0.0`.)
4. The SQLite file `instance/shopping_cart.db` is created automatically and **persists across restarts**.

### Environment variables (all optional)
| Var | Default | Purpose |
|-----|---------|---------|
| `SECRET_KEY` | `dev-secret-change-me-in-production` | Flask session signing — **set a real value in production** |
| `PORT` / `HOST` | `5000` / `0.0.0.0` | bind address |
| `DATABASE_URI` | `sqlite:///instance/shopping_cart.db` | database location |
| `ADMIN_USERNAME` | `admin` | seeded admin username |
| `ADMIN_PASSWORD` | `admin123` | seeded admin password |
| `SHOP_NAME` | `ShopCart` | store name shown in UI |
| `SESSION_COOKIE_SECURE` | `0` | set `1` behind HTTPS |

### CLI helpers
```bash
flask --app app init-db        # create tables
flask --app app create-admin   # create/reset admin from ADMIN_USERNAME / ADMIN_PASSWORD
```

---

## 5. Default admin login

On first run a default admin is created (password hashed):

```
username: admin
password: admin123
```

**Change it in production** via `ADMIN_USERNAME` / `ADMIN_PASSWORD` env vars before first run,
or reset it with `flask --app app create-admin`.

---

## 6. Admin flow

1. Go to **/admin/login**, sign in.
2. **Dashboard** – totals + recent orders + low stock.
3. **Manage Products** – add / edit / delete, set stock & price.
4. **Manage Orders** – filter by status, view details, **update status**.

---

## 7. Shopping flow

1. Browse home, **search**, open a product.
2. **Add to Cart** (quantity validated against stock).
3. Review **/cart**, adjust quantities, see subtotal + total.
4. **Checkout** `/checkout` → enter name / email / phone / address → **Place Order** (Cash on Delivery).
5. Stock is reduced; order saved; redirected to order confirmation; cart cleared.
6. Track under **Order history** `/orders` (+ find by order number + email).

---

## 8. Tech stack

- **Backend:** Python 3, **Flask**
- **Database:** **SQLite** + **Flask-SQLAlchemy**
- **Templates:** **Jinja2**
- **Frontend:** **HTML5**, **CSS3**, **Bootstrap 5** (+ Bootstrap Icons), minimal vanilla JS for basic interactions

No Node.js / Express / PHP / Django.

"""
test_app.py
-----------
Standalone test suite (Python standard-library `unittest`, no extra deps).

Run:
    python test_app.py
or
    python -m unittest test_app -v

Uses an isolated temporary SQLite database; never touches instance/ data.
"""

import os
import sys
import tempfile
import unittest

sys.path.insert(0, os.path.dirname(os.path.abspath(__file__)))

from app import create_app  # noqa: E402
from models import db, Admin, Customer, Order, OrderItem, Product  # noqa: E402


class ShopCartTestCase(unittest.TestCase):
    def setUp(self):
        self.tmpdir = tempfile.mkdtemp(prefix="shopcart-ut-")
        self.db_path = os.path.join(self.tmpdir, "test.db")
        self.app = create_app({
            "TESTING": True,
            "SECRET_KEY": "test-secret",
            "SQLALCHEMY_DATABASE_URI": "sqlite:///" + self.db_path,
        })
        self.client = self.app.test_client()
        self.ctx = self.app.app_context()
        self.ctx.push()

    def tearDown(self):
        db.session.remove()
        self.ctx.pop()

    # ---------- helpers ----------
    def admin_login(self):
        return self.client.post("/admin/login", data={"username": "admin", "password": "admin123"})

    def make_product(self, name="Widget", price="10.00", stock=5, description="desc"):
        p = Product(name=name, description=description, price=price, stock_quantity=stock, image="placeholder.svg")
        db.session.add(p)
        db.session.commit()
        return p.id

    def place_order(self, pid, qty=1, **customer):
        data = {
            "name": customer.get("name", "Jane Doe"),
            "email": customer.get("email", "jane@example.com"),
            "phone": customer.get("phone", "555-123-4567"),
            "address": customer.get("address", "123 Main Street"),
        }
        self.client.post(f"/cart/add/{pid}", data={"quantity": str(qty)})
        return self.client.post("/checkout", data=data, follow_redirects=True)

    # ---------- home & products ----------
    def test_home_page(self):
        r = self.client.get("/")
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"ShopCart", r.data)
        self.assertIn(b'name="q"', r.data)

    def test_seed_products_and_search(self):
        r = self.client.get("/", query_string={"q": "headphones"})
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"Wireless Bluetooth Headphones", r.data)
        r = self.client.get("/", query_string={"q": "zzzznomatch"})
        self.assertIn(b"No products found", r.data)

    def test_product_detail(self):
        pid = self.make_product(name="Special Thing")
        r = self.client.get(f"/product/{pid}")
        self.assertEqual(r.status_code, 200)
        self.assertIn(b"Special Thing", r.data)

    # ---------- product management ----------
    def test_admin_add_edit_delete_product(self):
        self.admin_login()
        # add
        self.client.post("/admin/products/add", data={
            "name": "Admin Made", "description": "x", "price": "15.50", "stock_quantity": "9",
        })
        p = Product.query.filter_by(name="Admin Made").first()
        self.assertIsNotNone(p)
        self.assertEqual(str(p.price), "15.50")
        self.assertEqual(p.stock_quantity, 9)
        # edit
        self.client.post(f"/admin/products/{p.id}/edit", data={
            "name": "Admin Made 2", "price": "20.00", "stock_quantity": "3",
        })
        p = db.session.get(Product, p.id)
        self.assertEqual(p.name, "Admin Made 2")
        self.assertEqual(p.stock_quantity, 3)
        # delete
        pid = p.id
        self.client.post(f"/admin/products/{pid}/delete")
        self.assertIsNone(db.session.get(Product, pid))

    def test_reject_negative_price_and_stock(self):
        self.admin_login()
        self.client.post("/admin/products/add", data={"name": "Bad", "price": "-1", "stock_quantity": "5"})
        self.assertIsNone(Product.query.filter_by(name="Bad").first())
        self.client.post("/admin/products/add", data={"name": "Bad2", "price": "5", "stock_quantity": "-5"})
        self.assertIsNone(Product.query.filter_by(name="Bad2").first())
        self.client.post("/admin/products/add", data={"name": "Bad3", "price": "notanumber", "stock_quantity": "5"})
        self.assertIsNone(Product.query.filter_by(name="Bad3").first())

    def test_product_management_requires_admin(self):
        r = self.client.post("/admin/products/add", data={"name": "X", "price": "1", "stock_quantity": "1"})
        self.assertEqual(r.status_code, 302)
        self.assertIsNone(Product.query.filter_by(name="X").first())

    # ---------- admin auth ----------
    def test_admin_login_logout_and_hashing(self):
        admin = Admin.query.filter_by(username="admin").first()
        self.assertNotEqual(admin.password_hash, "admin123")
        self.assertTrue(admin.check_password("admin123"))
        # blocked when logged out
        self.assertEqual(self.client.get("/admin").status_code, 302)
        # bad password
        r = self.client.post("/admin/login", data={"username": "admin", "password": "nope"})
        self.assertIn(b"Invalid", r.data)
        # good password
        r = self.admin_login()
        self.assertEqual(r.status_code, 302)
        self.assertEqual(self.client.get("/admin").status_code, 200)
        # dashboard stats keys
        page = self.client.get("/admin").data
        for label in (b"Total Products", b"Total Orders", b"Total Customers", b"Total Sales"):
            self.assertIn(label, page)
        # logout
        self.client.post("/admin/logout")
        self.assertEqual(self.client.get("/admin").status_code, 302)

    # ---------- cart ----------
    def test_cart_add_update_remove_and_totals(self):
        pid = self.make_product(name="Cart Item", price="10.00", stock=5)
        self.client.post(f"/cart/add/{pid}", data={"quantity": "2"})
        page = self.client.get("/cart").data
        self.assertIn(b"Cart Item", page)
        self.assertIn(b"20.00", page)  # subtotal+total 2*10
        # increase
        self.client.post(f"/cart/increase/{pid}")
        self.assertIn(b"30.00", self.client.get("/cart").data)
        # decrease
        self.client.post(f"/cart/decrease/{pid}")
        self.assertIn(b"20.00", self.client.get("/cart").data)
        # set quantity
        self.client.post(f"/cart/update/{pid}", data={"quantity": "4"})
        self.assertIn(b"40.00", self.client.get("/cart").data)
        # remove
        self.client.post(f"/cart/remove/{pid}")
        self.assertIn(b"cart is empty", self.client.get("/cart").data.lower())

    def test_cart_prevents_exceeding_stock(self):
        pid = self.make_product(name="Limited", price="5.00", stock=3)
        # cannot add more than stock
        self.client.post(f"/cart/add/{pid}", data={"quantity": "10"})
        page = self.client.get("/cart").data
        self.assertNotIn(b"50.00", page)
        # add max then try increase
        self.client.post(f"/cart/add/{pid}", data={"quantity": "3"})
        self.assertIn(b"15.00", self.client.get("/cart").data)
        self.client.post(f"/cart/increase/{pid}")
        self.assertIn(b"15.00", self.client.get("/cart").data)  # still 3 * 5
        # cannot set qty above stock
        self.client.post(f"/cart/update/{pid}", data={"quantity": "99"})
        self.assertIn(b"15.00", self.client.get("/cart").data)

    def test_cart_rejects_invalid_quantity(self):
        pid = self.make_product(stock=5)
        for bad in ("-1", "0", "abc", "1.5", ""):
            self.client.post(f"/cart/add/{pid}", data={"quantity": bad})
        self.assertIn(b"cart is empty", self.client.get("/cart").data.lower())

    # ---------- checkout / orders ----------
    def test_checkout_creates_order_and_reduces_stock(self):
        pid = self.make_product(name="Buy Me", price="12.50", stock=4)
        before = db.session.get(Product, pid).stock_quantity
        r = self.place_order(pid, qty=2, name="John Buyer", email="john@example.com")
        self.assertEqual(r.status_code, 200)
        order = Order.query.order_by(Order.id.desc()).first()
        self.assertIsNotNone(order)
        self.assertEqual(order.status, "Pending")
        self.assertEqual(order.payment_method, "Cash on Delivery")
        self.assertEqual(str(order.total_amount), "25.00")
        self.assertEqual(order.customer.name, "John Buyer")
        self.assertEqual(order.customer.email, "john@example.com")
        self.assertEqual(len(order.items), 1)
        self.assertEqual(order.items[0].quantity, 2)
        self.assertEqual(db.session.get(Product, pid).stock_quantity, before - 2)
        # cart cleared
        self.assertIn(b"cart is empty", self.client.get("/cart").data.lower())
        # order history + detail
        self.assertIn(order.order_number.encode(), self.client.get("/orders").data)
        self.assertIn(order.order_number.encode(), self.client.get(f"/order/{order.order_number}").data)

    def test_checkout_validation(self):
        pid = self.make_product(stock=5)
        self.client.post(f"/cart/add/{pid}", data={"quantity": "1"})
        r = self.client.post("/checkout", data={"name": "", "email": "bad", "phone": "x", "address": "y"})
        self.assertEqual(r.status_code, 200)
        self.assertEqual(Order.query.count(), 0)  # nothing saved on invalid input

    def test_checkout_blocks_overselling(self):
        pid = self.make_product(stock=1)
        self.client.post(f"/cart/add/{pid}", data={"quantity": "1"})
        # shrink stock after adding to cart
        p = db.session.get(Product, pid)
        p.stock_quantity = 0
        db.session.commit()
        self.client.post("/checkout", data={
            "name": "A", "email": "a@a.com", "phone": "555-1234", "address": "somewhere",
        })
        self.assertEqual(Order.query.count(), 0)

    # ---------- order management ----------
    def test_admin_order_status_update_and_stock_restore(self):
        pid = self.make_product(stock=5, price="10.00")
        self.place_order(pid, qty=1)
        order = Order.query.order_by(Order.id.desc()).first()
        stock_after_order = db.session.get(Product, pid).stock_quantity
        self.admin_login()
        for status in ("Processing", "Delivered"):
            self.client.post(f"/admin/orders/{order.id}/status", data={"status": status})
        self.assertEqual(db.session.get(Order, order.id).status, "Delivered")
        # cancel restores stock
        self.client.post(f"/admin/orders/{order.id}/status", data={"status": "Cancelled"})
        self.assertEqual(db.session.get(Order, order.id).status, "Cancelled")
        self.assertEqual(db.session.get(Product, pid).stock_quantity, stock_after_order + 1)
        # invalid status rejected
        self.client.post(f"/admin/orders/{order.id}/status", data={"status": "Nope"})
        self.assertEqual(db.session.get(Order, order.id).status, "Cancelled")

    def test_order_survives_product_deletion(self):
        pid = self.make_product(name="Doomed", stock=5, price="9.99")
        self.place_order(pid, qty=1)
        order = Order.query.order_by(Order.id.desc()).first()
        num = order.order_number
        db.session.delete(db.session.get(Product, pid))
        db.session.commit()
        item = OrderItem.query.filter_by(order_id=order.id).first()
        self.assertIsNotNone(item)
        self.assertEqual(item.product_name, "Doomed")
        self.assertIn(num.encode(), self.client.get(f"/order/{num}").data)

    # ---------- persistence ----------
    def test_database_persistence(self):
        pid = self.make_product(name="Persist", stock=7)
        self.place_order(pid, qty=1)
        db.session.remove()
        # Re-query in a fresh session against same file
        self.assertEqual(Product.query.filter_by(name="Persist").count(), 1)
        self.assertEqual(Order.query.count(), 1)
        self.assertEqual(Customer.query.count(), 1)

    # ---------- error handling ----------
    def test_error_pages(self):
        self.assertEqual(self.client.get("/does-not-exist").status_code, 404)
        self.assertEqual(self.client.get("/product/99999").status_code, 404)
        self.assertEqual(self.client.get("/cart/add/1").status_code, 405)  # POST only


if __name__ == "__main__":
    unittest.main(verbosity=2)

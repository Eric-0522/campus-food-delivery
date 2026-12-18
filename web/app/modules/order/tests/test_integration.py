
"""Integration tests. Run only in the isolated c-order-test Compose web service."""
import os
import re
import unittest
from concurrent.futures import ThreadPoolExecutor
from html import unescape
from unittest.mock import patch

from app import create_app, db
from app.modules.order import services
from app.modules.order.routes import check_prepared


class Integration(unittest.TestCase):
    @classmethod
    def setUpClass(cls):
        if os.environ.get("ORDER_ISOLATED_TEST") != "1":
            raise unittest.SkipTest("Explicit isolated database opt-in required")
        cls.app = create_app()
        cls.app.config["TESTING"] = True
        with cls.app.app_context():
            # Only isolated fixture: ensure deterministic opening hours.
            db.execute("""UPDATE store SET open_time='00:00:00',close_time='23:59:59',
                       is_accepting_orders=1 WHERE store_id=1""")

    def query(self, sql, args=()):
        with self.app.app_context():
            return db.query_one(sql, args)

    def setUp(self):
        self.member = self.app.test_client()
        self.store = self.app.test_client()
        self.member.post("/member/login", data={"email":"chen.yuting@example.edu","password":"Test1234"})
        self.store.get("/stores/admin/login")
        self.store.post("/stores/admin/login", data={"phone":"0223630001","password":"Test1234",
                         "csrf_token":self.token(self.store, "store")})
        self.store.get("/stores/admin/")
        self.member.get("/stores/1")

    def token(self, client, module="order"):
        with client.session_transaction() as session:
            return session[module+"_csrf_token"]

    def field(self, response, name):
        match = re.search(r'name="'+name+r'" value="([^"]*)"', response.get_data(as_text=True))
        self.assertIsNotNone(match, response.get_data(as_text=True)[:500])
        return unescape(match.group(1))

    def create(self, method="credit_card", code=""):
        before = self.query("SELECT MAX(order_id) AS id FROM orders")["id"]
        item = self.query("SELECT item_id FROM v_menu WHERE store_id=1 AND item_status='available' ORDER BY item_id LIMIT 1")["item_id"]
        response = self.member.post("/stores/1/cart", data={"csrf_token":self.token(self.member,"store"),
                         "item_id":str(item),"quantity":"3","note":"少鹽"})
        self.assertEqual(response.status_code, 200)
        self.assertEqual(self.query("SELECT MAX(order_id) AS id FROM orders")["id"], before)
        addr = self.query("SELECT address_id FROM member_address WHERE member_id=1 LIMIT 1")["address_id"]
        form = {"csrf_token":self.token(self.member), "draft":self.field(response,"draft"),
                "address_id":addr,"payment_method":method,"coupon_code":code,"action":"confirm"}
        response = self.member.post("/orders/checkout",data=form)
        self.assertEqual(response.status_code,302)
        order_id = self.query("SELECT MAX(order_id) AS id FROM orders")["id"]
        self.assertGreater(order_id,before)
        self.assertEqual(self.query("SELECT COUNT(*) AS n FROM delivery WHERE order_id=%s",(order_id,))["n"],0)
        self.assertEqual(self.member.get(f"/orders/{order_id}").status_code,200)
        return order_id

    def state(self, order_id):
        return self.query("SELECT * FROM orders WHERE order_id=%s",(order_id,))

    def delivery(self, order_id):
        return self.query("SELECT COUNT(*) AS n FROM delivery WHERE order_id=%s",(order_id,))["n"]

    def prepare(self, order_id, action):
        response = self.store.post(f"/stores/admin/orders/{order_id}/lines/1/prepared",
            data={"action":action,"csrf_token":self.token(self.store,"store")})
        self.assertEqual(response.status_code,302)

    def pay(self, order_id, action, attempt=None):
        if attempt is None:
            attempt = self.state(order_id)["transaction_no"] or ""
        with patch.object(services, "simulate_payment", return_value=action):
            return self.member.post(f"/orders/{order_id}/payment",data={"action":"pay",
                "attempt":attempt,"csrf_token":self.token(self.member)})

    def test_cod_and_prepared(self):
        oid = self.create("cash_on_delivery")
        self.prepare(oid,"add")
        self.assertEqual(self.delivery(oid),0)
        self.prepare(oid,"remove")
        self.assertEqual(self.delivery(oid),0)
        self.prepare(oid,"all")
        self.assertEqual(self.delivery(oid),1)
        self.prepare(oid,"remove")
        self.assertEqual(self.query("SELECT prepared_quantity FROM order_detail WHERE order_id=%s",(oid,))["prepared_quantity"],3)
        with self.app.test_request_context():
            from app import auth
            auth.login("store",1,"test")
            check_prepared(oid)
        self.assertEqual(self.delivery(oid),1)

    def test_online_prepared_first(self):
        oid = self.create()
        self.prepare(oid,"all")
        self.assertEqual(self.delivery(oid),0)
        self.pay(oid,"failed")
        self.assertEqual(self.state(oid)["payment_status"],"failed")
        self.pay(oid,"success",attempt="")
        self.assertEqual(self.state(oid)["payment_status"],"failed")
        self.assertIn("重新付款", self.member.get(f"/orders/{oid}/payment").get_data(as_text=True))
        self.pay(oid,"success")
        self.assertEqual(self.state(oid)["payment_status"],"success")
        self.assertEqual(self.delivery(oid),1)

    def test_payment_first_and_reject(self):
        oid = self.create()
        self.pay(oid,"success")
        self.assertEqual(self.delivery(oid),0)
        self.prepare(oid,"all")
        self.assertEqual(self.delivery(oid),1)
        for state in ("pending","failed","success"):
            oid = self.create()
            if state != "pending":
                self.pay(oid,state)
            before = self.state(oid)
            self.store.post(f"/stores/admin/orders/{oid}/reject",data={"csrf_token":self.token(self.store,"store")})
            after = self.state(oid)
            self.assertEqual(after["status"],"cancelled")
            self.assertEqual(after["payment_status"],"cancelled" if state=="pending" else state)
            if state=="success":
                for field in ("payment_id","payment_method","transaction_no","finished_at","payment_created_at","discount_amount","delivery_fee"):
                    self.assertEqual(after[field],before[field])
                self.assertIn("退款待平台處理",self.member.get(f"/orders/{oid}").get_data(as_text=True))
            self.pay(oid,"success")
            self.pay(oid,"retry")
            self.member.post(f"/orders/{oid}/cancel",data={"csrf_token":self.token(self.member)})
            self.assertEqual(self.state(oid)["payment_status"],after["payment_status"])
            self.assertEqual(self.delivery(oid),0)

    def test_cancel_permissions(self):
        oid = self.create()
        self.assertEqual(self.member.post(f"/orders/{oid}/cancel").status_code,400)
        self.member.post(f"/orders/{oid}/cancel",data={"csrf_token":self.token(self.member)})
        self.assertEqual(self.state(oid)["status"],"cancelled")
        other = self.app.test_client()
        other.post("/member/login",data={"email":"lin.chiahao@example.edu","password":"Test1234"})
        self.assertEqual(other.get(f"/orders/{oid}").status_code,404)
        self.assertEqual(self.member.get("/orders/").status_code,200)

    def test_coupon_snapshots_and_concurrent_notifications(self):
        oid = self.create("cash_on_delivery", "FOOD50")
        before = self.state(oid)
        self.assertEqual(before["discount_amount"], 50)
        line = self.query("SELECT * FROM order_detail WHERE order_id=%s", (oid,))
        address = self.query("SELECT address_id,recipient_name FROM member_address WHERE member_id=1 LIMIT 1")
        with self.app.app_context():
            db.execute("UPDATE menu_item SET price=price+1 WHERE item_id=%s", (line["item_id"],))
            db.execute("UPDATE store SET delivery_fee=delivery_fee+1 WHERE store_id=1")
            db.execute("UPDATE member_address SET recipient_name='fixture' WHERE address_id=%s",(address["address_id"],))
        try:
            self.assertEqual(self.state(oid)["recipient_name"],before["recipient_name"])
            self.assertEqual(self.state(oid)["delivery_fee"],before["delivery_fee"])
            self.assertEqual(self.query("SELECT unit_price FROM order_detail WHERE order_id=%s",(oid,))["unit_price"],line["unit_price"])
            self.prepare(oid,"all")
            def notify(_):
                with self.app.test_request_context():
                    from app import auth
                    auth.login("store",1,"fixture")
                    check_prepared(oid)
            with ThreadPoolExecutor(max_workers=4) as pool:
                list(pool.map(notify,range(8)))
            self.assertEqual(self.delivery(oid),1)
        finally:
            with self.app.app_context():
                db.execute("UPDATE menu_item SET price=price-1 WHERE item_id=%s",(line["item_id"],))
                db.execute("UPDATE store SET delivery_fee=delivery_fee-1 WHERE store_id=1")
                db.execute("UPDATE member_address SET recipient_name=%s WHERE address_id=%s",(address["recipient_name"],address["address_id"]))

    def test_coupon_below_minimum_visible_but_disabled(self):
        item = self.query("""SELECT v.item_id FROM v_menu v JOIN store s ON s.store_id=v.store_id
            WHERE v.store_id=1 AND v.item_status='available'
            AND v.price>=s.min_order_amount AND v.price<150 ORDER BY v.item_id LIMIT 1""")["item_id"]
        response = self.member.post("/stores/1/cart", data={
            "csrf_token": self.token(self.member, "store"), "item_id": item,
            "quantity": 1, "note": ""})
        self.assertEqual(response.status_code, 200)
        html = response.get_data(as_text=True)
        for code in ("FOOD50", "LUNCH30", "SPECIAL100"):
            self.assertRegex(html, r'<option value="' + code + r'"[^>]* disabled>')
        self.assertNotIn('value="EXPIRED20"', html)
        self.assertIn("餐點滿 NT$ 150", html)
        before = self.query("SELECT COUNT(*) AS n FROM orders")["n"]
        address = self.query("SELECT address_id FROM member_address WHERE member_id=1 LIMIT 1")["address_id"]
        result = self.member.post("/orders/checkout", data={
            "csrf_token": self.token(self.member), "draft": self.field(response, "draft"),
            "address_id": address, "payment_method": "cash_on_delivery",
            "coupon_code": "LUNCH30", "action": "confirm"})
        self.assertEqual(result.status_code, 200)
        self.assertIn("餐點小計須達", result.get_data(as_text=True))
        self.assertEqual(self.query("SELECT COUNT(*) AS n FROM orders")["n"], before)

    def test_seed_and_review(self):
        for oid in range(1,9):
            owner = self.query("SELECT m.email FROM member m JOIN orders o ON o.member_id=m.member_id WHERE o.order_id=%s",(oid,))
            client = self.app.test_client()
            client.post("/member/login",data={"email":owner["email"],"password":"Test1234"})
            self.assertEqual(client.get(f"/orders/{oid}").status_code,200)
            self.assertEqual(client.get("/reviews/").status_code,200)

    def test_paid_cannot_cancel(self):
        oid = self.create()
        self.pay(oid,"success")
        self.member.post(f"/orders/{oid}/cancel",data={"csrf_token":self.token(self.member)})
        self.assertEqual(self.state(oid)["status"],"confirmed")

    def test_quote_change_and_foreign_address(self):
        item = self.query("SELECT item_id FROM v_menu WHERE store_id=1 AND item_status='available' ORDER BY item_id LIMIT 1")["item_id"]
        response = self.member.post("/stores/1/cart",data={"csrf_token":self.token(self.member,"store"),
                            "item_id":item,"quantity":3,"note":""})
        own = self.query("SELECT address_id FROM member_address WHERE member_id=1 LIMIT 1")["address_id"]
        other = self.query("SELECT address_id FROM member_address WHERE member_id<>1 LIMIT 1")["address_id"]
        before = self.query("SELECT MAX(order_id) AS id FROM orders")["id"]
        form = {"csrf_token":self.token(self.member),"draft":self.field(response,"draft"),
                "address_id":other,"payment_method":"cash_on_delivery","action":"confirm"}
        invalid = self.member.post("/orders/checkout",data=form)
        self.assertIn("請選擇本人的地址",invalid.get_data(as_text=True))
        form.update(address_id=own,draft=self.field(invalid,"draft"))
        with self.app.app_context():
            db.execute("UPDATE menu_item SET price=price+1 WHERE item_id=%s",(item,))
        try:
            changed = self.member.post("/orders/checkout",data=form)
            self.assertIn("結帳資料已變更",changed.get_data(as_text=True))
            self.assertEqual(self.query("SELECT MAX(order_id) AS id FROM orders")["id"],before)
        finally:
            with self.app.app_context():
                db.execute("UPDATE menu_item SET price=price-1 WHERE item_id=%s",(item,))

    def test_no_auto_redispatch(self):
        oid = self.create("cash_on_delivery")
        self.prepare(oid,"all")
        with self.app.app_context():
            db.execute("UPDATE delivery SET status='cancelled',cancelled_at=NOW() WHERE order_id=%s",(oid,))
        with self.app.test_request_context():
            from app import auth
            auth.login("store",1,"fixture")
            check_prepared(oid)
        self.assertEqual(self.delivery(oid),1)
        self.assertEqual(self.query("SELECT status FROM delivery WHERE order_id=%s",(oid,))["status"],"cancelled")


    def test_invalid_begin_order(self):
        from app import auth
        from app.modules.order.routes import begin_order
        cross = self.query("SELECT item_id FROM v_menu WHERE store_id=2 LIMIT 1")["item_id"]
        item = self.query("SELECT item_id FROM v_menu WHERE store_id=1 AND item_status='available' LIMIT 1")["item_id"]
        before = self.query("SELECT MAX(order_id) AS id FROM orders")["id"]
        with self.app.test_request_context():
            auth.login("member",1,"fixture")
            cases = [[], [{"item_id":cross,"quantity":3}], [{"item_id":True,"quantity":3}],
                     [{"item_id":item,"quantity":100}], [{"item_id":item,"quantity":3,"note":"x"*201}]]
            for items in cases:
                self.assertEqual(begin_order(1,items).status_code,302)
        with self.app.app_context():
            db.execute("UPDATE menu_item SET status='sold_out' WHERE item_id=%s",(item,))
        try:
            with self.app.test_request_context():
                auth.login("member",1,"fixture")
                self.assertEqual(begin_order(1,[{"item_id":item,"quantity":3}]).status_code,302)
        finally:
            with self.app.app_context():
                db.execute("UPDATE menu_item SET status='available' WHERE item_id=%s",(item,))
        self.assertEqual(self.query("SELECT MAX(order_id) AS id FROM orders")["id"],before)

    def test_initial_delivery_race(self):
        oid = self.create()
        # Simulate the already committed B preparation before either callback runs.
        with self.app.app_context():
            db.execute("UPDATE order_detail SET prepared_quantity=quantity WHERE order_id=%s",(oid,))
        with self.member.session_transaction() as session:
            member_session = dict(session)
        def pay():
            client = self.app.test_client()
            with client.session_transaction() as session:
                session.update(member_session)
            return client.post(f"/orders/{oid}/payment",data={"action":"pay","attempt":"",
                "csrf_token":member_session["order_csrf_token"]}).status_code
        def notify():
            with self.app.test_request_context():
                from app import auth
                auth.login("store",1,"fixture")
                check_prepared(oid)
        with ThreadPoolExecutor(max_workers=2) as pool:
            payment = pool.submit(pay)
            callback = pool.submit(notify)
            self.assertEqual(payment.result(),302)
            callback.result()
        self.assertEqual(self.state(oid)["payment_status"],"success")
        self.assertEqual(self.delivery(oid),1)


    def test_atomic_insert_rollback(self):
        from unittest.mock import patch
        from pymysql.cursors import DictCursor
        item = self.query("SELECT item_id FROM v_menu WHERE store_id=1 AND item_status='available' ORDER BY item_id LIMIT 1")["item_id"]
        response = self.member.post("/stores/1/cart",data={"csrf_token":self.token(self.member,"store"),
                            "item_id":item,"quantity":3,"note":""})
        addr = self.query("SELECT address_id FROM member_address WHERE member_id=1 LIMIT 1")["address_id"]
        form = {"csrf_token":self.token(self.member),"draft":self.field(response,"draft"),
                "address_id":addr,"payment_method":"cash_on_delivery","action":"confirm"}
        before = self.query("SELECT COUNT(*) AS n FROM orders")["n"]
        original = DictCursor.execute
        def fail_detail(cursor, sql, args=None):
            if sql.startswith("INSERT INTO order_detail"):
                args = list(args)
                args[5] = 0  # Real MySQL CHECK violation after orders INSERT.
            return original(cursor,sql,args)
        with patch.object(DictCursor,"execute",fail_detail):
            response = self.member.post("/orders/checkout",data=form)
        self.assertEqual(response.status_code,302)
        self.assertEqual(self.query("SELECT COUNT(*) AS n FROM orders")["n"],before)

    def test_validation(self):
        for items in ([],[{"item_id":True,"quantity":1}], [{"item_id":1,"quantity":100}],
                      [{"item_id":1,"quantity":50},{"item_id":1,"quantity":50,"note":"x"}]):
            with self.assertRaises(services.OrderError):
                services.normalize_items(items)


if __name__ == "__main__":
    unittest.main()

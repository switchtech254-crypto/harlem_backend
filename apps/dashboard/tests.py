import io
import shutil
import tempfile
from unittest import mock

from django.contrib.auth import get_user_model
from django.core.cache import cache
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.core.management.base import CommandError
from django.test import TestCase, override_settings
from django.utils import timezone
from PIL import Image

from apps.catalog.models import Category, Product, ProductImage, ProductVariant, Review
from apps.contact.models import ContactMessage
from apps.orders.models import Order, OrderItem, Payment, PromoCode
from apps.payments.models import MpesaTransaction

User = get_user_model()


def make_order(status="pending", total=5000, name="Amina Wanjiru", phone="+254712345678", method="collection", **kw):
    o = Order.objects.create(customer_name=name, phone=phone, delivery_method=method, subtotal=total, total=total, **kw)
    OrderItem.objects.create(order=o, product_name="Harlem Court Sneaker", size="42", unit_price=total, quantity=1)
    if status != "pending":
        Order.objects.filter(pk=o.pk).update(status=status)
        o.refresh_from_db()
    return o


class PanelCase(TestCase):
    def setUp(self):
        cache.clear()
        self.staff = User.objects.create_user("grace", password="correct-horse-1", first_name="Grace", is_staff=True)
        self.client.force_login(self.staff)
        self.cat = Category.objects.create(slug="sneakers", name="Sneakers")


class AccessTests(TestCase):
    def setUp(self):
        cache.clear()

    def test_anonymous_is_sent_to_the_login_page(self):
        for url in ("/manage/", "/manage/orders/", "/manage/products/", "/manage/payments/", "/manage/orders/1/"):
            r = self.client.get(url)
            self.assertEqual(r.status_code, 302, url)
            self.assertIn("/manage/login/", r["Location"])

    def test_logged_in_non_staff_is_refused(self):
        User.objects.create_user("cust", password="pw-pw-pw-123")
        self.client.login(username="cust", password="pw-pw-pw-123")
        self.assertEqual(self.client.get("/manage/").status_code, 403)

    def test_staff_can_log_in_and_see_home(self):
        User.objects.create_user("grace", password="correct-horse-1", is_staff=True)
        r = self.client.post("/manage/login/", {"username": "grace", "password": "correct-horse-1"})
        self.assertRedirects(r, "/manage/", fetch_redirect_response=False)
        self.assertEqual(self.client.get("/manage/").status_code, 200)

    def test_wrong_password_and_lockout_after_repeated_failures(self):
        User.objects.create_user("grace", password="correct-horse-1", is_staff=True)
        for _ in range(8):
            r = self.client.post("/manage/login/", {"username": "grace", "password": "nope"})
            self.assertContains(r, "Wrong username or password")
        r = self.client.post("/manage/login/", {"username": "grace", "password": "correct-horse-1"})
        self.assertContains(r, "Too many wrong attempts")  # even the right password is refused during lockout

    def test_unknown_panel_paths_go_home(self):
        User.objects.create_user("grace", password="x-x-x-x-123", is_staff=True)
        self.client.login(username="grace", password="x-x-x-x-123")
        self.assertRedirects(self.client.get("/manage/nothing-here/"), "/manage/", fetch_redirect_response=False)

    def test_actions_refuse_get(self):
        User.objects.create_user("grace", password="x-x-x-x-123", is_staff=True)
        self.client.login(username="grace", password="x-x-x-x-123")
        o = make_order()
        self.assertEqual(self.client.get(f"/manage/orders/{o.pk}/status/").status_code, 405)


class HomeTests(PanelCase):
    def test_home_shows_todays_money_and_what_needs_attention(self):
        o = make_order()
        o.payments.create(method="mpesa", amount=3500, reference="ABC")
        make_order(name="Other", phone="+254722000111")
        ContactMessage.objects.create(name="Joy", phone="0711", message="hi")
        r = self.client.get("/manage/")
        self.assertContains(r, "KSh 3,500")
        self.assertContains(r, "new orders waiting to be confirmed")
        self.assertContains(r, "customer message to reply to")
        self.assertContains(r, "Good ")

    def test_counts_json_for_the_live_badges(self):
        make_order()
        r = self.client.get("/manage/counts/")
        self.assertEqual(r.json()["new_orders"], 1)

    def test_only_menu_links_are_live_badge_targets(self):
        make_order()
        html = self.client.get("/manage/").content.decode()
        self.assertGreaterEqual(html.count('data-badge="orders"'), 2)  # sidebar + phone tab bar
        body = html.split('class="content"')[1].split('class="tabbar"')[0]  # the page itself, without menus
        self.assertNotIn("data-badge", body)

    def test_empty_home_says_all_caught_up(self):
        self.assertContains(self.client.get("/manage/"), "all caught up")


class OrderTests(PanelCase):
    def test_tabs_and_search(self):
        make_order(name="Newbie")
        make_order(status="confirmed", name="Midway", phone="+254733000222")
        make_order(status="completed", name="Finished", phone="+254744000333")
        self.assertContains(self.client.get("/manage/orders/?tab=new"), "Newbie")
        self.assertNotContains(self.client.get("/manage/orders/?tab=new"), "Midway")
        self.assertContains(self.client.get("/manage/orders/?tab=active"), "Midway")
        self.assertContains(self.client.get("/manage/orders/?tab=done"), "Finished")
        r = self.client.get("/manage/orders/?q=0744")  # search ignores tabs and matches phone fragments
        self.assertContains(r, "Finished")
        self.assertNotContains(r, "Newbie")

    def test_customer_input_is_escaped(self):
        make_order(name="<script>alert(1)</script>")
        r = self.client.get("/manage/orders/")
        self.assertNotContains(r, "<script>alert(1)</script>")
        self.assertContains(r, "&lt;script&gt;")

    def test_order_page_has_contact_buttons_and_next_step(self):
        o = make_order(email="amina@example.com", delivery_address="Kilimani")
        r = self.client.get(f"/manage/orders/{o.pk}/")
        self.assertContains(r, "Confirm this order")
        self.assertContains(r, "tel:+254712345678")
        self.assertContains(r, "https://wa.me/254712345678?text=Hello")
        self.assertContains(r, "mailto:amina@example.com")

    def test_walk_an_order_through_every_step_by_the_buttons(self):
        o = make_order()
        for action, expect in [("confirm", "confirmed"), ("prepare", "processing"), ("ready", "ready"), ("complete", "completed")]:
            r = self.client.post(f"/manage/orders/{o.pk}/status/", {"action": action}, follow=True)
            o.refresh_from_db()
            self.assertEqual(o.status, expect)
            self.assertContains(r, "Done. Order")
        self.assertEqual(o.history.count(), 4)  # pending, then 4 changes... history shows who did it
        self.assertEqual(o.history.last().changed_by, self.staff)

    def test_wrong_step_is_refused_politely(self):
        o = make_order()
        r = self.client.post(f"/manage/orders/{o.pk}/status/", {"action": "complete"}, follow=True)
        o.refresh_from_db()
        self.assertEqual(o.status, "pending")
        self.assertContains(r, "Cannot move an order")
        r = self.client.post(f"/manage/orders/{o.pk}/status/", {"action": "explode"}, follow=True)
        self.assertContains(r, "isn&#x27;t available")

    def test_cancelling_puts_stock_back(self):
        p = Product.objects.create(slug="court", name="Court", category=self.cat, price=5000)
        v = ProductVariant.objects.create(product=p, size="42", stock=5)
        from apps.orders.services import create_order
        order = create_order(customer={"customer_name": "A", "phone": "+254712345678", "delivery_method": "collection"},
                             items=[{"id": "court", "size": "42", "qty": 2}])
        v.refresh_from_db()
        self.assertEqual(v.stock, 3)
        self.client.post(f"/manage/orders/{order.pk}/status/", {"action": "cancel"})
        v.refresh_from_db()
        order.refresh_from_db()
        self.assertEqual((order.status, v.stock), ("cancelled", 5))

    def test_cancel_confirmation_warns_about_refunds_when_already_paid(self):
        o = make_order()
        o.payments.create(method="mpesa", amount=2000)
        self.assertContains(self.client.get(f"/manage/orders/{o.pk}/"), "remember to refund them")

    def test_recording_payments_updates_status_and_confirms_a_paid_order(self):
        o = make_order(total=5000)
        r = self.client.post(f"/manage/orders/{o.pk}/payment/", {"method": "cash", "amount": 2000}, follow=True)
        o.refresh_from_db()
        self.assertEqual((o.payment_status, o.status), ("partial", "pending"))
        self.assertContains(r, "KSh 3,000 is still owed")
        self.client.post(f"/manage/orders/{o.pk}/payment/", {"method": "mpesa", "amount": 3000, "reference": "QWE123"})
        o.refresh_from_db()
        self.assertEqual((o.payment_status, o.status), ("paid", "confirmed"))  # fully paid -> confirmed automatically
        self.assertTrue(o.payments.filter(reference="QWE123").exists())

    def test_cannot_record_more_than_is_owed(self):
        o = make_order(total=1000)
        r = self.client.post(f"/manage/orders/{o.pk}/payment/", {"method": "cash", "amount": 5000}, follow=True)
        self.assertContains(r, "more than the KSh 1,000")
        self.assertEqual(o.payments.count(), 0)

    @override_settings(MPESA_ENABLED=False)
    def test_mpesa_request_when_not_set_up_gives_a_clear_message(self):
        o = make_order()
        r = self.client.post(f"/manage/orders/{o.pk}/mpesa/", {}, follow=True)
        self.assertContains(r, "M-Pesa payments are not available")

    def test_mpesa_request_success_message(self):
        o = make_order()
        txn = mock.Mock(amount=5000, phone="+254712345678")
        with mock.patch("apps.dashboard.views_orders.initiate_mpesa_payment", return_value=(txn, False)) as m:
            r = self.client.post(f"/manage/orders/{o.pk}/mpesa/", {"pay_phone": "0722 000 111"}, follow=True)
        self.assertContains(r, "M-Pesa request for KSh 5,000 sent to +254712345678")
        self.assertEqual(m.call_args.kwargs["pay_phone"], "+254722000111")

    def test_private_note_is_saved(self):
        o = make_order()
        self.client.post(f"/manage/orders/{o.pk}/note/", {"internal_notes": "Customer wants a gift bag"})
        o.refresh_from_db()
        self.assertEqual(o.internal_notes, "Customer wants a gift bag")
        self.assertContains(self.client.get(f"/manage/orders/{o.pk}/"), "Customer wants a gift bag")

    def test_pending_mpesa_request_shows_waiting_and_auto_refreshes(self):
        o = make_order()
        MpesaTransaction.objects.create(order=o, phone="+254712345678", amount=5000, checkout_request_id="ws_1")
        r = self.client.get(f"/manage/orders/{o.pk}/")
        self.assertContains(r, "waiting for the customer to enter their PIN")
        self.assertContains(r, 'data-autorefresh="8"')

    def test_packing_slip_prints(self):
        o = make_order()
        r = self.client.get(f"/manage/orders/{o.pk}/print/")
        self.assertContains(r, "Packing slip")
        self.assertContains(r, o.reference)


def big_photo(w=3000, h=2000, fmt="JPEG"):
    buf = io.BytesIO()
    Image.new("RGB", (w, h), (200, 80, 80)).save(buf, fmt)
    return SimpleUploadedFile("IMG_2041.jpg", buf.getvalue(), content_type="image/jpeg")


def product_post(sizes=(("S", 3), ("M", 5)), **over):
    data = {"name": "Slim Jeans", "category": "", "description": "Dark denim.", "price": "2900", "sale_price": "",
            "is_active": "on", "track_inventory": "on",
            "sizes-TOTAL_FORMS": "4", "sizes-INITIAL_FORMS": "0", "sizes-MIN_NUM_FORMS": "0", "sizes-MAX_NUM_FORMS": "1000",
            "photos-TOTAL_FORMS": "3", "photos-INITIAL_FORMS": "0", "photos-MIN_NUM_FORMS": "0", "photos-MAX_NUM_FORMS": "1000"}
    for i in range(4):
        size, stock = sizes[i] if i < len(sizes) else ("", 0)
        data[f"sizes-{i}-size"], data[f"sizes-{i}-stock"] = size, stock
    data.update(over)
    return data


@override_settings()
class ProductTests(PanelCase):
    def setUp(self):
        super().setUp()
        self.tmp = tempfile.mkdtemp()
        self.addCleanup(shutil.rmtree, self.tmp, ignore_errors=True)
        self.override = override_settings(MEDIA_ROOT=self.tmp)
        self.override.enable()
        self.addCleanup(self.override.disable)

    def post_new(self, **over):
        data = product_post(category=self.cat.pk, **over)
        return self.client.post("/manage/products/new/", data, follow=True)

    def test_add_a_product_with_sizes_and_a_phone_photo(self):
        data = product_post(category=self.cat.pk)
        data["photos-0-image"] = big_photo()
        r = self.client.post("/manage/products/new/", data, follow=True)
        self.assertContains(r, "is now in your shop")
        p = Product.objects.get(name="Slim Jeans")
        self.assertEqual(p.slug, "slim-jeans")
        self.assertEqual([(v.size, v.stock) for v in p.variants.all()], [("S", 3), ("M", 5)])
        img = p.images.get()
        self.assertEqual(img.alt_text, "Slim Jeans")
        with Image.open(img.image.path) as saved:
            self.assertLessEqual(max(saved.size), 2000)  # 3000x2000 phone photo was shrunk automatically

    def test_unsized_product_uses_one_blank_size_row(self):
        self.post_new(name="Football", **{"sizes-0-size": "", "sizes-0-stock": "12", "sizes-1-size": "", "sizes-1-stock": "0"})
        p = Product.objects.get(name="Football")
        self.assertEqual([(v.size, v.stock) for v in p.variants.all()], [("", 12)])

    def test_mixing_blank_and_named_sizes_is_explained(self):
        r = self.post_new(**{"sizes-1-size": "", "sizes-1-stock": "4"})
        self.assertContains(r, "every row needs a size")
        self.assertFalse(Product.objects.exists())

    def test_same_name_gets_a_unique_web_address(self):
        self.post_new()
        self.post_new()
        self.assertEqual(sorted(Product.objects.values_list("slug", flat=True)), ["slim-jeans", "slim-jeans-2"])

    def test_sale_price_must_be_lower(self):
        r = self.post_new(sale_price="3000")
        self.assertContains(r, "Sale price must be lower")
        self.assertFalse(Product.objects.exists())

    def test_not_a_picture_is_rejected_kindly(self):
        data = product_post(category=self.cat.pk)
        data["photos-0-image"] = SimpleUploadedFile("notes.txt", b"hello", content_type="text/plain")
        r = self.client.post("/manage/products/new/", data, follow=True)
        self.assertContains(r, "doesn&#x27;t look like a picture")
        self.assertFalse(Product.objects.exists())

    def test_edit_price_stock_and_remove_a_size(self):
        p = Product.objects.create(slug="jeans", name="Jeans", category=self.cat, price=2900)
        s = ProductVariant.objects.create(product=p, size="S", stock=3, sort_order=0)
        m = ProductVariant.objects.create(product=p, size="M", stock=5, sort_order=1)
        data = product_post(name="Jeans", category=self.cat.pk, price="3200", sale_price="2800")
        data.update({"sizes-TOTAL_FORMS": "2", "sizes-INITIAL_FORMS": "2",
                     "sizes-0-id": s.pk, "sizes-0-size": "S", "sizes-0-stock": "9",
                     "sizes-1-id": m.pk, "sizes-1-size": "M", "sizes-1-stock": "5", "sizes-1-DELETE": "on"})
        r = self.client.post(f"/manage/products/{p.pk}/", data, follow=True)
        self.assertContains(r, "Saved")
        p.refresh_from_db()
        self.assertEqual((p.price, p.sale_price, p.slug), (3200, 2800, "jeans"))  # web address never changes
        self.assertEqual([(v.size, v.stock) for v in p.variants.all()], [("S", 9)])

    def test_show_hide_switch(self):
        p = Product.objects.create(slug="x", name="X", category=self.cat, price=100)
        self.client.post(f"/manage/products/{p.pk}/toggle/")
        p.refresh_from_db()
        self.assertFalse(p.is_active)
        self.assertContains(self.client.get("/manage/products/?show=hidden"), "X")
        self.assertNotContains(self.client.get("/manage/products/?show=low"), ">X<")

    def test_list_search_and_low_stock_filter(self):
        a = Product.objects.create(slug="a", name="Alpha Boots", category=self.cat, price=100)
        b = Product.objects.create(slug="b", name="Beta Socks", category=self.cat, price=100)
        ProductVariant.objects.create(product=a, size="42", stock=1)
        ProductVariant.objects.create(product=b, size="L", stock=50)
        self.assertContains(self.client.get("/manage/products/?q=alpha"), "Alpha Boots")
        self.assertNotContains(self.client.get("/manage/products/?q=alpha"), "Beta Socks")
        low = self.client.get("/manage/products/?show=low")
        self.assertContains(low, "Alpha Boots")
        self.assertNotContains(low, "Beta Socks")


class MoneyMessagesReviewsDiscountsTests(PanelCase):
    def test_payments_totals_and_mpesa_attempts(self):
        o = make_order()
        o.payments.create(method="mpesa", amount=1500, reference="R1")
        o.payments.create(method="cash", amount=2500)
        r = self.client.get("/manage/payments/?period=today")
        self.assertContains(r, "KSh 4,000")
        t = MpesaTransaction.objects.create(order=o, phone="+254712345678", amount=1500, status="success", needs_review=True,
                                            checkout_request_id="ws_9", mpesa_receipt="R1")
        self.assertContains(self.client.get("/manage/payments/?tab=attempts&filter=check"), "Needs a check")
        self.client.post(f"/manage/payments/{t.pk}/checked/")
        t.refresh_from_db()
        self.assertFalse(t.needs_review)

    def test_messages_can_be_answered_and_reopened(self):
        m = ContactMessage.objects.create(name="Joy", phone="0711222333", email="joy@example.com", message="Do you have size 44?")
        r = self.client.get("/manage/messages/")
        self.assertContains(r, "Do you have size 44?")
        self.assertContains(r, "mailto:joy@example.com")
        self.client.post(f"/manage/messages/{m.pk}/done/")
        m.refresh_from_db()
        self.assertEqual(m.status, "resolved")
        self.assertNotContains(self.client.get("/manage/messages/?tab=new"), "Do you have size 44?")
        self.client.post(f"/manage/messages/{m.pk}/reopen/")
        m.refresh_from_db()
        self.assertEqual(m.status, "new")

    def test_reviews_approve_hide_delete(self):
        p = Product.objects.create(slug="x", name="X", category=self.cat, price=100)
        r = Review.objects.create(product=p, name="Sam", rating=4, comment="Nice")
        self.assertContains(self.client.get("/manage/reviews/"), "Nice")
        self.client.post(f"/manage/reviews/{r.pk}/approve/")
        r.refresh_from_db()
        self.assertTrue(r.is_approved)
        self.client.post(f"/manage/reviews/{r.pk}/hide/")
        r.refresh_from_db()
        self.assertFalse(r.is_approved)
        self.client.post(f"/manage/reviews/{r.pk}/delete/")
        self.assertFalse(Review.objects.exists())

    def test_discount_codes_create_validate_toggle(self):
        ok = {"code": "welcome10", "discount_type": "percent", "value": 10, "min_order_amount": 0, "is_active": "on"}
        r = self.client.post("/manage/discounts/new/", ok, follow=True)
        self.assertContains(r, "WELCOME10")
        promo = PromoCode.objects.get()
        self.assertEqual(promo.code, "WELCOME10")
        self.assertContains(self.client.post("/manage/discounts/new/", ok), "already have a code")
        self.assertContains(self.client.post("/manage/discounts/new/", {**ok, "code": "ab c"}), "no spaces")
        self.assertContains(self.client.post("/manage/discounts/new/", {**ok, "code": "BIG", "value": 150}), "between 1 and 100")
        self.client.post(f"/manage/discounts/{promo.pk}/toggle/")
        promo.refresh_from_db()
        self.assertFalse(promo.is_active)

    def test_change_password_inside_the_panel(self):
        r = self.client.post("/manage/password/", {"old_password": "correct-horse-1", "new_password1": "A-brand-new-pass-77", "new_password2": "A-brand-new-pass-77"}, follow=True)
        self.assertContains(r, "Your password was changed")
        self.staff.refresh_from_db()
        self.assertTrue(self.staff.check_password("A-brand-new-pass-77"))

    def test_help_page(self):
        self.assertContains(self.client.get("/manage/help/"), "How to use your shop panel")


class CreateShopManagerCommandTests(TestCase):
    def test_creates_a_limited_staff_account_and_shows_the_password_once(self):
        out = io.StringIO()
        call_command("create_shop_manager", username="grace", first_name="Grace", stdout=out)
        u = User.objects.get(username="grace")
        self.assertTrue(u.is_staff)
        self.assertFalse(u.is_superuser)
        self.assertTrue(u.groups.filter(name="Store Manager").exists())
        pw = [l for l in out.getvalue().splitlines() if "Password:" in l][0].split("Password:")[1].strip()
        self.assertTrue(u.check_password(pw))
        self.assertGreaterEqual(len(pw), 10)

    def test_duplicate_needs_reset_flag(self):
        call_command("create_shop_manager", username="grace", stdout=io.StringIO())
        with self.assertRaises(CommandError):
            call_command("create_shop_manager", username="grace", stdout=io.StringIO())
        out = io.StringIO()
        call_command("create_shop_manager", username="grace", reset=True, password="Temp-pass-12345", stdout=out)
        self.assertTrue(User.objects.get(username="grace").check_password("Temp-pass-12345"))

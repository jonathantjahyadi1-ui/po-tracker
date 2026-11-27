from concurrent.futures import ThreadPoolExecutor
from datetime import date, datetime, timedelta
from datetime import timezone as dt_timezone
from decimal import Decimal
from io import StringIO
from pathlib import Path
from tempfile import TemporaryDirectory
from threading import Barrier
from unittest.mock import patch
from uuid import uuid4

from django.core.exceptions import PermissionDenied, ValidationError
from django.core.files.uploadedfile import SimpleUploadedFile
from django.core.management import call_command
from django.db import (
    DatabaseError,
    IntegrityError,
    OperationalError,
    close_old_connections,
    connection,
    transaction,
)
from django.test import TestCase, TransactionTestCase, override_settings
from django.urls import reverse
from django.utils import timezone

from .cmt_services import (
    available_receipts,
    bill_preview,
    cancel_bill,
    cancel_receipt,
    create_bill,
    receipt_preview,
    record_cmt_payment,
    save_rate,
    save_receipt,
    today_wib,
)
from .models import CmtBill, CmtBillItem, CmtPayment, CmtRate, CmtReceipt, Log, Master, User


def proof():
    return SimpleUploadedFile('bukti.pdf', b'%PDF-1.4\nCMT proof', content_type='application/pdf')


class CmtFixtures:
    def setUp(self):
        super().setUp()
        self.buyer = User.objects.create_user('cmt-buyer', role='purchasing')
        self.director = User.objects.create_user('cmt-director', role='direktur')
        self.admin = User.objects.create_user('cmt-admin', role='admin')
        self.accounting = User.objects.create_user('cmt-accounting', role='accounting')
        self.product = Master.objects.create(kind='product', name='Kemeja')
        self.cmt = Master.objects.create(kind='cmt', name='CMT Satu')
        self.other_cmt = Master.objects.create(kind='cmt', name='CMT Dua')
        self.today = today_wib()
        self.old = self.today - timedelta(days=10)
        self.rate = save_rate(self.rate_data(), self.buyer)

    def rate_data(self, **changes):
        return dict(
            product=self.product, cmt=self.cmt, effective_from=self.old, price='28.500', **changes
        )

    def receipt_data(self, **changes):
        return {
            'product': self.product,
            'cmt': self.cmt,
            'date': self.today,
            'quantity': 240,
            'request_id': uuid4().hex,
            **changes,
        }

    def receive(self, **changes):
        data = self.receipt_data(**changes)
        token = receipt_preview(data, self.buyer)['token']
        return save_receipt(data, token, self.buyer)

    def bill_data(self, **changes):
        return {
            'cmt': self.cmt,
            'date_from': self.old,
            'date_to': self.today,
            'note': '',
            'request_id': uuid4().hex,
            **changes,
        }

    def bill(self, **changes):
        data = self.bill_data(**changes)
        return create_bill(data, bill_preview(data, self.buyer)['token'], self.buyer)

    def pay_data(self, **changes):
        return {'date': self.today, 'proof': proof(), 'request_id': uuid4().hex, **changes}

    def form_data(self, data):
        return {
            key: value.pk if isinstance(value, Master) else value for key, value in data.items()
        }


@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class CmtPaymentTests(CmtFixtures, TestCase):
    def test_rate_effective_dates_and_example_total(self):
        save_rate(dict(self.rate_data(), effective_from=self.today, price='30.000'), self.buyer)
        old = self.receive(date=self.old)
        new = self.receive()
        self.assertEqual((old.price, old.total), (Decimal('28500'), Decimal('6840000')))
        self.assertEqual((new.price, new.total), (Decimal('30000'), Decimal('7200000')))
        data = self.receipt_data(date=self.old - timedelta(days=1))
        with self.assertRaisesMessage(ValidationError, 'Kemeja, CMT CMT Satu'):
            receipt_preview(data, self.buyer)
        with self.assertRaises(ValidationError):
            receipt_preview(self.receipt_data(cmt=self.other_cmt), self.buyer)

    def test_rate_unique_positive_and_active_masters(self):
        for change in ({}, {'price': '0'}, {'price': '-1'}, {'product': self.cmt}):
            with self.subTest(change=change), self.assertRaises(ValidationError):
                save_rate(dict(self.rate_data(), **change), self.buyer)
        self.product.active = False
        self.product.save()
        with self.assertRaises(ValidationError):
            receipt_preview(self.receipt_data(), self.buyer)
        self.assertEqual(CmtRate.objects.count(), 1)

    def test_qty_only_edit_preserves_price_and_basis_changes_reprice(self):
        row = self.receive(date=self.old)
        save_rate(dict(self.rate_data(), price='30.000'), self.buyer, self.rate)
        data = self.receipt_data(date=self.old, quantity=200)
        row = save_receipt(data, receipt_preview(data, self.buyer, row)['token'], self.buyer, row)
        self.assertEqual((row.price, row.total), (Decimal('28500'), Decimal('5700000')))
        data = self.receipt_data(quantity=200)
        row = save_receipt(data, receipt_preview(data, self.buyer, row)['token'], self.buyer, row)
        self.assertEqual((row.price, row.total), (Decimal('30000'), Decimal('6000000')))
        self.assertEqual(Log.objects.filter(aksi='ubah penerimaan CMT').count(), 2)

    def test_rate_changed_after_preview_requires_review(self):
        data = self.receipt_data()
        token = receipt_preview(data, self.buyer)['token']
        save_rate(dict(self.rate_data(), price='29.000'), self.buyer, self.rate)
        with self.assertRaisesMessage(ValidationError, 'Tarif atau penerimaan berubah'):
            save_receipt(data, token, self.buyer)
        self.assertFalse(CmtReceipt.objects.exists())
        row = save_receipt(data, receipt_preview(data, self.buyer)['token'], self.buyer)
        self.assertEqual(row.price, Decimal('29000'))

    def test_receipt_duplicate_and_preview_tampering(self):
        data = self.receipt_data()
        token = receipt_preview(data, self.buyer)['token']
        row = save_receipt(data, token, self.buyer)
        self.assertEqual(save_receipt(data, token, self.buyer).pk, row.pk)
        for changed, invalid_token in (
            (dict(data, quantity=1), token),
            (data, None),
            (data, token + 'x'),
        ):
            with self.subTest(changed=changed), self.assertRaises(ValidationError):
                save_receipt(changed, invalid_token, self.buyer)
        self.assertEqual(CmtReceipt.objects.count(), 1)
        self.assertEqual(Log.objects.filter(aksi='buat penerimaan CMT').count(), 1)

    def test_invalid_qty_date_and_money_overflow(self):
        invalid = [{'quantity': qty} for qty in (0, -1, 1.5, True, '240', 2147483648)]
        invalid += [
            {'date': value}
            for value in (None, '2026-11-01', timezone.now(), self.today + timedelta(days=1))
        ]
        for change in invalid:
            with self.subTest(change=change), self.assertRaises(ValidationError):
                receipt_preview(self.receipt_data(**change), self.buyer)
        with self.assertRaises(ValidationError):
            save_rate(dict(self.rate_data(), price='99999999999999,99'), self.buyer, self.rate)
        save_rate(dict(self.rate_data(), price='999999999999,99'), self.buyer, self.rate)
        with self.assertRaises(ValidationError):
            receipt_preview(self.receipt_data(quantity=2), self.buyer)

    def test_wib_date_boundary_independent_of_active_timezone(self):
        moment = datetime(2026, 11, 25, 17, 10, tzinfo=dt_timezone.utc)
        with (
            timezone.override('America/Los_Angeles'),
            patch('django.utils.timezone.now', return_value=moment),
        ):
            self.assertEqual(today_wib(), date(2026, 11, 26))

    def test_fractional_rupiah_totals(self):
        save_rate(dict(self.rate_data(), price='0,10'), self.buyer, self.rate)
        row = self.receive(quantity=3)
        self.assertEqual(row.total, Decimal('0.30'))
        bill = self.bill()
        self.assertEqual(bill.total, Decimal('0.30'))

    def test_large_valid_amount_keeps_cents_in_history(self):
        save_rate(dict(self.rate_data(), price='999999999999,99'), self.buyer, self.rate)
        self.receive(quantity=1)
        main = self.bill()
        self.receive(quantity=1)
        self.bill()
        self.client.force_login(self.accounting)
        response = self.client.get(reverse('cmt_history'))
        self.assertEqual(response.context['totals']['total'], Decimal('1999999999999.98'))
        main.refresh_from_db()
        self.assertEqual(main.total, Decimal('999999999999.99'))

    def test_reset_trial_data_preserves_rates_and_removes_supplements(self):
        self.receive()
        self.bill()
        self.receive(quantity=1)
        bill = self.bill()
        record_cmt_payment(bill, self.pay_data(), self.director)
        with TemporaryDirectory() as directory:
            backup = Path(directory) / 'cmt-reset.json'
            call_command('reset_trial_data', apply=True, backup=backup, stdout=StringIO())
            self.assertTrue(backup.exists())
        self.assertFalse(CmtBill.objects.exists())
        self.assertFalse(CmtReceipt.objects.exists())
        self.assertFalse(CmtPayment.objects.exists())
        self.assertEqual(CmtRate.objects.count(), 1)
        self.assertTrue(User.objects.filter(pk=self.buyer.pk).exists())

    def test_bill_snapshots_additional_receipts_and_idempotency(self):
        first = self.receive()
        data = self.bill_data()
        preview = bill_preview(data, self.buyer)
        bill = create_bill(data, preview['token'], self.buyer)
        self.assertEqual(create_bill(data, preview['token'], self.buyer).pk, bill.pk)
        self.assertEqual((bill.quantity, bill.total), (240, Decimal('6840000')))
        self.assertFalse(available_receipts().exists())
        save_rate(dict(self.rate_data(), price='29.000'), self.buyer, self.rate)
        second = self.receive(quantity=10)
        additional = self.bill()
        self.assertEqual(additional.parent_id, bill.pk)
        self.assertEqual(list(additional.items.values_list('receipt_id', flat=True)), [second.pk])
        first.refresh_from_db()
        self.assertEqual(
            (first.price, bill.items.get().price), (Decimal('28500'), Decimal('28500'))
        )
        self.assertEqual(CmtBillItem.objects.filter(active=True).count(), 2)
        self.assertEqual(Log.objects.filter(aksi='buat tagihan CMT').count(), 2)

    def test_stale_bill_preview_for_changed_added_and_claimed_receipts(self):
        row = self.receive()
        data = self.bill_data()
        preview = bill_preview(data, self.buyer)
        update = self.receipt_data(quantity=100)
        save_receipt(update, receipt_preview(update, self.buyer, row)['token'], self.buyer, row)
        with self.assertRaises(ValidationError):
            create_bill(data, preview['token'], self.buyer)
        preview = bill_preview(data, self.buyer)
        self.receive(quantity=5)
        with self.assertRaises(ValidationError):
            create_bill(data, preview['token'], self.buyer)
        preview = bill_preview(data, self.buyer)
        self.bill(date_from=self.today, date_to=self.today)
        with self.assertRaises(ValidationError):
            create_bill(data, preview['token'], self.buyer)
        self.assertEqual(CmtBill.objects.count(), 1)

    def test_empty_and_reversed_period_and_changed_parent(self):
        for data in (self.bill_data(), self.bill_data(date_from=self.today + timedelta(days=1))):
            with self.assertRaises(ValidationError):
                bill_preview(data, self.buyer)
        self.receive()
        main = self.bill()
        self.receive(quantity=1)
        data = self.bill_data()
        token = bill_preview(data, self.buyer)['token']
        cancel_bill(main, 'Perbaiki', self.buyer)
        with self.assertRaises(ValidationError):
            create_bill(data, token, self.buyer)

    def test_receipt_lock_and_cancellation_keep_bill_original_detail(self):
        row = self.receive()
        bill = self.bill()
        data = self.receipt_data(quantity=1)
        with self.assertRaises(ValidationError):
            receipt_preview(data, self.buyer, row)
        with self.assertRaises(ValidationError):
            cancel_receipt(row, 'Salah', self.buyer)
        cancel_bill(bill, 'Salah qty', self.buyer)
        cancel_bill(bill, 'Salah qty', self.buyer)
        self.assertEqual(available_receipts().count(), 1)
        save_receipt(data, receipt_preview(data, self.buyer, row)['token'], self.buyer, row)
        self.assertEqual(bill.items.get().quantity, 240)
        new_bill = self.bill()
        self.assertEqual(new_bill.quantity, 1)
        self.assertIsNone(new_bill.parent_id)
        self.assertEqual(Log.objects.filter(aksi='batalkan tagihan CMT').count(), 1)

    def test_receipt_cancellation_requires_reason_and_blocks_rebilling(self):
        row = self.receive()
        with self.assertRaises(ValidationError):
            cancel_receipt(row, '', self.buyer)
        cancel_receipt(row, 'Input keliru', self.buyer)
        cancel_receipt(row, 'Input keliru', self.buyer)
        self.assertFalse(available_receipts().exists())
        self.assertEqual(CmtReceipt.objects.get(pk=row.pk).cancellation_reason, 'Input keliru')
        self.assertEqual(Log.objects.filter(aksi='batalkan penerimaan CMT').count(), 1)

    def test_payment_full_once_proof_and_audit(self):
        self.receive()
        bill = self.bill()
        data = self.pay_data()
        payment = record_cmt_payment(bill, data, self.director)
        self.assertEqual(
            record_cmt_payment(bill, dict(data, proof=proof()), self.director).pk, payment.pk
        )
        bill.refresh_from_db()
        self.assertEqual((bill.status, payment.amount), ('paid', bill.total))
        self.assertTrue(
            bytes(CmtPayment.objects.get(pk=payment.pk).proof_content).startswith(b'%PDF-')
        )
        self.assertEqual(payment.recorded_by, self.director)
        with self.assertRaises(ValidationError):
            record_cmt_payment(bill, self.pay_data(), self.director)
        with self.assertRaises(ValidationError):
            cancel_bill(bill, 'Keliru', self.buyer)
        self.assertEqual(CmtPayment.objects.count(), 1)
        self.assertEqual(Log.objects.filter(aksi='pelunasan tagihan CMT').count(), 1)

    def test_invalid_or_failed_proof_and_future_date_do_not_settle(self):
        self.receive()
        bill = self.bill()
        for changes in (
            {'proof': None},
            {'date': self.today + timedelta(days=1)},
            {'proof': SimpleUploadedFile('x.pdf', b'fake')},
            {'proof': SimpleUploadedFile('x.pdf', b'%PDF-' + b'x' * (5 * 1024 * 1024))},
        ):
            with self.subTest(changes=changes.keys()), self.assertRaises(ValidationError):
                record_cmt_payment(bill, self.pay_data(**changes), self.director)
        with patch(
            'tracking.cmt_services.CmtPayment.objects.create',
            side_effect=DatabaseError('write failed'),
        ):
            with self.assertRaises(DatabaseError):
                record_cmt_payment(bill, self.pay_data(), self.director)
        with patch('tracking.cmt_services.log', side_effect=DatabaseError('audit failed')):
            with self.assertRaises(DatabaseError):
                record_cmt_payment(bill, self.pay_data(), self.director)
        bill.refresh_from_db()
        self.assertEqual(bill.status, 'unpaid')
        self.assertFalse(CmtPayment.objects.exists())

    def test_cancelled_bill_cannot_be_paid(self):
        self.receive()
        bill = self.bill()
        cancel_bill(bill, 'Batalkan', self.buyer)
        with self.assertRaises(ValidationError):
            record_cmt_payment(bill, self.pay_data(), self.director)

    def test_service_permissions_and_inactive_director(self):
        self.receive()
        bill = self.bill()
        for user in (self.buyer, self.admin, self.accounting):
            with self.subTest(user=user.role), self.assertRaises(PermissionDenied):
                record_cmt_payment(bill, self.pay_data(), user)
        for user in (self.director, self.admin, self.accounting):
            with self.assertRaises(PermissionDenied):
                cancel_bill(bill, 'Alasan', user)
            with self.assertRaises(PermissionDenied):
                receipt_preview(self.receipt_data(), user)
            with self.assertRaises(PermissionDenied):
                save_rate(self.rate_data(), user)
        self.director.is_active = False
        with self.assertRaises(PermissionDenied):
            record_cmt_payment(bill, self.pay_data(), self.director)

    def test_database_enforces_single_claim_main_bill_and_payment(self):
        row = self.receive()
        bill = self.bill()
        item = bill.items.get()
        with self.assertRaises(IntegrityError), transaction.atomic():
            CmtBillItem.objects.create(
                bill=bill,
                receipt=row,
                date=item.date,
                product_name=item.product_name,
                quantity=item.quantity,
                price=item.price,
                total=item.total,
            )
        fields = dict(
            cmt=bill.cmt,
            cmt_name=bill.cmt_name,
            date_from=bill.date_from,
            date_to=bill.date_to,
            quantity=1,
            total=1,
            recorded_by=self.buyer,
            request_id=uuid4().hex,
            fingerprint='x',
            number='DUPLICATE',
        )
        with self.assertRaises(IntegrityError), transaction.atomic():
            CmtBill.objects.create(**fields)
        payment = record_cmt_payment(bill, self.pay_data(), self.director)
        payment.pk = None
        payment.request_id = uuid4().hex
        with self.assertRaises(IntegrityError), transaction.atomic():
            payment.save(force_insert=True)

    def test_bill_and_claims_rollback_together(self):
        self.receive()
        data = self.bill_data()
        token = bill_preview(data, self.buyer)['token']
        with patch('tracking.cmt_services.log', side_effect=DatabaseError('audit failed')):
            with self.assertRaises(DatabaseError):
                create_bill(data, token, self.buyer)
        self.assertFalse(CmtBill.objects.exists())
        self.assertEqual(available_receipts().count(), 1)

    def test_http_workflow_and_live_price(self):
        self.client.force_login(self.buyer)
        response = self.client.get(reverse('cmt_receipt_new'))
        key = response.context['form']['request_id'].value()
        data = self.form_data(self.receipt_data(request_id=key))
        preview = self.client.get(reverse('cmt_receipt_price'), data)
        self.assertEqual(preview.status_code, 200)
        self.assertEqual(preview.json()['total'], '6840000.00')
        response = self.client.post(
            reverse('cmt_receipt_new'), dict(data, action='save', preview=preview.json()['token'])
        )
        self.assertRedirects(response, reverse('cmt_receipts'))
        response = self.client.post(reverse('cmt_bill_new'), self.form_data(self.bill_data()))
        self.assertEqual(response.status_code, 200)
        token = response.context['preview']['token']
        data = (
            response.context['form'].data.dict()
            if hasattr(response.context['form'].data, 'dict')
            else response.context['form'].data
        )
        response = self.client.post(
            reverse('cmt_bill_new'), dict(data, action='save', preview=token)
        )
        self.assertEqual(response.status_code, 302)
        bill = CmtBill.objects.get()
        self.client.force_login(self.director)
        response = self.client.post(reverse('cmt_payment_create', args=[bill.pk]), self.pay_data())
        self.assertRedirects(response, reverse('cmt_bill_detail', args=[bill.pk]))
        response = self.client.get(reverse('cmt_payment_proof', args=[CmtPayment.objects.get().pk]))
        self.assertEqual(response.status_code, 200)
        self.assertEqual(response['Cache-Control'], 'private, no-store')

    def test_all_pages_render_and_readers_cannot_write(self):
        row = self.receive()
        bill = self.bill()
        for user in (self.buyer, self.director, self.admin, self.accounting):
            self.client.force_login(user)
            for name, args in [
                ('cmt_rates', []),
                ('cmt_receipts', []),
                ('cmt_bills', []),
                ('cmt_history', []),
                ('cmt_bill_detail', [bill.pk]),
                ('payment_list', []),
            ]:
                with self.subTest(user=user.role, page=name):
                    response = self.client.get(reverse(name, args=args))
                    self.assertEqual(response.status_code, 200)
                    self.assertContains(response, '>Payment Invoice</a>')
                    self.assertContains(response, '>Payment CMT</a>')
            if user != self.buyer:
                for name, args in [
                    ('cmt_receipt_new', []),
                    ('cmt_bill_new', []),
                    ('cmt_receipt_cancel', [row.pk]),
                    ('cmt_bill_cancel', [bill.pk]),
                    ('cmt_rates', []),
                ]:
                    self.assertEqual(
                        self.client.post(reverse(name, args=args), {}).status_code, 403
                    )
            if user != self.director:
                self.assertEqual(
                    self.client.post(reverse('cmt_payment_create', args=[bill.pk]), {}).status_code,
                    403,
                )
        self.client.logout()
        self.assertEqual(self.client.get(reverse('cmt_history')).status_code, 302)

    def test_server_preview_without_js_and_stale_preview_response(self):
        self.client.force_login(self.buyer)
        data = self.form_data(self.receipt_data())
        response = self.client.post(reverse('cmt_receipt_new'), dict(data, action='preview'))
        self.assertEqual(response.status_code, 200)
        token = response.context['preview']['token']
        save_rate(dict(self.rate_data(), price='29.000'), self.buyer, self.rate)
        response = self.client.post(
            reverse('cmt_receipt_new'), dict(data, action='save', preview=token)
        )
        self.assertEqual(response.status_code, 409)
        self.assertEqual(response.context['preview']['price'], Decimal('29000'))
        self.assertFalse(CmtReceipt.objects.exists())
        response = self.client.post(reverse('cmt_receipt_new'), dict(data, action='save'))
        self.assertEqual(response.status_code, 409)

    def test_history_overlap_combined_filters_and_cancelled_totals(self):
        self.receive()
        bill = self.bill(date_from=date(2026, 9, 28), date_to=max(self.today, date(2026, 10, 4)))
        self.client.force_login(self.accounting)
        filters = {
            'period': 'range',
            'date_from': '2026-10-01',
            'date_to': '2026-10-31',
            'cmt': self.cmt.pk,
            'status': 'unpaid',
        }
        response = self.client.get(reverse('cmt_history'), filters)
        self.assertEqual(response.context['totals']['total'], bill.total)
        self.assertEqual(response.context['page_obj'].paginator.count, 1)
        self.cmt.active = False
        self.cmt.save()
        self.assertEqual(
            self.client.get(reverse('cmt_history'), filters).context['totals']['total'], bill.total
        )
        cancel_bill(bill, 'Salah periode', self.buyer)
        response = self.client.get(reverse('cmt_history'), dict(filters, status='cancelled'))
        self.assertEqual(response.context['page_obj'].paginator.count, 1)
        self.assertIsNone(response.context['totals']['total'])

    def test_history_month_default_invalid_filters_and_pagination_totals(self):
        self.receive()
        bill = self.bill()
        for i in range(51):
            CmtBill.objects.create(
                cmt=self.cmt,
                cmt_name=self.cmt.name,
                date_from=self.old,
                date_to=self.today,
                parent=bill,
                quantity=1,
                total=1,
                recorded_by=self.buyer,
                request_id=uuid4().hex,
                fingerprint='test',
                number=f'PAGE-{i}',
            )
        self.client.force_login(self.accounting)
        response = self.client.get(reverse('cmt_history'), {'page': 2})
        self.assertEqual(response.context['filters']['date_from'], self.today.replace(day=1))
        self.assertEqual(response.context['page_obj'].paginator.count, 52)
        self.assertEqual(response.context['totals']['total'], bill.total + 51)
        for filters in (
            {'period': 'range'},
            {'period': 'wrong'},
            {'status': 'wrong'},
            {'cmt': 'invalid'},
            {'period': 'range', 'date_from': '2026-10-10', 'date_to': '2026-10-01'},
        ):
            self.assertEqual(self.client.get(reverse('cmt_history'), filters).status_code, 400)

    def test_product_grouping_distinguishes_prices_and_snapshot_names(self):
        self.receive(date=self.old)
        save_rate(dict(self.rate_data(), effective_from=self.today, price='30.000'), self.buyer)
        self.receive()
        bill = self.bill()
        self.product.name = 'Nama produk diubah'
        self.product.save()
        self.client.force_login(self.director)
        response = self.client.get(reverse('cmt_bill_detail', args=[bill.pk]))
        products = response.context['products']
        self.assertEqual(len(products), 2)
        self.assertEqual(sum(row['total'] for row in products), bill.total)
        self.assertEqual(sum(row['quantity'] for row in products), bill.quantity)
        self.assertTrue(all(row['name'] == 'Kemeja' for row in products))


@override_settings(PASSWORD_HASHERS=['django.contrib.auth.hashers.MD5PasswordHasher'])
class CmtConcurrencyTests(CmtFixtures, TransactionTestCase):
    def race(self, callbacks):
        barrier = Barrier(len(callbacks))

        def worker(callback):
            close_old_connections()
            try:
                barrier.wait(timeout=10)
                return callback().pk
            except (ValidationError, OperationalError) as error:
                return type(error).__name__
            finally:
                connection.close()

        with ThreadPoolExecutor(max_workers=len(callbacks)) as pool:
            results = list(pool.map(worker, callbacks))
        self.assertTrue(any(isinstance(value, int) for value in results), results)
        return results

    def test_overlapping_bill_creation_claims_each_receipt_once(self):
        self.receive()
        one, two = self.bill_data(), self.bill_data(date_from=self.old - timedelta(days=1))
        first, second = (
            bill_preview(one, self.buyer)['token'],
            bill_preview(two, self.buyer)['token'],
        )
        self.race(
            [
                lambda: create_bill(one, first, self.buyer),
                lambda: create_bill(two, second, self.buyer),
            ]
        )
        self.assertEqual(CmtBill.objects.count(), 1)
        self.assertEqual(CmtBillItem.objects.filter(active=True).count(), 1)

    def test_duplicate_payment_race_and_payment_cancellation_race(self):
        self.receive()
        bill = self.bill()
        key = uuid4().hex
        self.race(
            [
                lambda: record_cmt_payment(bill, self.pay_data(request_id=key), self.director),
                lambda: record_cmt_payment(bill, self.pay_data(request_id=key), self.director),
            ]
        )
        self.assertEqual(CmtPayment.objects.count(), 1)
        self.receive(quantity=1)
        other = self.bill()
        self.race(
            [
                lambda: record_cmt_payment(other, self.pay_data(), self.director),
                lambda: cancel_bill(other, 'Pembatalan', self.buyer),
            ]
        )
        other.refresh_from_db()
        self.assertIn(other.status, ['paid', 'cancelled'])
        self.assertEqual(CmtPayment.objects.filter(bill=other).exists(), other.status == 'paid')
        self.assertEqual(other.items.filter(active=True).exists(), other.status == 'paid')

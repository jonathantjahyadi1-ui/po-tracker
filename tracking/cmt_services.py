import hashlib
import json
import re
from datetime import date, datetime
from decimal import Decimal
from uuid import uuid4
from zoneinfo import ZoneInfo

from django.core import signing
from django.core.exceptions import ValidationError
from django.db import connection, transaction
from django.db.models import Exists, F, OuterRef
from django.utils import timezone

from .models import CmtBill, CmtBillItem, CmtPayment, CmtRate, CmtReceipt, Master
from .money import parse_money
from .payment_services import require_director
from .services import limited_text, log, require_purchasing
from .uploads import validate_document

WIB = ZoneInfo('Asia/Jakarta')
MAX_CMT_MONEY = Decimal('999999999999.99')


def cmt_money(value):
    amount = parse_money(value)
    # Keep cents exact on both SQLite and PostgreSQL within SQLite's numeric precision.
    if amount > MAX_CMT_MONEY:
        raise ValidationError('Nominal CMT maksimal Rp999.999.999.999,99.')
    return amount


def today_wib():
    return timezone.localdate(timezone=WIB)


def check_date(value, label, *, future=False):
    if not isinstance(value, date) or isinstance(value, datetime):
        raise ValidationError(f'{label} wajib diisi dengan benar.')
    if not future and value > today_wib():
        raise ValidationError(f'{label} tidak boleh setelah hari ini di WIB.')
    return value


def request_key(value):
    if not isinstance(value, str) or not re.fullmatch(r'[a-zA-Z0-9_-]{16,64}', value):
        raise ValidationError('Permintaan tidak valid. Buka ulang formulir.')
    return value


def fingerprint(payload):
    return hashlib.sha256(json.dumps(payload, sort_keys=True).encode()).hexdigest()


def conflict(message):
    raise ValidationError(
        message + ' Tinjau ulang pratinjau terbaru sebelum menyimpan.', code='conflict'
    )


def read_preview(token, scope):
    if not isinstance(token, str) or not token:
        conflict('Pratinjau wajib ditinjau terlebih dahulu.')
    try:
        return signing.loads(token, salt=f'cmt-{scope}', max_age=3600)
    except (signing.BadSignature, TypeError, ValueError):
        conflict('Pratinjau tidak valid atau sudah kedaluwarsa.')


def lock_cmts(ids):
    # All CMT financial writers lock CMT rows first; SQLite needs a writer reservation.
    ids = sorted(set(ids))
    if connection.vendor == 'sqlite':
        Master.objects.filter(pk__in=ids).update(active=F('active'))
    return list(Master.objects.select_for_update(no_key=True).filter(pk__in=ids).order_by('pk'))


def selected_master(value, kind, *, active=True):
    pk = value.pk if isinstance(value, Master) else value
    try:
        item = Master.objects.get(pk=pk, kind=kind)
    except (Master.DoesNotExist, TypeError, ValueError, OverflowError):
        raise ValidationError(f'Pilih {Master.Kind(kind).label} yang valid.')
    if active and not item.active:
        raise ValidationError(f'{item.name} sudah nonaktif.')
    return item


@transaction.atomic
def save_rate(data, user, rate=None):
    require_purchasing(user)
    cmt = selected_master(data.get('cmt'), Master.Kind.CMT)
    lock_cmts([cmt.pk] + ([rate.cmt_id] if rate else []))
    cmt = selected_master(cmt, Master.Kind.CMT)
    product = selected_master(data.get('product'), Master.Kind.PRODUCT)
    price = cmt_money(data.get('price'))
    if price <= 0:
        raise ValidationError('Harga produksi per pcs wajib lebih dari nol.')
    effective = check_date(data.get('effective_from'), 'Berlaku Mulai', future=True)
    if rate:
        rate = CmtRate.objects.select_for_update().get(pk=rate.pk)
    else:
        rate = CmtRate()
    before = {'price': str(rate.price), 'date': str(rate.effective_from)} if rate.pk else None
    rate.product, rate.cmt, rate.price, rate.effective_from = product, cmt, price, effective
    rate.full_clean()
    rate.save()
    log(
        user,
        'simpan tarif CMT',
        f'{product.name} / {cmt.name}',
        json.dumps(
            {
                'before': before,
                'price': str(price),
                'effective_from': str(effective),
            }
        ),
    )
    return rate


def effective_rate(product, cmt, received_date):
    rate = (
        CmtRate.objects.filter(product=product, cmt=cmt, effective_from__lte=received_date)
        .order_by('-effective_from', '-pk')
        .first()
    )
    if not rate:
        raise ValidationError(
            f'Tarif produksi belum tersedia untuk {product.name}, CMT {cmt.name}, '
            f'tanggal {received_date:%d/%m/%Y}. Tambahkan tarif di Master Produk.'
        )
    return rate


def receipt_snapshot(receipt):
    return {
        'id': receipt.pk,
        'version': receipt.version,
        'date': receipt.date.isoformat(),
        'product': receipt.product_id,
        'cmt': receipt.cmt_id,
        'quantity': receipt.quantity,
        'price': str(receipt.price),
        'total': str(receipt.total),
    }


def receipt_preview(data, user, receipt=None):
    require_purchasing(user)
    product = selected_master(data.get('product'), Master.Kind.PRODUCT)
    cmt = selected_master(data.get('cmt'), Master.Kind.CMT)
    received_date = check_date(data.get('date'), 'Tanggal terima')
    quantity = data.get('quantity')
    if type(quantity) is not int or not 0 < quantity <= 2147483647:
        raise ValidationError(
            'Qty diterima wajib bilangan bulat lebih dari nol, maksimal 2147483647.'
        )
    if receipt and (receipt.cancelled_at or receipt.bill_items.filter(active=True).exists()):
        raise ValidationError('Penerimaan dibatalkan atau sudah ditagihkan; rincian terkunci.')
    same_basis = receipt and (receipt.date, receipt.product_id, receipt.cmt_id) == (
        received_date,
        product.pk,
        cmt.pk,
    )
    rate = None if same_basis else effective_rate(product, cmt, received_date)
    price = receipt.price if same_basis else rate.price
    total = cmt_money(price * quantity)
    payload = {
        'user': user.pk,
        'request_id': request_key(data.get('request_id')),
        'receipt': receipt.pk if receipt else None,
        'version': receipt.version if receipt else None,
        'date': received_date.isoformat(),
        'product': product.pk,
        'cmt': cmt.pk,
        'quantity': quantity,
        'price': str(price),
        'total': str(total),
        'rate': rate.pk if rate else None,
    }
    return {
        'payload': payload,
        'token': signing.dumps(payload, salt='cmt-receipt', compress=True),
        'price': price,
        'total': total,
        'product': product,
        'cmt': cmt,
    }


@transaction.atomic
def save_receipt(data, token, user, receipt=None):
    require_purchasing(user)
    seen = read_preview(token, 'receipt')
    key = request_key(data.get('request_id'))
    digest = fingerprint(seen)
    if seen.get('user') != user.pk or seen.get('request_id') != key:
        conflict('Pratinjau bukan milik formulir ini.')
    cmt = selected_master(data.get('cmt'), Master.Kind.CMT)
    lock_cmts([cmt.pk] + ([receipt.cmt_id] if receipt else []))
    if not receipt:
        previous = CmtReceipt.objects.filter(request_id=key).first()
        if previous:
            if previous.fingerprint != digest:
                conflict('Permintaan penerimaan sudah digunakan.')
            # A retry must contain the same fields as the original preview.
            if any(
                seen.get(k) != v
                for k, v in {
                    'product': getattr(data.get('product'), 'pk', data.get('product')),
                    'cmt': cmt.pk,
                    'date': str(data.get('date')),
                    'quantity': data.get('quantity'),
                }.items()
            ):
                conflict('Isian penerimaan berubah.')
            return previous
    before = None
    if receipt:
        current = CmtReceipt.objects.select_for_update().get(pk=receipt.pk)
        if current.cmt_id != receipt.cmt_id:
            conflict('CMT penerimaan sudah berubah.')
        receipt = current
        before = receipt_snapshot(receipt)
    preview = receipt_preview(data, user, receipt)
    if preview['payload'] != seen:
        conflict('Tarif atau penerimaan berubah setelah pratinjau.')
    receipt = receipt or CmtReceipt(recorded_by=user, request_id=key, fingerprint=digest)
    receipt.product, receipt.cmt = preview['product'], preview['cmt']
    receipt.date, receipt.quantity = data['date'], data['quantity']
    receipt.price, receipt.total = preview['price'], preview['total']
    if before:
        receipt.version += 1
    receipt.save()
    log(
        user,
        'ubah penerimaan CMT' if before else 'buat penerimaan CMT',
        str(receipt.pk),
        json.dumps({'before': before, 'after': receipt_snapshot(receipt)}),
    )
    return receipt


@transaction.atomic
def cancel_receipt(receipt, reason, user):
    require_purchasing(user)
    reason = limited_text(reason, 'Alasan pembatalan', 4000)
    if not reason:
        raise ValidationError('Alasan pembatalan wajib diisi.')
    lock_cmts([receipt.cmt_id])
    current = CmtReceipt.objects.select_for_update().get(pk=receipt.pk)
    if current.cmt_id != receipt.cmt_id:
        conflict('CMT penerimaan sudah berubah.')
    if current.cancelled_at:
        return current
    if current.bill_items.filter(active=True).exists():
        raise ValidationError('Penerimaan sudah ditagihkan. Batalkan tagihan terlebih dahulu.')
    current.cancelled_at, current.cancelled_by = timezone.now(), user
    current.cancellation_reason = reason
    current.version += 1
    current.save()
    log(
        user,
        'batalkan penerimaan CMT',
        str(current.pk),
        json.dumps({'receipt': receipt_snapshot(current), 'reason': reason}),
    )
    return current


def available_receipts():
    active = CmtBillItem.objects.filter(receipt_id=OuterRef('pk'), active=True)
    return (
        CmtReceipt.objects.filter(cancelled_at__isnull=True)
        .annotate(billed=Exists(active))
        .filter(billed=False)
    )


def bill_preview(data, user):
    require_purchasing(user)
    cmt = selected_master(data.get('cmt'), Master.Kind.CMT, active=False)
    start = check_date(data.get('date_from'), 'Tanggal mulai', future=True)
    end = check_date(data.get('date_to'), 'Tanggal akhir', future=True)
    if start > end:
        raise ValidationError('Tanggal mulai harus sama dengan atau sebelum tanggal akhir.')
    note = limited_text(data.get('note'), 'Catatan', 4000)
    rows = list(
        available_receipts()
        .filter(cmt=cmt, date__range=(start, end))
        .select_related('product')
        .order_by('date', 'pk')
    )
    if not rows:
        raise ValidationError('Tidak ada penerimaan Belum Ditagihkan untuk CMT dan periode ini.')
    parent = (
        CmtBill.objects.filter(cmt=cmt, date_from=start, date_to=end, parent__isnull=True)
        .exclude(status=CmtBill.Status.CANCELLED)
        .first()
    )
    total = cmt_money(sum(row.total for row in rows))
    quantity = sum(row.quantity for row in rows)
    payload = {
        'user': user.pk,
        'request_id': request_key(data.get('request_id')),
        'cmt': cmt.pk,
        'cmt_name': cmt.name,
        'date_from': start.isoformat(),
        'date_to': end.isoformat(),
        'parent': parent.pk if parent else None,
        'note': note,
        'rows': [dict(receipt_snapshot(row), product_name=row.product.name) for row in rows],
    }
    return {
        'payload': payload,
        'rows': rows,
        'parent': parent,
        'cmt': cmt,
        'total': total,
        'quantity': quantity,
        'token': signing.dumps(payload, salt='cmt-bill', compress=True),
    }


@transaction.atomic
def create_bill(data, token, user):
    require_purchasing(user)
    seen = read_preview(token, 'bill')
    key = request_key(data.get('request_id'))
    if seen.get('user') != user.pk or seen.get('request_id') != key:
        conflict('Pratinjau bukan milik formulir ini.')
    cmt = selected_master(data.get('cmt'), Master.Kind.CMT, active=False)
    lock_cmts([cmt.pk])
    if any(
        seen.get(k) != v
        for k, v in {
            'cmt': cmt.pk,
            'date_from': str(data.get('date_from')),
            'date_to': str(data.get('date_to')),
            'note': limited_text(data.get('note'), 'Catatan', 4000),
        }.items()
    ):
        conflict('Isian tagihan berubah.')
    digest = fingerprint(seen)
    previous = CmtBill.objects.filter(request_id=key).first()
    if previous:
        if previous.fingerprint != digest:
            conflict('Permintaan tagihan sudah digunakan.')
        return previous
    preview = bill_preview(data, user)
    if preview['payload'] != seen:
        conflict('Daftar penerimaan atau tagihan utama berubah setelah pratinjau.')
    bill = CmtBill.objects.create(
        number=f'CMT-{today_wib():%Y%m%d}-{uuid4().hex.upper()}',
        cmt=cmt,
        cmt_name=seen['cmt_name'],
        date_from=data['date_from'],
        date_to=data['date_to'],
        parent=preview['parent'],
        quantity=preview['quantity'],
        total=preview['total'],
        note=seen['note'],
        recorded_by=user,
        request_id=key,
        fingerprint=digest,
    )
    CmtBillItem.objects.bulk_create(
        [
            CmtBillItem(
                bill=bill,
                receipt=row,
                date=row.date,
                product_name=row.product.name,
                quantity=row.quantity,
                price=row.price,
                total=row.total,
            )
            for row in preview['rows']
        ]
    )
    log(user, 'buat tagihan CMT', bill.number, json.dumps(seen))
    return bill


@transaction.atomic
def cancel_bill(bill, reason, user):
    require_purchasing(user)
    reason = limited_text(reason, 'Alasan pembatalan', 4000)
    if not reason:
        raise ValidationError('Alasan pembatalan wajib diisi.')
    lock_cmts([bill.cmt_id])
    bill = CmtBill.objects.select_for_update().get(pk=bill.pk)
    if bill.status == CmtBill.Status.CANCELLED:
        return bill
    if bill.status != CmtBill.Status.UNPAID or CmtPayment.objects.filter(bill=bill).exists():
        raise ValidationError('Hanya tagihan Belum Lunas yang dapat dibatalkan.')
    bill.status = CmtBill.Status.CANCELLED
    bill.cancelled_at, bill.cancelled_by = timezone.now(), user
    bill.cancellation_reason = reason
    bill.save()
    bill.items.update(active=False)
    log(user, 'batalkan tagihan CMT', bill.number, reason)
    return bill


@transaction.atomic
def record_cmt_payment(bill, data, user):
    require_director(user)
    paid_date = check_date(data.get('date'), 'Tanggal bayar')
    key = request_key(data.get('request_id'))
    upload = validate_document(data.get('proof'), 'Bukti pembayaran', 5)
    try:
        content = upload.read(5 * 1024 * 1024 + 1)
        upload.seek(0)
    except (OSError, ValueError):
        raise ValidationError('Bukti pembayaran gagal dibaca. Unggah ulang berkas.')
    if len(content) != upload.size or len(content) > 5 * 1024 * 1024:
        raise ValidationError('Bukti pembayaran gagal dibaca. Unggah ulang berkas.')
    filename = upload.name.replace('\\', '/').rsplit('/', 1)[-1][:180]
    digest = fingerprint(
        {
            'bill': bill.pk,
            'user': user.pk,
            'date': str(paid_date),
            'proof': hashlib.sha256(content).hexdigest(),
            'filename': filename,
        }
    )
    lock_cmts([bill.cmt_id])
    bill = CmtBill.objects.select_for_update().get(pk=bill.pk)
    previous = CmtPayment.objects.filter(request_id=key).defer('proof_content').first()
    if previous:
        if previous.fingerprint != digest:
            conflict('Permintaan pelunasan sudah digunakan.')
        return previous
    if bill.status != CmtBill.Status.UNPAID or CmtPayment.objects.filter(bill=bill).exists():
        raise ValidationError('Hanya tagihan Belum Lunas yang dapat dilunasi satu kali.')
    payment = CmtPayment.objects.create(
        bill=bill,
        date=paid_date,
        amount=bill.total,
        recorded_by=user,
        request_id=key,
        fingerprint=digest,
        proof_filename=filename,
        proof_content_type=upload.verified_content_type,
        proof_size=len(content),
        proof_content=content,
    )
    bill.status = CmtBill.Status.PAID
    bill.save(update_fields=['status'])
    log(
        user,
        'pelunasan tagihan CMT',
        bill.number,
        json.dumps({'amount': str(payment.amount), 'date': str(paid_date), 'payment': payment.pk}),
    )
    return payment

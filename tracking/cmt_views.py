from collections import defaultdict
from decimal import Decimal
from urllib.parse import urlencode
from uuid import uuid4

from django.contrib import messages
from django.core.exceptions import ValidationError
from django.core.paginator import Paginator
from django.db import DatabaseError, OperationalError
from django.db.models import BigIntegerField, Exists, F, OuterRef, Prefetch, Q, Sum
from django.db.models.functions import Cast, Round
from django.http import HttpResponse, JsonResponse
from django.shortcuts import get_object_or_404, redirect, render
from django.utils.http import content_disposition_header
from django.views.decorators.http import require_GET, require_http_methods, require_POST

from .cmt_forms import (
    BillForm,
    CmtFilterForm,
    CmtPaymentForm,
    RateForm,
    ReceiptFilterForm,
    ReceiptForm,
)
from .cmt_services import (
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
from .models import CmtBill, CmtBillItem, CmtPayment, CmtRate, CmtReceipt
from .payment_services import require_director
from .payment_views import can_pay, payment_access
from .services import require_purchasing


def query_string(request):
    values = request.GET.copy()
    values.pop('page', None)
    return values.urlencode()


def form_error(form, error):
    if isinstance(error, ValidationError):
        form.add_error(None, '; '.join(error.messages))
        return (
            409
            if any(item.code == 'conflict' for item in getattr(error, 'error_list', []))
            else 400
        )
    if isinstance(error, OperationalError):
        form.add_error(
            None, 'Transaksi lain sedang diproses. Tinjau pratinjau terbaru dan coba lagi.'
        )
        return 409
    form.add_error(None, 'Data belum tersimpan. Coba lagi; untuk pelunasan, unggah ulang bukti.')
    return 503


@payment_access
@require_http_methods(['GET', 'POST'])
def rate_list(request):
    rate = None
    rate_id = request.POST.get('id') if request.method == 'POST' else request.GET.get('edit')
    if rate_id:
        try:
            rate_id = int(rate_id)
        except (TypeError, ValueError):
            rate_id = 0
        rate = get_object_or_404(CmtRate, pk=rate_id)
    form = RateForm(
        request.POST if request.method == 'POST' else None,
        initial={
            'product': rate.product_id if rate else request.GET.get('product'),
            'cmt': rate.cmt_id if rate else None,
            'price': rate.price if rate else None,
            'effective_from': rate.effective_from if rate else today_wib(),
        },
    )
    status = 200
    if request.method == 'POST':
        require_purchasing(request.user)
        status = 400
        if form.is_valid():
            try:
                saved = save_rate(form.cleaned_data, request.user, rate)
            except (ValidationError, DatabaseError) as exc:
                status = form_error(form, exc)
            else:
                messages.success(
                    request,
                    'Tarif produksi tersimpan. Penerimaan lama tetap memakai harga tersimpan.',
                )
                return redirect(f'{request.path}?{urlencode({"product": saved.product_id})}')
    rates = CmtRate.objects.select_related('product', 'cmt')
    product = request.GET.get('product', '')
    if product:
        try:
            rates = rates.filter(product_id=int(product))
        except ValueError:
            rates = rates.none()
    return render(
        request,
        'cmt_rates.html',
        {
            'title': 'Tarif Produksi CMT',
            'active': 'master',
            'form': form,
            'rate': rate,
            'page_obj': Paginator(rates, 50).get_page(request.GET.get('page')),
            'filter_query': query_string(request),
        },
        status=status,
    )


@payment_access
@require_GET
def receipt_list(request):
    form = ReceiptFilterForm(request.GET)
    active_items = CmtBillItem.objects.filter(active=True).select_related('bill')
    rows = (
        CmtReceipt.objects.select_related('product', 'cmt', 'cancelled_by')
        .annotate(billed=Exists(CmtBillItem.objects.filter(receipt_id=OuterRef('pk'), active=True)))
        .prefetch_related(Prefetch('bill_items', queryset=active_items, to_attr='active_items'))
    )
    valid = form.is_valid()
    if valid:
        filters = form.cleaned_data
        if filters['date_from']:
            rows = rows.filter(date__gte=filters['date_from'])
        if filters['date_to']:
            rows = rows.filter(date__lte=filters['date_to'])
        if filters['cmt']:
            rows = rows.filter(cmt=filters['cmt'])
        if filters['status'] == 'cancelled':
            rows = rows.filter(cancelled_at__isnull=False)
        elif filters['status']:
            rows = rows.filter(cancelled_at__isnull=True, billed=filters['status'] == 'billed')
    else:
        rows = rows.none()
    return render(
        request,
        'cmt_receipts.html',
        {
            'title': 'Penerimaan CMT',
            'active': 'payment_cmt',
            'section': 'receipts',
            'form': form,
            'page_obj': Paginator(rows, 50).get_page(request.GET.get('page')),
            'filter_query': query_string(request),
        },
        status=200 if valid else 400,
    )


@payment_access
@require_http_methods(['GET', 'POST'])
def receipt_edit(request, pk=None):
    require_purchasing(request.user)
    receipt = get_object_or_404(CmtReceipt, pk=pk) if pk else None
    if receipt and (receipt.cancelled_at or receipt.bill_items.filter(active=True).exists()):
        messages.error(request, 'Penerimaan dibatalkan atau sudah ditagihkan; rincian terkunci.')
        return redirect('cmt_receipts')
    form = ReceiptForm(
        request.POST if request.method == 'POST' else None,
        initial={
            'date': receipt.date if receipt else today_wib(),
            'product': receipt.product_id if receipt else None,
            'cmt': receipt.cmt_id if receipt else None,
            'quantity': receipt.quantity if receipt else None,
            'request_id': uuid4().hex,
        },
    )
    preview, status = None, 200
    if request.method == 'POST':
        status = 400
        if form.is_valid():
            try:
                if request.POST.get('action') == 'save':
                    save_receipt(
                        form.cleaned_data, request.POST.get('preview'), request.user, receipt
                    )
                    messages.success(request, 'Penerimaan CMT tersimpan.')
                    return redirect('cmt_receipts')
                preview = receipt_preview(form.cleaned_data, request.user, receipt)
                status = 200
            except (ValidationError, DatabaseError) as exc:
                status = form_error(form, exc)
                if status == 409 and isinstance(exc, ValidationError):
                    if receipt:
                        receipt.refresh_from_db()
                    try:
                        preview = receipt_preview(form.cleaned_data, request.user, receipt)
                    except ValidationError:
                        pass
    return render(
        request,
        'cmt_receipt_form.html',
        {
            'title': 'Ubah Penerimaan CMT' if receipt else 'Tambah Penerimaan CMT',
            'active': 'payment_cmt',
            'section': 'receipts',
            'form': form,
            'preview': preview,
            'receipt': receipt,
            'today': today_wib(),
        },
        status=status,
    )


@payment_access
@require_GET
def receipt_price(request):
    require_purchasing(request.user)
    form = ReceiptForm(request.GET)
    if not form.is_valid():
        return JsonResponse(
            {'error': 'Lengkapi tanggal, produk, CMT, dan qty yang valid.'}, status=400
        )
    pk = request.GET.get('receipt')
    receipt = get_object_or_404(CmtReceipt, pk=pk) if pk and pk.isdecimal() else None
    try:
        preview = receipt_preview(form.cleaned_data, request.user, receipt)
    except ValidationError as exc:
        return JsonResponse({'error': '; '.join(exc.messages)}, status=400)
    return JsonResponse(
        {'price': str(preview['price']), 'total': str(preview['total']), 'token': preview['token']}
    )


@payment_access
@require_POST
def receipt_cancel(request, pk):
    require_purchasing(request.user)
    receipt = get_object_or_404(CmtReceipt, pk=pk)
    try:
        cancel_receipt(receipt, request.POST.get('reason'), request.user)
    except (ValidationError, DatabaseError) as exc:
        return cancellation_error(request, exc)
    messages.success(request, 'Penerimaan CMT dibatalkan. Alasan tersimpan dalam audit.')
    return redirect('cmt_receipts')


def cancellation_error(request, exc):
    form = BillForm()
    status = form_error(form, exc)
    return render(
        request,
        'error.html',
        {
            'title': 'Pembatalan belum tersimpan',
            'text': ' '.join(form.non_field_errors()),
        },
        status=status,
    )


@payment_access
@require_http_methods(['GET', 'POST'])
def bill_create(request):
    require_purchasing(request.user)
    form = BillForm(
        request.POST if request.method == 'POST' else None,
        initial={
            'date_from': today_wib().replace(day=1),
            'date_to': today_wib(),
            'request_id': uuid4().hex,
        },
    )
    preview, status = None, 200
    if request.method == 'POST':
        status = 400
        if form.is_valid():
            try:
                if request.POST.get('action') == 'save':
                    bill = create_bill(form.cleaned_data, request.POST.get('preview'), request.user)
                    messages.success(request, 'Tagihan CMT tersimpan dengan status Belum Lunas.')
                    return redirect('cmt_bill_detail', pk=bill.pk)
                preview = bill_preview(form.cleaned_data, request.user)
                status = 200
            except (ValidationError, DatabaseError) as exc:
                status = form_error(form, exc)
                if status == 409 and isinstance(exc, ValidationError):
                    try:
                        preview = bill_preview(form.cleaned_data, request.user)
                    except ValidationError:
                        pass
    return render(
        request,
        'cmt_bill_form.html',
        {
            'title': 'Buat Tagihan CMT',
            'active': 'payment_cmt',
            'section': 'bills',
            'form': form,
            'preview': preview,
        },
        status=status,
    )


@payment_access
@require_GET
def bill_list(request, history=False):
    params = request.GET.copy()
    if 'period' not in params:
        params['period'] = 'month' if history else 'all'
    form = CmtFilterForm(params)
    if not history:
        form.fields['period'].choices = [('all', 'Semua periode'), *form.fields['period'].choices]
    rows = CmtBill.objects.select_related('cmt', 'parent', 'payment').defer(
        'payment__proof_content'
    )
    valid = form.is_valid()
    filters = form.cleaned_data
    if valid:
        if filters['period'] != 'all':
            rows = rows.filter(date_from__lte=filters['date_to'], date_to__gte=filters['date_from'])
        if filters['cmt']:
            rows = rows.filter(cmt=filters['cmt'])
        if filters['status']:
            rows = rows.filter(status=filters['status'])
        else:
            rows = rows.exclude(status=CmtBill.Status.CANCELLED)
    else:
        rows = rows.none()
    # Sum integer cents so SQLite floating point cannot alter the money recap.
    cents = Cast(Round(F('total') * 100), BigIntegerField())
    sums = rows.exclude(status=CmtBill.Status.CANCELLED).aggregate(
        unpaid_cents=Sum(cents, filter=Q(status=CmtBill.Status.UNPAID)),
        quantity=Sum('quantity'),
        total_cents=Sum(cents),
    )
    totals = {
        'quantity': sums['quantity'],
        'total': Decimal(sums['total_cents']) / 100 if sums['total_cents'] is not None else None,
        'unpaid': Decimal(sums['unpaid_cents']) / 100 if sums['unpaid_cents'] is not None else None,
    }
    return render(
        request,
        'cmt_bills.html',
        {
            'title': 'Histori Payment CMT' if history else 'Tagihan CMT',
            'active': 'payment_cmt',
            'section': 'history' if history else 'bills',
            'form': form,
            'filters': filters,
            'totals': totals,
            'page_obj': Paginator(rows, 50).get_page(request.GET.get('page')),
            'filter_query': query_string(request),
        },
        status=200 if valid else 400,
    )


@payment_access
@require_GET
def bill_detail(request, pk):
    bill = get_object_or_404(
        CmtBill.objects.select_related('cmt', 'parent', 'recorded_by', 'cancelled_by'), pk=pk
    )
    items = list(bill.items.all())
    groups = defaultdict(lambda: {'quantity': 0, 'total': 0})
    for item in items:
        row = groups[(item.product_name, item.price)]
        row['quantity'] += item.quantity
        row['total'] += item.total
    return render(
        request,
        'cmt_bill_detail.html',
        {
            'title': bill.number,
            'active': 'payment_cmt',
            'section': 'bills',
            'bill': bill,
            'items': items,
            'products': [dict(row, name=key[0], price=key[1]) for key, row in groups.items()],
            'payment': CmtPayment.objects.filter(bill=bill)
            .select_related('recorded_by')
            .defer('proof_content')
            .first(),
            'can_pay': can_pay(request.user) and bill.status == CmtBill.Status.UNPAID,
            'supplements': bill.supplements.all(),
        },
    )


@payment_access
@require_POST
def bill_cancel(request, pk):
    require_purchasing(request.user)
    bill = get_object_or_404(CmtBill, pk=pk)
    try:
        cancel_bill(bill, request.POST.get('reason'), request.user)
    except (ValidationError, DatabaseError) as exc:
        return cancellation_error(request, exc)
    messages.success(request, 'Tagihan dibatalkan. Penerimaan kembali tersedia untuk ditagihkan.')
    return redirect('cmt_bill_detail', pk=pk)


@payment_access
@require_http_methods(['GET', 'POST'])
def payment_create(request, pk):
    require_director(request.user)
    bill = get_object_or_404(CmtBill, pk=pk)
    if request.method == 'GET' and bill.status != CmtBill.Status.UNPAID:
        messages.error(request, 'Hanya tagihan Belum Lunas yang dapat dilunasi.')
        return redirect('cmt_bill_detail', pk=pk)
    form = CmtPaymentForm(
        request.POST if request.method == 'POST' else None,
        request.FILES if request.method == 'POST' else None,
        initial={'request_id': uuid4().hex},
    )
    status = 200
    if request.method == 'POST':
        status = 400
        if form.is_valid():
            try:
                record_cmt_payment(bill, form.cleaned_data, request.user)
            except (ValidationError, DatabaseError, OSError) as exc:
                status = form_error(form, exc)
            else:
                messages.success(request, 'Pelunasan dan bukti tersimpan. Tagihan CMT Lunas.')
                return redirect('cmt_bill_detail', pk=pk)
        bill.refresh_from_db()
    return render(
        request,
        'cmt_payment_form.html',
        {
            'title': 'Catat Pelunasan CMT',
            'active': 'payment_cmt',
            'section': 'bills',
            'bill': bill,
            'form': form,
            'today': today_wib(),
        },
        status=status,
    )


@payment_access
@require_GET
def payment_proof(request, pk):
    payment = get_object_or_404(CmtPayment, pk=pk)
    response = HttpResponse(payment.proof_content, content_type=payment.proof_content_type)
    response['Content-Disposition'] = content_disposition_header(
        request.GET.get('download') == '1', payment.proof_filename
    )
    response['Content-Length'] = payment.proof_size
    response['Cache-Control'] = 'private, no-store'
    response['X-Content-Type-Options'] = 'nosniff'
    return response

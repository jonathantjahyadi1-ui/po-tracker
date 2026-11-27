from django import forms

from .cmt_services import check_date, today_wib
from .forms import MoneyField
from .models import CmtBill, Master
from .uploads import validate_document


def date_input():
    return forms.DateInput(attrs={'type': 'date'}, format='%Y-%m-%d')


class RateForm(forms.Form):
    product = forms.ModelChoiceField(
        label='Produk', queryset=Master.objects.filter(kind='product', active=True)
    )
    cmt = forms.ModelChoiceField(
        label='CMT', queryset=Master.objects.filter(kind='cmt', active=True)
    )
    effective_from = forms.DateField(label='Berlaku Mulai', widget=date_input())
    price = MoneyField(label='Harga produksi per pcs (Rp)')


class ReceiptForm(forms.Form):
    date = forms.DateField(label='Tanggal terima', initial=today_wib, widget=date_input())
    product = forms.ModelChoiceField(
        label='Nama produk', queryset=Master.objects.filter(kind='product', active=True)
    )
    cmt = forms.ModelChoiceField(
        label='CMT', queryset=Master.objects.filter(kind='cmt', active=True)
    )
    quantity = forms.IntegerField(label='Qty diterima (pcs)', min_value=1, max_value=2147483647)
    request_id = forms.RegexField(regex=r'^[a-zA-Z0-9_-]{16,64}$', widget=forms.HiddenInput)

    def clean_date(self):
        return check_date(self.cleaned_data['date'], 'Tanggal terima')


class BillForm(forms.Form):
    cmt = forms.ModelChoiceField(label='CMT', queryset=Master.objects.filter(kind='cmt'))
    date_from = forms.DateField(label='Tanggal mulai', widget=date_input())
    date_to = forms.DateField(label='Tanggal akhir', widget=date_input())
    note = forms.CharField(label='Catatan', required=False, max_length=4000, widget=forms.Textarea)
    request_id = forms.RegexField(regex=r'^[a-zA-Z0-9_-]{16,64}$', widget=forms.HiddenInput)

    def clean(self):
        data = super().clean()
        if data.get('date_from') and data.get('date_to') and data['date_from'] > data['date_to']:
            raise forms.ValidationError(
                'Tanggal mulai harus sama dengan atau sebelum tanggal akhir.'
            )
        return data


class CmtPaymentForm(forms.Form):
    date = forms.DateField(label='Tanggal bayar aktual', initial=today_wib, widget=date_input())
    proof = forms.FileField(
        label='Bukti pembayaran', widget=forms.FileInput(attrs={'accept': '.pdf,.jpg,.jpeg,.png'})
    )
    request_id = forms.RegexField(regex=r'^[a-zA-Z0-9_-]{16,64}$', widget=forms.HiddenInput)

    def clean_date(self):
        return check_date(self.cleaned_data['date'], 'Tanggal bayar')

    def clean_proof(self):
        return validate_document(self.cleaned_data['proof'], 'Bukti pembayaran', 5)


class CmtFilterForm(forms.Form):
    period = forms.ChoiceField(choices=[('month', 'Bulan Ini'), ('range', 'Rentang Tanggal')])
    date_from = forms.DateField(required=False, widget=date_input())
    date_to = forms.DateField(required=False, widget=date_input())
    cmt = forms.ModelChoiceField(required=False, queryset=Master.objects.filter(kind='cmt'))
    status = forms.ChoiceField(
        required=False, choices=[('', 'Semua status aktif'), *CmtBill.Status.choices]
    )

    def clean(self):
        from calendar import monthrange

        data = super().clean()
        if data.get('period') == 'month':
            today = today_wib()
            data['date_from'] = today.replace(day=1)
            data['date_to'] = today.replace(day=monthrange(today.year, today.month)[1])
        elif data.get('period') == 'range':
            for key in ('date_from', 'date_to'):
                if not data.get(key):
                    self.add_error(key, 'Tanggal wajib diisi untuk rentang kustom.')
        if data.get('date_from') and data.get('date_to') and data['date_from'] > data['date_to']:
            raise forms.ValidationError(
                'Tanggal mulai harus sama dengan atau sebelum tanggal akhir.'
            )
        return data


class ReceiptFilterForm(forms.Form):
    date_from = forms.DateField(label='Tanggal terima mulai', required=False, widget=date_input())
    date_to = forms.DateField(label='Tanggal terima akhir', required=False, widget=date_input())
    cmt = forms.ModelChoiceField(
        label='CMT', required=False, queryset=Master.objects.filter(kind='cmt')
    )
    status = forms.ChoiceField(
        label='Status',
        required=False,
        choices=[
            ('', 'Semua status'),
            ('unbilled', 'Belum Ditagihkan'),
            ('billed', 'Ditagihkan'),
            ('cancelled', 'Dibatalkan'),
        ],
    )

    def clean(self):
        data = super().clean()
        if data.get('date_from') and data.get('date_to') and data['date_from'] > data['date_to']:
            raise forms.ValidationError(
                'Tanggal mulai harus sama dengan atau sebelum tanggal akhir.'
            )
        return data

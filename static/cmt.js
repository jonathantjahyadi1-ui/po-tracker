(() => {
  const form = document.querySelector('[data-cmt-receipt]');
  if (!form) return;
  const token = form.querySelector('[data-cmt-token]');
  const price = form.querySelector('[data-cmt-price]');
  const total = form.querySelector('[data-cmt-total]');
  const error = form.querySelector('[data-cmt-error]');
  const save = form.querySelector('[data-cmt-save]');
  const money = new Intl.NumberFormat('id-ID', {style: 'currency', currency: 'IDR'});
  let generation = 0;
  let timer;
  async function preview() {
    const current = ++generation;
    token.value = '';
    save.disabled = true;
    price.textContent = '—';
    total.textContent = '—';
    error.textContent = 'Memuat tarif…';
    const params = new URLSearchParams();
    for (const key of ['date', 'product', 'cmt', 'quantity', 'request_id']) {
      params.set(key, form.elements[key].value);
    }
    if (form.dataset.receiptId) params.set('receipt', form.dataset.receiptId);
    try {
      const response = await fetch(`${form.dataset.previewUrl}?${params}`, {
        headers: {'Accept': 'application/json'}, cache: 'no-store',
      });
      const data = await response.json();
      if (current !== generation) return;
      if (!response.ok) throw new Error(data.error || 'Tarif belum dapat ditampilkan.');
      token.value = data.token;
      price.textContent = money.format(Number(data.price));
      total.textContent = money.format(Number(data.total));
      error.textContent = 'Tinjau nominal sebelum menyimpan penerimaan.';
      save.disabled = false;
    } catch (reason) {
      if (current === generation) error.textContent = reason.message || 'Gunakan Tinjau nominal untuk mencoba lagi.';
    }
  }
  form.addEventListener('input', (event) => {
    if (!['date', 'product', 'cmt', 'quantity'].includes(event.target.name)) return;
    ++generation;
    token.value = '';
    save.disabled = true;
    clearTimeout(timer);
    timer = setTimeout(preview, 250);
  });
  form.addEventListener('change', (event) => {
    if (!['date', 'product', 'cmt'].includes(event.target.name)) return;
    clearTimeout(timer);
    preview();
  });
  form.addEventListener('submit', (event) => {
    if (event.submitter?.value === 'save' && !token.value) event.preventDefault();
  });
})();

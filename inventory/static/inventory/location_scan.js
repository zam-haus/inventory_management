// Location search fields (widgets.LocationSelect): the QR button beside each scans a location
// label or a label ID and selects that location in the field. Without a camera the button
// stays disabled and says why (barcode_scanner.js).
(() => {
    async function choose(button, value) {
        const group = button.closest('.location-scan-group');
        const select = group.querySelector('select');
        const status = group.nextElementSibling;
        const data = button.dataset;
        try {
            const response = await fetch(`${data.lookupUrl}?q=${encodeURIComponent(value)}`, {credentials: 'same-origin'});
            const result = await response.json();
            if (!response.ok) {
                const error = new Error(result.error);
                error.activate = result.activate_url && {url: result.activate_url, label: result.activate_label};
                throw error;
            }
            select.querySelectorAll(`option[value="${CSS.escape(String(result.id))}"]`).forEach(option => option.remove());
            // The field shows its options as HTML (widgets.LocationSelect: title, name, code chip).
            const option = new Option(result.html || result.text, result.id, true, true);
            if (window.jQuery) window.jQuery(select).append(option).trigger('change');
            else {
                select.append(option);
                select.value = String(result.id);
                select.dispatchEvent(new Event('change', {bubbles: true}));
            }
            window.fillTemplate(status, data.found, {location: window.typeName(result.icon, result.text)});
            status.classList.remove('text-danger');
        } catch (error) {
            status.textContent = error.message || String(error);
            status.classList.add('text-danger');
            if (error.activate) {
                // A reserved container: activated in a new tab, so this form keeps what was entered.
                const link = document.createElement('a');
                link.href = error.activate.url;
                link.target = '_blank';
                link.rel = 'noopener';
                link.textContent = error.activate.label;
                status.append(' ', link);
            }
        }
    }

    // One scanner for all fields; it fills the field whose button opened it.
    const init = () => window.scanButtons?.('[data-location-scan]', {
        formats: ['qr_code'],
        onScan: (button, value) => {
            choose(button, value);
            return true;
        },
    });

    // The form media may come before the scanner scripts at the end of the page.
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
    else init();
})();

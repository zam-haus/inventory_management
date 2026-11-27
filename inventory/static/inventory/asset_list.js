// The assets page (asset_list.html): the results follow the filters as they change (?partial=1), and
// so does the address, so that reloading or sharing it shows the same. A newer request cancels an older one.
// Without JavaScript, Show sends the filters.
(() => {
    const form = document.querySelector('[data-asset-filter]');
    const results = document.getElementById('asset-results');
    const error = document.querySelector('[data-asset-error]');
    if (!form || !results) return;
    form.querySelector('[data-asset-filter-submit]').hidden = true;
    const load = window.ZamRequests.partLoader({busy: busy => {
        if (busy) results.setAttribute('aria-busy', 'true');
        else results.removeAttribute('aria-busy');
    }});

    async function update() {
        const params = new URLSearchParams(new FormData(form));
        for (const [key, value] of [...params]) if (!value) params.delete(key);
        history.replaceState(history.state, '', `${location.pathname}${params.size ? `?${params}` : ''}`);
        params.set('partial', '1');
        try {
            results.innerHTML = await load(`${location.pathname}?${params}`);
            window.inventoryResults?.watch(results);  // the next rows load while scrolling (results.js)
            error.hidden = true;
        } catch (failure) {
            if (!window.ZamRequests.cancelled(failure)) error.hidden = false;
        }
    }

    // Select2 (location and category, also a scanned location) tells of a choice as a jQuery event only, which
    // jQuery's own listener gets together with the native ones of the other fields.
    if (window.jQuery) window.jQuery(form).on('change', update);
    else form.addEventListener('change', update);
    form.addEventListener('submit', event => {
        event.preventDefault();
        update();
    });
})();

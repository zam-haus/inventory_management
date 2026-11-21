// The unique items page (unique_item_list.html): the results follow the filters as they change (?partial=1), and
// so does the address, so that reloading or sharing it shows the same. A newer request cancels an older one.
// Without JavaScript, Show sends the filters.
(() => {
    const form = document.querySelector('[data-unique-item-filter]');
    const results = document.getElementById('unique-item-results');
    const error = document.querySelector('[data-unique-item-error]');
    if (!form || !results) return;
    form.querySelector('[data-unique-item-filter-submit]').hidden = true;
    let request = null;

    async function update() {
        const params = new URLSearchParams(new FormData(form));
        for (const [key, value] of [...params]) if (!value) params.delete(key);
        history.replaceState(history.state, '', `${location.pathname}${params.size ? `?${params}` : ''}`);
        params.set('partial', '1');
        request?.abort();
        request = new AbortController();
        results.setAttribute('aria-busy', 'true');
        try {
            const response = await fetch(`${location.pathname}?${params}`,
                {signal: request.signal, credentials: 'same-origin', headers: {Accept: 'text/html'}});
            if (!response.ok) throw new Error(`HTTP ${response.status}`);
            results.innerHTML = await response.text();
            window.inventoryResults?.watch(results);  // the next rows load while scrolling (results.js)
            error.hidden = true;
        } catch (failure) {
            if (failure.name !== 'AbortError') error.hidden = false;
        } finally {
            results.removeAttribute('aria-busy');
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

// How page scripts talk to the server, in one place (loaded by base.html, in the admin by the widgets and pages
// that need it):
//
// ZamRequests.postForm(url, body): sends a form (FormData) with the CSRF token and reads the JSON answer, which
// the views give as {ok: true, …} or {ok: false, error, errors} (form errors by field name). Resolves with the
// answer when it is ok. Rejects otherwise with a RequestError: `network` when no answer came (offline, cancelled by
// `signal`), else the server's `message` (its error, may be empty), `errors` and `status` — also for an error page
// in HTML (403, 500), which is no JSON.
//
// ZamRequests.partLoader({busy}): a function that loads a part of a page as HTML (?partial=1 views); the newest load
// wins: a new one cancels the one before, whose promise rejects with an error ZamRequests.cancelled() recognizes, to
// be ignored; load.cancel() cancels the one going on without a new one. Fails as postForm does. busy(true) is called
// when a load starts, busy(false) once none is going on any more: not when a newer load cancels an older one, so a
// page shows itself busy (and keeps its buttons off) until the part it shows next has come.
(() => {
    class RequestError extends Error {
        constructor(message, {status = 0, errors = null, answer = null, cause = null} = {}) {
            super(message || '');
            this.name = 'RequestError';
            Object.assign(this, {status, errors, answer, cause});
        }

        // No answer came: offline, the server unreachable, or cancelled.
        get network() { return this.status === 0; }
    }

    function csrfToken(body) {
        return (body instanceof FormData && body.get('csrfmiddlewaretoken'))
            || document.querySelector('[name=csrfmiddlewaretoken]')?.value
            || document.cookie.match(/(?:^|; )csrftoken=([^;]*)/)?.[1] || '';
    }

    async function send(url, options) {
        try {
            return await fetch(url, {credentials: 'same-origin', ...options});
        } catch (error) {
            throw new RequestError('', {cause: error});
        }
    }

    async function postForm(url, body, {signal} = {}) {
        const response = await send(url, {
            method: 'POST', body, signal, headers: {Accept: 'application/json', 'X-CSRFToken': csrfToken(body)},
        });
        let answer = null;
        try {
            answer = await response.json();
        } catch (error) {
            if (error.name === 'AbortError') throw new RequestError('', {cause: error});
            // An error page in HTML: no JSON.
        }
        if (response.ok && answer?.ok === true) return answer;
        throw new RequestError(answer?.error, {status: response.status, errors: answer?.errors || null, answer});
    }

    function partLoader({busy = () => {}} = {}) {
        let controller = null;
        const done = () => {
            controller = null;
            busy(false);
        };
        async function load(url) {
            controller?.abort();
            const current = controller = new AbortController();
            busy(true);
            try {
                const response = await send(url, {signal: current.signal, headers: {Accept: 'text/html'}});
                if (!response.ok) throw new RequestError('', {status: response.status});
                try {
                    return await response.text();
                } catch (error) {
                    throw new RequestError('', {cause: error});
                }
            } finally {
                if (controller === current) done();  // not after being cancelled: the newer load is still going on
            }
        }
        load.cancel = () => {
            if (!controller) return;
            controller.abort();
            done();
        };
        return load;
    }

    // Cancelled by a newer load (partLoader) or by the caller's signal: nothing to show.
    function cancelled(error) {
        return error?.name === 'AbortError' || error?.cause?.name === 'AbortError';
    }

    window.ZamRequests = {postForm, partLoader, cancelled, RequestError};
})();

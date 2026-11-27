// The editors for one field on a page (a location's purpose, description and responsible teams, an asset's
// notes and responsibility): each [data-field-editor] section becomes a dialog, opened by
// [data-modal-open="<its id>"] (modals.js). It submits normally; on errors the page comes back with that dialog open
// (data-open). With data-field-editor-focus="false" the dialog leaves the focus free: a search field (Select2) opens
// its list outside it.
(() => {
    if (typeof bootstrap === 'undefined' || !bootstrap.Modal) return;
    document.querySelectorAll('[data-field-editor]').forEach(editor => {
        const input = editor.querySelector('input:not([type="hidden"]), textarea');
        const counter = editor.querySelector('[data-field-editor-count]');
        const updateCounter = () => {
            if (counter && input) counter.textContent = `${Array.from(input.value).length} / ${input.maxLength}`;
        };

        editor.classList.add('modal', 'fade');
        editor.querySelectorAll('[data-field-editor-enhanced]').forEach(element => { element.hidden = false; });
        const modal = new bootstrap.Modal(editor, {focus: editor.dataset.fieldEditorFocus !== 'false'});
        input?.addEventListener('input', updateCounter);
        // Closed, the dialog forgets what was entered (modals.js resets the form; the fields are reset just after
        // the event): the counter and search fields (Select2) follow.
        editor.querySelector('form').addEventListener('reset', () => queueMicrotask(() => {
            editor.querySelectorAll('select').forEach(select => select.dispatchEvent(new Event('change', {bubbles: true})));
            updateCounter();
        }));
        if (editor.dataset.open === 'true' || window.location.hash === `#${editor.id}`) modal.show();
    });
})();

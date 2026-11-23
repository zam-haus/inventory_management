// File fields that take several files (widgets.MultipleFileInput): each choice adds its files to those chosen before
// instead of replacing them, so files from different folders can be chosen one after another. The chosen files are
// listed below the field, each with a button to remove it; the same file chosen again is kept once. Resetting the
// form (e.g. closing its modal, modals.js) forgets them. Without DataTransfer, each choice replaces the last.
(() => {
    if (typeof DataTransfer === 'undefined') return;
    const language = document.documentElement.lang || undefined;
    const key = file => [file.name, file.size, file.lastModified].join('/');

    function size(bytes) {
        const [value, unit, digits] = bytes >= 1e6 ? [bytes / 1e6, 'megabyte', 1] : [Math.max(bytes / 1e3, 1), 'kilobyte', 0];
        return new Intl.NumberFormat(language, {style: 'unit', unit, maximumFractionDigits: digits}).format(value);
    }

    function setup(input) {
        if ('multipleFilesReady' in input.dataset) return;
        input.dataset.multipleFilesReady = '';
        let chosen = [];
        const list = document.createElement('ul');
        list.className = 'chosen-files list-unstyled small mt-1 mb-0';
        list.hidden = true;
        input.after(list);

        const show = () => {
            const transfer = new DataTransfer();
            chosen.forEach(file => transfer.items.add(file));
            input.files = transfer.files;
            list.replaceChildren(...chosen.map((file, index) => {
                const item = document.createElement('li');
                item.className = 'd-flex align-items-center gap-2';
                const name = document.createElement('span');
                name.className = 'text-break';
                name.textContent = file.name;
                const bytes = document.createElement('span');
                bytes.className = 'text-body-secondary text-nowrap';
                bytes.textContent = size(file.size);
                const remove = document.createElement('button');
                remove.type = 'button';
                remove.className = 'btn btn-sm btn-outline-secondary border-0 py-0 px-1';
                remove.innerHTML = input.dataset.removeIcon;
                const label = input.dataset.removeLabel.replace('%(name)s', file.name);
                remove.setAttribute('aria-label', label);
                remove.title = label;
                remove.addEventListener('click', () => {
                    chosen.splice(index, 1);
                    show();
                    input.focus();
                });
                item.append(name, bytes, remove);
                return item;
            }));
            list.hidden = !chosen.length;
        };

        // The browser puts only the files of the latest choice into the field (none if it was cancelled).
        input.addEventListener('change', () => {
            const known = new Set(chosen.map(key));
            chosen = chosen.concat([...input.files].filter(file => !known.has(key(file))));
            show();
        });
        input.form?.addEventListener('reset', () => queueMicrotask(() => {
            chosen = [];
            show();
        }));
    }

    // Also where the script comes before the fields, e.g. in the admin's <head>.
    const start = () => document.querySelectorAll('input[type=file][data-multiple-files]').forEach(setup);
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', start);
    else start();
})();

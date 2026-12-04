// Category fields (widgets.CategorySelect). With jQuery and Select2 on the page the field becomes a search:
// every word typed must occur in the category's path, its keywords or in what belongs there (the
// description's first line, not its "Nicht hier" hints); hits on the name come first, then on the path and
// keywords; an entry found by a keyword names it. Without a search the list shows the tree,
// indented, each entry with the first line of its description. The chosen category's description
// shows below the field, and its naming (how its items are named), if it has one; a category filter (data-category-filter) applies on choosing.
// A new item's category (data-naming-fills, forms.link_naming) puts its naming's pattern (the part before ": example")
// into the name field while that is empty or still holds the pattern put there before. In that field a click or
// Tab selects a whole placeholder <…> or optional part […] (one without a placeholder; one with goes with it), so
// that typing replaces it and Backspace removes it; a click into an optional part (not on its placeholder) takes it:
// brackets gone, its text selected. An optional part also loses its brackets as soon as something is typed into it
// or deleted from it, and goes entirely once emptied. On leaving the field and on sending the form double spaces
// and spaces at the ends go. Nothing is dropped unasked: what is left open
// the form refuses (forms.check_no_placeholders). Listens on the document, so that fields in forms loaded later and
// forms being reset are covered too.
(() => {
    const PLACEHOLDER = /<[^<>\n]+>/g;
    const OPTIONAL = /\[([^[\]]*)\]/g;
    const pattern = naming => (naming.includes(': ') ? naming.slice(0, naming.indexOf(': ')) : naming).trim();
    const ranges = (text, expression) => [...text.matchAll(expression)].map(found => [found.index, found.index + found[0].length]);
    const placeholders = input => ranges(input.value, PLACEHOLDER);
    const optionalParts = input => ranges(input.value, OPTIONAL);
    // Where Tab stops: the placeholders and the optional parts without one.
    const stops = input => {
        const holders = placeholders(input);
        return [...holders, ...optionalParts(input).filter(([start, end]) => !holders.some(([at]) => start < at && at < end))]
            .sort((a, b) => a[0] - b[0]);
    };
    // Name fields a category fills (also after a page that came back with an error), and those it filled: they
    // keep the pattern last put there (also '' when there was none). namingBase: the text whose optional parts
    // count as untouched.
    const linked = input => input instanceof HTMLInputElement && !!input.id
        && !!input.form?.querySelector(`select[data-naming-fills="${CSS.escape(input.id)}"]`);
    const filled = input => input instanceof HTMLInputElement && 'namingInserted' in input.dataset;
    const nameField = select => select.dataset.namingFills ? select.form?.querySelector(`#${CSS.escape(select.dataset.namingFills)}`) : null;
    const changed = input => input.dispatchEvent(new Event('input', {bubbles: true}));
    const selectFirst = input => {
        const [first] = stops(input);
        if (first) input.setSelectionRange(...first);
    };
    const fill = select => {
        const input = nameField(select);
        if (!input || (input.value && input.value !== input.dataset.namingInserted)) return;
        const text = pattern(select.selectedOptions[0]?.dataset.naming || '');
        if (text === input.value && filled(input)) return;
        input.value = input.dataset.namingInserted = input.dataset.namingBase = text;
        changed(input);
        // After Select2 has given the focus back to its own box.
        if (text) setTimeout(() => {
            input.focus();
            selectFirst(input);
        });
    };
    // Optional parts as in the pattern are untouched. Once something is typed into one or deleted from it, its
    // brackets go (an emptied one entirely), and so does a bracket left without its partner.
    const untouchedParts = input => new Set([...(input.dataset.namingBase || '').matchAll(OPTIONAL)].map(found => found[0]));
    const removals = (text, untouched) => {
        const ranges = [], paired = new Set();
        for (const found of text.matchAll(OPTIONAL)) {
            const start = found.index, end = start + found[0].length;
            paired.add(start).add(end - 1);
            if (untouched.has(found[0])) continue;
            if (found[1].trim()) ranges.push([start, start + 1], [end - 1, end]);
            else ranges.push([start, end]);
        }
        [...text].forEach((char, at) => {
            if ((char === '[' || char === ']') && !paired.has(at)) ranges.push([at, at + 1]);
        });
        return ranges.sort((a, b) => a[0] - b[0]);
    };
    // Where a position ends up once the ranges are cut out.
    const moved = (position, ranges) => ranges.reduce((to, [start, end]) => position > start ? to - (Math.min(end, position) - start) : to, position);
    const unwrapTouched = input => {
        const cuts = removals(input.value, untouchedParts(input));
        if (!cuts.length) return;
        const [start, end, direction] = [input.selectionStart, input.selectionEnd, input.selectionDirection];
        let text = '', from = 0;
        for (const [cut, to] of cuts) {
            text += input.value.slice(from, cut);
            from = to;
        }
        input.value = text + input.value.slice(from);
        input.setSelectionRange(moved(start, cuts), moved(end, cuts), direction);
    };
    // On leaving the field and on sending the form: no double spaces, none at the ends (as forms.check_no_placeholders).
    const tidySpaces = input => {
        const text = input.value.replace(/\s{2,}/g, ' ').trim();
        if (text === input.value) return;
        input.value = text;
        changed(input);
    };

    const show = select => {
        const description = select.parentElement.querySelector('[data-category-description]');
        if (description) description.textContent = select.selectedOptions[0]?.dataset.description || '';
        const naming = select.parentElement.querySelector('[data-category-naming]');
        if (naming) {
            const text = select.selectedOptions[0]?.dataset.naming || '';
            naming.querySelector('span').textContent = text;
            naming.hidden = !text;
        }
    };
    const chosen = select => {
        if (select.matches('[data-category-filter]')) select.form?.requestSubmit();
        else {
            show(select);
            fill(select);
        }
    };

    const words = term => term.toLocaleLowerCase().split(/\s+/).filter(Boolean);
    const summary = option => (option.dataset.description || '').split('\n')[0];
    const keywords = option => (option.dataset.keywords || '').split(',').map(word => word.trim()).filter(Boolean);
    const fits = (option, terms) => {
        const text = `${option.dataset.path} ${option.dataset.keywords || ''} ${summary(option)}`.toLocaleLowerCase();
        return terms.every(word => text.includes(word));
    };
    // 0: every word in the name, 1: in the path or keywords, 2: also in the description.
    const rank = (option, terms) => {
        const name = option.dataset.name.toLocaleLowerCase();
        const near = `${option.dataset.path} ${option.dataset.keywords || ''}`.toLocaleLowerCase();
        return terms.every(word => name.includes(word)) ? 0 : terms.every(word => near.includes(word)) ? 1 : 2;
    };
    // The keywords containing a word typed that neither the path nor the description shows.
    const foundBy = (option, terms) => {
        const shown = `${option.dataset.path} ${summary(option)}`.toLocaleLowerCase();
        const missing = terms.filter(word => !shown.includes(word));
        return keywords(option).filter(keyword => missing.some(word => keyword.toLocaleLowerCase().includes(word)));
    };
    const matcher = (params, data) => {
        const terms = words(params.term || '');
        if (!terms.length) return data;
        if (data.children) {
            const children = data.children.filter(child => child.element?.dataset.path && fits(child.element, terms));
            return children.length ? {...data, children} : null;
        }
        return data.element?.dataset.path && fits(data.element, terms) ? data : null;
    };

    const element = (tag, className, text) => {
        const node = document.createElement(tag);
        node.className = className;
        node.textContent = text;
        return node;
    };
    const result = (data, terms) => {
        const searching = terms.length > 0;
        const option = data.element;
        if (!option?.dataset?.path) return data.text;  // group labels, the empty choice, messages
        const entry = element('div', 'category-option', '');
        entry.style.setProperty('--depth', searching ? 0 : option.dataset.depth);
        entry.append(element('div', 'category-option-name', option.dataset.name));
        const above = option.dataset.path.split(' › ').slice(0, -1).join(' › ');
        if (searching && above) entry.append(element('div', 'category-option-path', above));
        const matched = searching ? foundBy(option, terms) : [];
        if (matched.length) entry.append(element('div', 'category-option-keywords', matched.join(', ')));
        if (summary(option)) entry.append(element('div', 'category-option-description', summary(option)));
        return entry;
    };

    const enhance = select => {
        const $ = window.jQuery;
        if (!$?.fn?.select2 || select.dataset.select2Id) return;
        const $select = $(select);
        let terms = [];
        $select.select2({
            width: '100%',
            containerCssClass: ':all:',  // the box looks like the Bootstrap .form-select (autocomplete.css)
            allowClear: !select.required,
            placeholder: select.dataset.placeholder || '',
            language: document.documentElement.lang || 'en',
            matcher: (params, data) => {
                terms = words(params.term || '');
                return matcher(params, data);
            },
            // While searching, one list without the top category headings (each hit shows its path), best first.
            sorter: data => {
                if (!terms.length) return data;
                const hits = data.flatMap(entry => entry.children || [entry]).filter(entry => entry.element?.dataset?.path);
                return hits.map((entry, index) => [rank(entry.element, terms), index, entry])
                    .sort((a, b) => a[0] - b[0] || a[1] - b[1]).map(([, , entry]) => entry);
            },
            templateResult: data => result(data, terms),
            templateSelection: data => data.element?.dataset?.path || data.text,
            dropdownCssClass: 'category-dropdown',
        });
        // Select2 announces the choice as a jQuery event only.
        $select.on('select2:select select2:clear', () => chosen(select));
        // The search box gets the focus when the list opens.
        $select.on('select2:open', () => document.querySelector('.select2-container--open .select2-search__field')?.focus());
    };

    const enhanceAll = root => root.querySelectorAll('select[data-category-select]').forEach(enhance);
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', () => enhanceAll(document));
    else enhanceAll(document);

    document.addEventListener('change', event => {
        if (event.target.matches('select[data-category-select]') && !event.target.dataset.select2Id) chosen(event.target);
    });
    document.addEventListener('reset', event => {
        setTimeout(() => event.target.querySelectorAll('select[data-category-select]').forEach(select => {
            window.jQuery?.(select).trigger('change.select2');
            show(select);
            const input = nameField(select);
            if (input) {
                delete input.dataset.namingInserted;
                delete input.dataset.namingBase;
            }
        }));
    });

    // A click into (or at the edge of) a placeholder selects all of it. A click elsewhere in an optional part takes
    // it: its brackets go and its text is selected, to keep, type over or remove.
    document.addEventListener('click', event => {
        const input = event.target;
        if (!linked(input) || input.selectionStart !== input.selectionEnd) return;
        const caret = input.selectionStart;
        const placeholder = placeholders(input).find(([start, end]) => start <= caret && caret <= end);
        if (placeholder) {
            input.setSelectionRange(...placeholder);
            return;
        }
        const part = optionalParts(input).find(([start, end]) => start < caret && caret < end);
        if (!part) return;
        const [start, end] = part;
        const inner = input.value.slice(start + 1, end - 1);
        const lead = inner.length - inner.trimStart().length;
        input.value = input.value.slice(0, start) + inner + input.value.slice(end);
        input.setSelectionRange(start + lead, start + inner.trimEnd().length);
        changed(input);
    });
    // Reached by keyboard: the first placeholder instead of all text. A click places the caret itself.
    let pressed = null;
    document.addEventListener('pointerdown', event => { pressed = event.target; }, true);
    document.addEventListener('focusin', event => {
        const input = event.target;
        // A name brought back by the server: its optional parts are untouched so far.
        if (linked(input) && !('namingBase' in input.dataset)) input.dataset.namingBase = input.value;
        if (linked(input) && pressed !== input) setTimeout(() => {
            if (document.activeElement === input) selectFirst(input);
        });
        pressed = null;
    });
    // Tab and Shift+Tab go from placeholder to placeholder (and optional part), then on as usual.
    document.addEventListener('keydown', event => {
        const input = event.target;
        if (event.key !== 'Tab' || event.altKey || event.ctrlKey || event.metaKey || !linked(input)) return;
        const all = stops(input);
        const next = event.shiftKey ? all.findLast(([, end]) => end <= input.selectionStart)
            : all.find(([start]) => start >= input.selectionEnd);
        if (!next) return;
        event.preventDefault();
        input.setSelectionRange(...next);
    });
    const based = input => input instanceof HTMLInputElement && 'namingBase' in input.dataset;
    document.addEventListener('input', event => {
        if (based(event.target) && !event.isComposing) unwrapTouched(event.target);
    });
    document.addEventListener('compositionend', event => {
        if (based(event.target)) unwrapTouched(event.target);
    });
    document.addEventListener('focusout', event => {
        if (linked(event.target)) tidySpaces(event.target);
    });
    document.addEventListener('submit', event => {
        [...event.target.elements].filter(linked).forEach(tidySpaces);
    }, true);
})();

// A new logbook entry, in the dialog or on its own page (logbook_entry_fields.html): only the fields of the chosen
// kind are shown; a topic used before brings its interval and priority, a topic template or a typical topic what it
// suggests, and a template its text (a checklist) while the text is empty; a text that is still exactly the
// template of the topic before is replaced by the new topic's template, or emptied if it has none; how the topic is
// done (its template's guidance) is shown below the topic, never kept with the entry; chips below the topic fill it
// in (those used for the item, then typical ones), only for a new entry without a topic given; the panel's buttons
// prefill the dialog (data-logbook-kind, -topic, -follow-up-of, -settles). Closing the dialog resets its form
// (modals.js); then the fields of the reset kind are shown again.
(() => {
    const presetsElement = document.getElementById('logbook-topic-presets');
    const presets = presetsElement ? JSON.parse(presetsElement.textContent) : {};

    function setup(container) {
        const form = container.closest('form');
        const {kind, topic, priority, text, follow_up_of: followUpOf} = form.elements;
        const {interval_days_0: intervalCount, interval_days_1: intervalUnit} = form.elements;
        // An interval in days, in the largest unit that fits evenly (models/logbook.py, split_interval).
        const showInterval = days => {
            const unit = days ? [365, 30, 7, 1].find(size => days % size === 0) : null;
            intervalCount.value = days ? days / unit : '';
            if (unit) intervalUnit.value = String(unit);
        };
        const settlesText = container.querySelector('[data-logbook-settles-text]');
        const settles = container.querySelector('[data-logbook-settles]');

        // Without a kind, only the fields every entry has.
        const showFields = () => container.querySelectorAll('[data-logbook-show]').forEach(wrapper => {
            wrapper.hidden = !wrapper.dataset.logbookShow.split(' ').includes(kind.value);
        });
        const choices = container.querySelector('[data-logbook-topic-choices]');
        const chips = [...(choices?.querySelectorAll('[data-topic-choice]') || [])];
        // How the topic entered is done (its template's guidance); its links open beside the dialog.
        const guidance = [...container.querySelectorAll('[data-guidance-topic]')];
        guidance.forEach(block => block.querySelectorAll('a[href]').forEach(link => { link.target = '_blank'; }));
        // A topic given with the entry (by "Enter" of a due duty, or ?topic=… on its own page): no chips to choose.
        let topicGiven = Boolean(topic.value.trim());
        // The chips (without JavaScript they would do nothing); the one of the topic entered is marked.
        const showChoices = () => {
            const entered = topic.value.trim().toLowerCase();
            guidance.forEach(block => { block.hidden = block.dataset.guidanceTopic !== entered; });
            if (!choices) return;
            chips.forEach(chip => chip.setAttribute('aria-pressed', String(chip.dataset.topicChoice.toLowerCase() === entered)));
            choices.hidden = !chips.length || topicGiven;
        };
        // The template text taken over, while nobody changed it; also one the page came with (?topic=…).
        let templateText = null;
        const startPreset = presets[topic.value.trim().toLowerCase()];
        if (text && startPreset?.text && text.value === startPreset.text) templateText = text.value;
        // A topic used before brings its interval and priority; a template or a typical one only what it suggests.
        const usePreset = () => {
            const preset = presets[topic.value.trim().toLowerCase()];
            if (preset?.suggests) {
                if (preset.interval_days != null) showInterval(preset.interval_days);
                if (preset.priority != null) priority.value = preset.priority;
            } else if (preset) {
                showInterval(preset.interval_days);
                priority.value = preset.priority ?? '';
            }
            const untouched = templateText !== null && text?.value === templateText;
            if (text && (untouched || (preset?.text && !text.value.trim()))) {
                text.value = preset?.text || '';
                text.dispatchEvent(new Event('markdown-editor-update'));  // markdown_editor.js shows it
                templateText = preset?.text ? text.value : null;  // as the editor wrote it
            }
            showChoices();
        };
        chips.forEach(chip => chip.addEventListener('click', () => {
            topic.value = chip.dataset.topicChoice;
            usePreset();
        }));

        kind.addEventListener('change', showFields);
        topic.addEventListener('change', usePreset);
        topic.addEventListener('input', showChoices);
        form.addEventListener('reset', () => queueMicrotask(() => {
            templateText = null;
            topicGiven = Boolean(topic.value.trim());
            showFields();
            showChoices();
            settlesText.hidden = !followUpOf.value;
        }));

        const modal = form.closest('.modal');
        modal?.addEventListener('show.bs.modal', event => {
            const data = event.relatedTarget?.dataset || {};
            if (data.logbookKind) kind.value = data.logbookKind;
            if (data.logbookTopic) {
                topicGiven = true;
                topic.value = data.logbookTopic;
                usePreset();
            }
            if (data.logbookFollowUpOf) {
                followUpOf.value = data.logbookFollowUpOf;
                settles.textContent = data.logbookSettles || '';
            }
            settlesText.hidden = !followUpOf.value;
            showFields();
            showChoices();
        });
        showFields();
        showChoices();
    }

    document.querySelectorAll('[data-logbook-fields]').forEach(setup);
})();

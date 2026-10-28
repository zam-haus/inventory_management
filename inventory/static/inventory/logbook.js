// A new logbook entry, in the dialog or on its own page (logbook_entry_fields.html): only the fields of the chosen
// kind are shown; a topic used before brings its interval and priority; the logbook panel's buttons
// prefill the dialog (data-logbook-kind, -topic, -follow-up-of, -settles). Closing the dialog resets its form
// (modals.js); then the fields of the reset kind are shown again.
(() => {
    const presetsElement = document.getElementById('logbook-topic-presets');
    const presets = presetsElement ? JSON.parse(presetsElement.textContent) : {};

    function setup(container) {
        const form = container.closest('form');
        const {kind, topic, interval_months: interval, priority, follow_up_of: followUpOf} = form.elements;
        const settlesText = container.querySelector('[data-logbook-settles-text]');
        const settles = container.querySelector('[data-logbook-settles]');

        // Without a kind, only the fields every entry has.
        const showFields = () => container.querySelectorAll('[data-logbook-show]').forEach(wrapper => {
            wrapper.hidden = !wrapper.dataset.logbookShow.split(' ').includes(kind.value);
        });
        const usePreset = () => {
            const preset = presets[topic.value.trim().toLowerCase()];
            if (!preset) return;
            interval.value = preset.interval_months ?? '';
            priority.value = preset.priority ?? '';
        };

        kind.addEventListener('change', showFields);
        topic.addEventListener('change', usePreset);
        form.addEventListener('reset', () => queueMicrotask(() => {
            showFields();
            settlesText.hidden = !followUpOf.value;
        }));

        const modal = form.closest('.modal');
        modal?.addEventListener('show.bs.modal', event => {
            const data = event.relatedTarget?.dataset || {};
            if (data.logbookKind) kind.value = data.logbookKind;
            if (data.logbookTopic) {
                topic.value = data.logbookTopic;
                usePreset();
            }
            if (data.logbookFollowUpOf) {
                followUpOf.value = data.logbookFollowUpOf;
                settles.textContent = data.logbookSettles || '';
            }
            settlesText.hidden = !followUpOf.value;
            showFields();
        });
        showFields();
    }

    document.querySelectorAll('[data-logbook-fields]').forEach(setup);
})();

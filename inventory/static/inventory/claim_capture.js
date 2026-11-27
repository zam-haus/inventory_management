// Capturing an object with a pre-printed label (label_id/claim.html): a chip of an item captured last chooses it
// in "What is it?" and, if its assets have the electrical inspection duty, answers that question with yes.
(() => {
    const form = document.querySelector('[data-claim-capture]');
    if (!form) return;
    const select = form.querySelector('select[name="new_asset-item"]');
    form.querySelectorAll('[data-recent-item]').forEach(chip => {
        chip.addEventListener('click', () => {
            if (select) {
                const value = chip.dataset.recentItem;
                let option = Array.from(select.options).find(candidate => candidate.value === value);
                if (!option) {
                    option = new Option(chip.dataset.recentName, value, true, true);
                    select.append(option);
                }
                select.value = value;
                if (window.jQuery) window.jQuery(select).trigger('change');
                else select.dispatchEvent(new Event('change', {bubbles: true}));
            }
            const answer = form.querySelector(
                `input[name="new_asset-electrical"][value="${'recentElectrical' in chip.dataset ? 'yes' : 'no'}"]`);
            if (answer && 'recentElectrical' in chip.dataset) answer.checked = true;
        });
    });
})();

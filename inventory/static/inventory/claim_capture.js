// Capturing an object with a pre-printed label (label_id/claim.html): a chip of an item captured last chooses it
// in "What is it?" and, if its assets have the electrical inspection duty, answers that question with yes. A chip
// without it takes back a yes a chip gave (the question has no default: InspectionDutyChoiceForm); an answer the
// person chose stays.
(() => {
    const form = document.querySelector('[data-claim-capture]');
    if (!form) return;
    const select = form.querySelector('select[name="new_asset-item"]');
    const answers = form.querySelectorAll('input[name="new_asset-electrical"]');
    let answeredByChip = false;
    // click: also when the person confirms the answer a chip gave, and when choosing with the arrow keys
    answers.forEach(answer => answer.addEventListener('click', () => { answeredByChip = false; }));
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
            if ('recentElectrical' in chip.dataset) {
                answers.forEach(answer => { answer.checked = answer.value === 'yes'; });
                answeredByChip = true;
            } else if (answeredByChip) {
                answers.forEach(answer => { answer.checked = false; });
                answeredByChip = false;
            }
        });
    });
})();

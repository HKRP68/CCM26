document.querySelectorAll('[data-overseas-mode]').forEach((selector) => {
    const form = selector.form;
    const league = form.querySelector('select[name="league_id"]');
    const disabled = form.querySelector('[data-overseas-disabled]');
    const inherited = form.querySelector('[data-overseas-inherited]');
    const customFields = form.querySelectorAll('[data-overseas-custom]');

    function update() {
        disabled.hidden = selector.value !== 'none';
        if (inherited) {
            inherited.hidden = selector.value !== 'inherit';
            if (league) {
                const description = league.selectedOptions[0]?.dataset.overseasDescription;
                inherited.textContent = description ? 'Inherited Overseas Rule: ' + description : '';
            }
        }
        customFields.forEach((field) => {
            field.hidden = selector.value !== 'custom';
            field.querySelectorAll('input').forEach((input) => {
                input.disabled = field.hidden;
            });
        });
    }

    selector.addEventListener('change', update);
    league?.addEventListener('change', update);
    update();
});

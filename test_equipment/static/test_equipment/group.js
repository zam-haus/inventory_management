// Assembling a test group (test_equipment/group.html): the scan button adds each label read to the list of parts,
// one per line; the camera stays open for the next part.
(() => {
    const field = document.getElementById('id_codes');
    if (!field || !window.scanButtons) return;
    window.scanButtons('[data-scan-parts]', {
        formats: ['qr_code', 'code_128'],
        keepOpen: true,
        onScan: (button, value) => window.addScannedLine(field, value),
    });
})();

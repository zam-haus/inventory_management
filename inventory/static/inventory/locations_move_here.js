// Moving locations here (locations_move_here.html, location_move_modals.html): the scan button adds each location
// label read to the list of codes, one per line.
(() => {
    const field = document.getElementById('id_identifiers');
    if (!field || !window.scanButtons) return;
    window.scanButtons('[data-scan-locations]', {
        formats: ['qr_code'],
        keepOpen: true,
        onScan: (button, value) => window.addScannedLine(field, value),
    });
})();

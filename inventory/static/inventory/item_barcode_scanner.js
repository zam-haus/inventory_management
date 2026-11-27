// An item's barcode field (widgets.BarcodeListInput): its scan button adds each EAN code read, with its type, as a
// line "<code> <type>", e.g. "4006381333931 ean_13". Without a camera the button stays disabled and says why.
(() => {
    const init = () => window.scanButtons?.('[data-barcode-scan]', {
        formats: ['ean_13', 'ean_8'],
        keepOpen: true,
        onScan: (button, value, format) => window.addScannedLine(
            button.closest('.barcode-scan-group').querySelector('textarea'), value, `${value} ${format}`),
    });

    // The form media may come before the scanner scripts at the end of the page.
    if (document.readyState === 'loading') document.addEventListener('DOMContentLoaded', init);
    else init();
})();

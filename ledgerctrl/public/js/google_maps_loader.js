// Loads the Google Maps JS API (with Places) on demand. The key comes from
// site config (google_maps_api_key) via a whitelisted endpoint; it is never
// in the code. ledgerctrl.maps.load() resolves to window.google.maps, or to
// null when no key is set or the script can't load.
frappe.provide("ledgerctrl.maps");

ledgerctrl.maps.load = function () {
    if (window.google?.maps?.places) return Promise.resolve(window.google.maps);
    if (ledgerctrl.maps._promise) return ledgerctrl.maps._promise;

    ledgerctrl.maps._promise = frappe
        .xcall("ledgerctrl.ledgerctrl.api.maps_api.get_google_maps_config")
        .then(({ api_key } = {}) => {
            if (!api_key) return null;
            return new Promise((resolve) => {
                window.__ledgerctrlMapsReady = () => resolve(window.google.maps);
                const script = document.createElement("script");
                script.src =
                    "https://maps.googleapis.com/maps/api/js?key=" + encodeURIComponent(api_key) +
                    "&libraries=places&loading=async&callback=__ledgerctrlMapsReady";
                script.async = true;
                script.onerror = () => {
                    ledgerctrl.maps._promise = null; // allow a retry on the next form load
                    resolve(null);
                };
                document.head.appendChild(script);
            });
        })
        .catch(() => {
            ledgerctrl.maps._promise = null;
            return null;
        });
    return ledgerctrl.maps._promise;
};

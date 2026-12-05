/*
 * main.js - basic frontend interactions only.
 * (All business logic and validation happens server-side in Flask.)
 */
(function () {
    "use strict";

    document.addEventListener("DOMContentLoaded", function () {
        // Auto-hide flash alerts after a few seconds.
        document.querySelectorAll("#flash-messages .alert").forEach(function (alertEl) {
            setTimeout(function () {
                if (window.bootstrap && bootstrap.Alert) {
                    var bsAlert = bootstrap.Alert.getOrCreateInstance(alertEl);
                    bsAlert.close();
                }
            }, 6000);
        });

        // Keep number inputs from going negative / below min client-side
        // (server still re-validates everything).
        document.querySelectorAll('input[type="number"]').forEach(function (input) {
            input.addEventListener("change", function () {
                var min = parseFloat(input.getAttribute("min"));
                var max = parseFloat(input.getAttribute("max"));
                var val = parseFloat(input.value);
                if (!isNaN(min) && (isNaN(val) || val < min)) { input.value = min; }
                if (!isNaN(max) && !isNaN(val) && val > max) { input.value = max; }
            });
        });
    });
})();

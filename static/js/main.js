(function () {
    "use strict";

    window.LanChatUtils = {
        getCsrfToken: function () {
            const meta = document.querySelector('meta[name="csrf-token"]');
            return meta ? meta.getAttribute("content") : "";
        },
        formatFileSize: function (bytes) {
            if (typeof bytes !== "number" || Number.isNaN(bytes)) return "-";
            if (bytes < 1024) return bytes + " B";
            if (bytes < 1024 * 1024) return (bytes / 1024).toFixed(1) + " KB";
            return (bytes / (1024 * 1024)).toFixed(2) + " MB";
        },
    };

    document.addEventListener("DOMContentLoaded", function () {
        document.querySelectorAll("[data-copy-target]").forEach(function (btn) {
            btn.addEventListener("click", function () {
                const targetId = btn.getAttribute("data-copy-target");
                const target = document.getElementById(targetId);
                if (!target) return;
                const text = target.textContent.trim();
                if (navigator.clipboard && navigator.clipboard.writeText) {
                    navigator.clipboard.writeText(text).then(function () {
                        const prev = btn.textContent;
                        btn.textContent = "Copied";
                        setTimeout(function () {
                            btn.textContent = prev;
                        }, 1500);
                    });
                }
            });
        });

        // Auth tab switching on login page
        const tabButtons = document.querySelectorAll("[data-auth-tab]");
        tabButtons.forEach(function (btn) {
            btn.addEventListener("click", function () {
                const target = btn.getAttribute("data-auth-tab");
                tabButtons.forEach(function (b) {
                    b.classList.toggle("active", b === btn);
                });
                document.querySelectorAll("[data-auth-panel]").forEach(function (panel) {
                    panel.classList.toggle("hidden", panel.getAttribute("data-auth-panel") !== target);
                });
            });
        });

        // Admin DB table tab switching
        const dbTabs = document.querySelectorAll("[data-db-tab]");
        dbTabs.forEach(function (btn) {
            btn.addEventListener("click", function () {
                const target = btn.getAttribute("data-db-tab");
                dbTabs.forEach(function (b) {
                    b.classList.toggle("active", b === btn);
                });
                document.querySelectorAll("[data-db-panel]").forEach(function (panel) {
                    panel.classList.toggle("hidden", panel.getAttribute("data-db-panel") !== target);
                });
            });
        });
    });
})();

(function () {
    "use strict";

    document.addEventListener("DOMContentLoaded", function () {
        const monitorRoot = document.getElementById("network-monitor-page");
        if (!monitorRoot || typeof io === "undefined") {
            return;
        }

        const clientsBody = document.getElementById("connected-clients-body");
        const eventsBody = document.getElementById("network-events-body");
        const statConnections = document.getElementById("stat-connections");
        const statDisconnections = document.getElementById("stat-disconnections");
        const statMessages = document.getElementById("stat-messages");
        const statTransfers = document.getElementById("stat-transfers");
        const refreshBtn = document.getElementById("refresh-monitor-btn");

        function renderClients(clients) {
            if (!clientsBody) return;
            clientsBody.innerHTML = "";
            if (!clients || clients.length === 0) {
                const tr = document.createElement("tr");
                const td = document.createElement("td");
                td.colSpan = 4;
                td.textContent = "No active Socket.IO clients right now.";
                tr.appendChild(td);
                clientsBody.appendChild(tr);
                return;
            }
            clients.forEach(function (c) {
                const tr = document.createElement("tr");
                [c.username, c.client_ip, c.sid_short, c.connected_at].forEach(function (val) {
                    const td = document.createElement("td");
                    td.textContent = val;
                    tr.appendChild(td);
                });
                clientsBody.appendChild(tr);
            });
        }

        function createEventRow(ev) {
            const tr = document.createElement("tr");
            const typeTd = document.createElement("td");
            const badge = document.createElement("span");
            badge.className = "badge";
            badge.textContent = ev.event_type;
            typeTd.appendChild(badge);
            tr.appendChild(typeTd);

            [ev.username, ev.client_ip, ev.details, ev.size_display, ev.timestamp].forEach(function (val) {
                const td = document.createElement("td");
                td.textContent = val;
                tr.appendChild(td);
            });
            return tr;
        }

        function renderSnapshot(snapshot) {
            if (!snapshot) return;
            renderClients(snapshot.connected_clients);
            if (snapshot.stats) {
                if (statConnections) statConnections.textContent = snapshot.stats.total_connections;
                if (statDisconnections) statDisconnections.textContent = snapshot.stats.total_disconnections;
                if (statMessages) statMessages.textContent = snapshot.stats.total_messages;
                if (statTransfers) {
                    statTransfers.textContent = snapshot.stats.total_uploads + snapshot.stats.total_downloads;
                }
            }
            if (eventsBody && snapshot.events) {
                eventsBody.innerHTML = "";
                snapshot.events.slice(0, 100).forEach(function (ev) {
                    eventsBody.appendChild(createEventRow(ev));
                });
            }
        }

        const socket = io();
        socket.on("connect", function () {
            socket.emit("join_monitor");
        });

        socket.on("client_list_update", function (snapshot) {
            renderSnapshot(snapshot);
        });

        socket.on("network_event", function (ev) {
            if (!eventsBody || !ev) return;
            eventsBody.prepend(createEventRow(ev));
            while (eventsBody.children.length > 100) {
                eventsBody.removeChild(eventsBody.lastElementChild);
            }
            fetch("/api/network-monitor")
                .then(function (r) {
                    return r.ok ? r.json() : null;
                })
                .then(function (snap) {
                    if (snap && snap.stats) {
                        if (statConnections) statConnections.textContent = snap.stats.total_connections;
                        if (statDisconnections) statDisconnections.textContent = snap.stats.total_disconnections;
                        if (statMessages) statMessages.textContent = snap.stats.total_messages;
                        if (statTransfers) {
                            statTransfers.textContent = snap.stats.total_uploads + snap.stats.total_downloads;
                        }
                    }
                })
                .catch(function () {});
        });

        if (refreshBtn) {
            refreshBtn.addEventListener("click", function () {
                fetch("/api/network-monitor")
                    .then(function (r) {
                        return r.json();
                    })
                    .then(renderSnapshot)
                    .catch(function () {});
            });
        }
    });
})();

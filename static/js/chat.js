(function () {
    "use strict";

    document.addEventListener("DOMContentLoaded", function () {
        const chatRoot = document.getElementById("chat-workspace");
        if (!chatRoot || typeof io === "undefined") {
            return;
        }

        const mode = chatRoot.dataset.mode; // "private" or "group"
        const currentUserId = parseInt(chatRoot.dataset.currentUserId, 10);
        const peerId = chatRoot.dataset.peerId ? parseInt(chatRoot.dataset.peerId, 10) : null;
        const groupId = chatRoot.dataset.groupId ? parseInt(chatRoot.dataset.groupId, 10) : null;

        const messagesContainer = document.getElementById("chat-messages");
        const messageForm = document.getElementById("message-form");
        const messageInput = document.getElementById("message-input");
        const fileForm = document.getElementById("file-upload-form");
        const fileInput = document.getElementById("file-input");
        const chatAlert = document.getElementById("chat-alert");

        function showChatAlert(msg) {
            if (!chatAlert) return;
            chatAlert.textContent = msg;
            chatAlert.classList.remove("hidden");
            setTimeout(function () {
                chatAlert.classList.add("hidden");
            }, 4500);
        }

        function scrollToBottom() {
            if (messagesContainer) {
                messagesContainer.scrollTop = messagesContainer.scrollHeight;
            }
        }

        function buildMessageElement(msg) {
            const isOwn = msg.sender_id === currentUserId;
            const row = document.createElement("div");
            row.className = "msg-row " + (isOwn ? "own" : "other");
            row.dataset.msgId = msg.id;

            const meta = document.createElement("div");
            meta.className = "msg-meta";
            if (mode === "private" && msg.receiver_username) {
                meta.textContent = msg.sender_username + " -> " + msg.receiver_username + " | " + msg.created_at;
            } else {
                meta.textContent = msg.sender_username + " | " + msg.created_at;
            }

            const bubble = document.createElement("div");
            bubble.className = "msg-bubble";

            const body = document.createElement("div");
            body.textContent = msg.content;
            bubble.appendChild(body);

            if (msg.file) {
                const fileBox = document.createElement("div");
                fileBox.className = "file-attachment";

                const fileMeta = document.createElement("span");
                fileMeta.textContent =
                    msg.file.original_filename + " (" + window.LanChatUtils.formatFileSize(msg.file.file_size) + ")";

                const downloadLink = document.createElement("a");
                downloadLink.className = "btn btn-sm";
                downloadLink.href = "/files/download/" + msg.file.id;
                downloadLink.textContent = "Download";

                fileBox.appendChild(fileMeta);
                fileBox.appendChild(downloadLink);
                bubble.appendChild(fileBox);
            }

            row.appendChild(meta);
            row.appendChild(bubble);
            return row;
        }

        function appendMessageIfNew(msg) {
            if (!messagesContainer) return;
            if (messagesContainer.querySelector('[data-msg-id="' + msg.id + '"]')) {
                return;
            }
            const emptyHint = document.getElementById("empty-chat-hint");
            if (emptyHint) {
                emptyHint.remove();
            }
            messagesContainer.appendChild(buildMessageElement(msg));
            scrollToBottom();
        }

        scrollToBottom();

        const socket = io();

        socket.on("connect", function () {
            if (mode === "private" && peerId) {
                socket.emit("join_private", { peer_id: peerId });
            } else if (mode === "group" && groupId) {
                socket.emit("join_group", { group_id: groupId });
            }
        });

        socket.on("chat_error", function (data) {
            if (data && data.error) {
                showChatAlert(data.error);
            }
        });

        socket.on("user_status_changed", function (data) {
            if (!data) return;
            document.querySelectorAll('[data-user-dot="' + data.user_id + '"]').forEach(function (dot) {
                dot.classList.toggle("online", !!data.is_online);
                dot.classList.toggle("offline", !data.is_online);
            });
            document.querySelectorAll('[data-user-status-text="' + data.user_id + '"]').forEach(function (lbl) {
                lbl.textContent = data.is_online ? "Online" : "Offline";
            });
        });

        socket.on("private_message", function (msg) {
            if (mode !== "private") return;
            const belongsToActiveChat =
                peerId &&
                ((msg.sender_id === currentUserId && msg.receiver_id === peerId) ||
                    (msg.sender_id === peerId && msg.receiver_id === currentUserId));

            if (belongsToActiveChat) {
                appendMessageIfNew(msg);
                if (msg.sender_id === peerId) {
                    socket.emit("mark_private_read", { peer_id: peerId });
                }
            } else if (msg.receiver_id === currentUserId) {
                const badge = document.querySelector('[data-unread-badge="' + msg.sender_id + '"]');
                if (badge) {
                    const current = parseInt(badge.textContent || "0", 10) || 0;
                    badge.textContent = String(current + 1);
                    badge.classList.remove("hidden");
                }
            }
        });

        socket.on("group_message", function (msg) {
            if (mode !== "group" || !groupId) return;
            if (msg.group_id === groupId) {
                appendMessageIfNew(msg);
            }
        });

        if (messageForm && messageInput) {
            messageForm.addEventListener("submit", function (e) {
                e.preventDefault();
                const text = messageInput.value.trim();
                if (!text) return;

                if (mode === "private" && peerId) {
                    socket.emit("private_message", { receiver_id: peerId, content: text });
                    messageInput.value = "";
                } else if (mode === "group" && groupId) {
                    socket.emit("group_message", { group_id: groupId, content: text });
                    messageInput.value = "";
                }
            });
        }

        if (fileForm && fileInput) {
            fileForm.addEventListener("submit", async function (e) {
                e.preventDefault();
                if (!fileInput.files || fileInput.files.length === 0) {
                    showChatAlert("Please select a file first.");
                    return;
                }

                const formData = new FormData();
                formData.append("file", fileInput.files[0]);
                formData.append("target_type", mode);
                formData.append("target_id", String(mode === "private" ? peerId : groupId));
                formData.append("csrf_token", window.LanChatUtils.getCsrfToken());

                try {
                    const response = await fetch("/files/upload", {
                        method: "POST",
                        headers: {
                            "X-CSRF-Token": window.LanChatUtils.getCsrfToken(),
                        },
                        body: formData,
                    });
                    const payload = await response.json();
                    if (!response.ok) {
                        showChatAlert(payload.error || "File upload failed.");
                        return;
                    }
                    if (payload.message) {
                        appendMessageIfNew(payload.message);
                    }
                    fileForm.reset();
                } catch (_err) {
                    showChatAlert("Network error during file upload.");
                }
            });
        }
    });
})();

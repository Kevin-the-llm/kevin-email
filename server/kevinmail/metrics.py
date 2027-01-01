"""metrics.py -- every Prometheus metric name the service exports.

SHARED CONTRACT: dashboards and alert rules are written against these
names. Add a name here before using it, and rename one only together with
the dashboards and alerts that use it.

Labels never carry addresses, subjects, words or raw ids. account labels are
the account's short id (a_xxx), which means nothing outside the service.
The owner column says which part of the service emits it.
"""

# name: (type, labels, owner, help)
METRICS = {
    "kevinmail_idle_heartbeat_seconds": ("gauge", ["account"], "sync",
        "Unix time the IDLE loop last proved it was alive."),
    "kevinmail_last_message_seconds": ("gauge", ["account"], "sync",
        "Unix time the newest message arrived."),
    "kevinmail_imap_login_total": ("counter", ["account", "result"], "sync",
        "IMAP logins by result: ok, refused, error."),
    "kevinmail_imap_reconnect_total": ("counter", ["account"], "sync",
        "IMAP reconnects."),
    "kevinmail_tls_group_info": ("gauge", ["account", "group"], "sync",
        "1 for the key exchange negotiated with the provider."),
    "kevinmail_pq_connections_total": ("counter", ["leg"], "sync",
        "Connections that negotiated a post-quantum hybrid group (leg: imap, smtp)."),
    "kevinmail_sync_messages_total": ("counter", ["account"], "sync",
        "Messages fetched and stored."),
    "kevinmail_bridge_up": ("gauge", [], "sync",
        "1 when Proton Bridge answers (0 until Proton is built)."),
    "kevinmail_store_bytes": ("gauge", [], "store",
        "Size of the store on disk."),
    "kevinmail_index_lag_messages": ("gauge", [], "store",
        "Messages stored but not yet in the search index."),
    "kevinmail_kevin_request_seconds": ("histogram", ["feature"], "kevin",
        "Time Kevin took: summary, replies, write, proofread, screen, triage, follow_up, ask, "
        "briefing, crash."),
    "kevinmail_kevin_failures_total": ("counter", ["feature", "reason"], "kevin",
        "Kevin calls that failed: busy, timeout, error, refused_output."),
    "kevinmail_kevin_queue_depth": ("gauge", [], "kevin",
        "Background jobs waiting for the GPU."),
    "kevinmail_injection_score": ("histogram", [], "kevin",
        "Injection score of each message checked."),
    "kevinmail_quarantined_total": ("counter", [], "kevin",
        "Messages too hostile to show Kevin."),
    "kevinmail_spam_verdict_total": ("counter", ["verdict"], "kevin",
        "Kevin's verdicts: ok, spam, phishing, none (phishing the person's level lets through)."),
    "kevinmail_verdict_overruled_total": ("counter", ["from_verdict", "to_verdict"], "api",
        "A person overruled Kevin (false alarms to tune)."),
    "kevinmail_http_requests_total": ("counter", ["route", "code"], "api",
        "API requests by route template and status code."),
    "kevinmail_sender_logo_lookups_total": ("counter", ["result"], "api",
        "Sender logo (BIMI) lookups by result: found, no_record, no_certificate, "
        "not_enforced, not_verified, unsafe_svg, failed."),
    "kevinmail_debug_reports_total": ("counter", ["reason"], "api",
        "Debug reports the app sent, by reason: manual, crash."),
    "kevinmail_http_request_seconds": ("histogram", ["route"], "api",
        "API latency by route template."),
    "kevinmail_image_fetches_total": ("counter", ["kind", "result"], "api",
        "Pictures the app asked for (kind: remote, inline) by result: ok, or why not."),
    "kevinmail_event_streams": ("gauge", [], "api",
        "Open /v1/events connections."),
    "kevinmail_client_pq_total": ("counter", ["post_quantum"], "api",
        "API requests by whether the client's TLS group was post-quantum."),
}

"""schema.py -- the store's tables and their migrations.

PRAGMA user_version is the schema version. MIGRATIONS[n] takes version n to
n+1; add new steps at the end and never edit one that has shipped. A store
newer than this code refuses to open rather than guess.

What is readable in the file, and what is not:
  readable  opaque ids, owner ids, dates, flags, counts, folder roles,
            Kevin's verdict word, settings (no mail words in them).
  sealed    everything that came from mail: subjects, addresses, names,
            bodies, snippets, label and folder names, raw messages
            (attachments inside), account details and passwords.
  blinded   search words, label names, Message-IDs, contacts, image senders, blocked
            senders, unsubscribed lists: HMAC tokens that can be matched but not read.

What the blind index still gives away to someone holding the file: which
messages share a word (per owner, no order or positions), and so word
frequencies. Someone who mailed known text before the copy was taken can
learn which other messages contain those words, not what else they say.
Spam and phishing are never indexed, to make that harder.
"""

# Role bits for messages and threads.
INBOX, SENT, DRAFTS, TRASH, SPAM, KEVIN_SPAM, ARCHIVE = 1, 2, 4, 8, 16, 32, 64
DEAD = TRASH | SPAM | KEVIN_SPAM

ROLE_BITS = {"inbox": INBOX, "sent": SENT, "drafts": DRAFTS, "trash": TRASH,
             "spam": SPAM, "kevin_spam": KEVIN_SPAM, "archive": ARCHIVE}

# System labels and what they mean: the parser gives plain words (inbox,
# sent, drafts, trash, spam); raw X-GM-LABELS use backslash names.
LABEL_BITS = {"inbox": INBOX, "sent": SENT, "drafts": DRAFTS, "trash": TRASH, "spam": SPAM,
              "\\inbox": INBOX, "\\sent": SENT, "\\draft": DRAFTS, "\\drafts": DRAFTS,
              "\\trash": TRASH, "\\spam": SPAM, "\\junk": SPAM, "kevin/spam": KEVIN_SPAM}

MIGRATIONS = [
    # 0 -> 1: everything for the first release.
    """
    CREATE TABLE meta (k TEXT PRIMARY KEY, v BLOB NOT NULL);

    CREATE TABLE accounts (
        id TEXT PRIMARY KEY, owner_id TEXT NOT NULL,
        data BLOB NOT NULL, password BLOB NOT NULL);
    CREATE INDEX accounts_owner ON accounts (owner_id);

    CREATE TABLE folders (
        account_id TEXT NOT NULL, fkey TEXT NOT NULL, pos INTEGER NOT NULL,
        role TEXT NOT NULL, data BLOB NOT NULL,
        PRIMARY KEY (account_id, fkey));

    CREATE TABLE sync_state (
        account_id TEXT NOT NULL, fkey TEXT NOT NULL,
        uidvalidity INTEGER NOT NULL, last_uid INTEGER NOT NULL,
        PRIMARY KEY (account_id, fkey));

    CREATE TABLE messages (
        rowid INTEGER PRIMARY KEY,
        id TEXT NOT NULL UNIQUE, account_id TEXT NOT NULL, owner_id TEXT NOT NULL,
        thread_id TEXT NOT NULL, fkey TEXT NOT NULL, uid INTEGER NOT NULL,
        date INTEGER NOT NULL, seen INTEGER NOT NULL, starred INTEGER NOT NULL,
        has_att INTEGER NOT NULL, roles INTEGER NOT NULL, msgid_key TEXT,
        indexed INTEGER NOT NULL DEFAULT 0,
        content_key TEXT NOT NULL,
        folder BLOB NOT NULL, head BLOB NOT NULL, body BLOB NOT NULL,
        raw BLOB NOT NULL, labels BLOB NOT NULL);
    CREATE INDEX messages_thread ON messages (thread_id, date);
    CREATE INDEX messages_folder ON messages (account_id, fkey);
    CREATE INDEX messages_msgid ON messages (msgid_key);
    CREATE INDEX messages_owner_date ON messages (owner_id, date, rowid);

    CREATE TABLE msg_labels (mrow INTEGER NOT NULL, lkey TEXT NOT NULL,
                             PRIMARY KEY (mrow, lkey));
    CREATE INDEX msg_labels_key ON msg_labels (lkey);
    CREATE TABLE msg_refs (mrow INTEGER NOT NULL, rkey TEXT NOT NULL);
    CREATE INDEX msg_refs_key ON msg_refs (rkey);
    CREATE INDEX msg_refs_row ON msg_refs (mrow);

    CREATE TABLE threads (
        id TEXT PRIMARY KEY, owner_id TEXT NOT NULL, account_id TEXT NOT NULL,
        last_date INTEGER NOT NULL, count INTEGER NOT NULL, alive INTEGER NOT NULL,
        roles INTEGER NOT NULL, roles_alive INTEGER NOT NULL,
        unread INTEGER NOT NULL, starred INTEGER NOT NULL, has_att INTEGER NOT NULL,
        alive_unread INTEGER NOT NULL, alive_starred INTEGER NOT NULL,
        prank INTEGER NOT NULL, summary BLOB NOT NULL);
    CREATE INDEX threads_date ON threads (owner_id, last_date, id);
    CREATE INDEX threads_rank ON threads (owner_id, prank, last_date, id);

    CREATE TABLE marks (message_id TEXT PRIMARY KEY, verdict TEXT NOT NULL,
                        data BLOB NOT NULL);
    CREATE TABLE triage (thread_id TEXT PRIMARY KEY, priority TEXT NOT NULL,
                         data BLOB NOT NULL);
    CREATE TABLE contacts (owner_id TEXT NOT NULL, ckey TEXT NOT NULL,
                           trusted INTEGER NOT NULL, addr BLOB NOT NULL,
                           PRIMARY KEY (owner_id, ckey));
    CREATE TABLE settings (owner_id TEXT PRIMARY KEY, data TEXT NOT NULL);

    -- One sorted SET of blind tokens per message (words "w:", prefixes "p:",
    -- sender "f:", told apart by the HMAC scope). detail=none keeps no
    -- positions, so word order can't be read back; phrases are checked on
    -- the decrypted message. Contentless: FTS5 keeps no copy.
    CREATE VIRTUAL TABLE fts USING fts5 (
        t, content='', contentless_delete=1, detail=none, tokenize='unicode61');
    """,
    # 1 -> 2: senders whose remote pictures load without asking. Kept apart
    # from contacts, which also feed the spam check.
    """
    CREATE TABLE image_senders (owner_id TEXT NOT NULL, ckey TEXT NOT NULL,
                                addr BLOB NOT NULL, PRIMARY KEY (owner_id, ckey));
    """,
    # 2 -> 3: checked mail that still has to go to Kevin's inbox (memory/feed.py).
    """
    CREATE TABLE memory_queue (message_id TEXT PRIMARY KEY, owner_id TEXT NOT NULL,
                               change TEXT NOT NULL);
    """,
    # 3 -> 4: what To suggestions need. last_sent is 0 for a sender the person
    # only trusted and never wrote to.
    """
    ALTER TABLE contacts ADD COLUMN last_sent INTEGER NOT NULL DEFAULT 0;
    ALTER TABLE contacts ADD COLUMN name BLOB;
    """,
    # 4 -> 5: sends that came with an Idempotency-Key, so a second try does not
    # send twice. No address and no words: only ids.
    """
    CREATE TABLE sends (owner_id TEXT NOT NULL, key TEXT NOT NULL,
                        state TEXT NOT NULL, message_id TEXT, thread_id TEXT,
                        at INTEGER NOT NULL, PRIMARY KEY (owner_id, key));
    """,
    # 5 -> 6: mail with a calendar file that Kevin Calendar still has to see
    # (invitations/feed.py).
    """
    CREATE TABLE calendar_queue (message_id TEXT PRIMARY KEY, owner_id TEXT NOT NULL);
    """,
    # 6 -> 7: what Kevin said about sent mail that nobody answered (nudges.py).
    """
    CREATE TABLE follow_ups (message_id TEXT PRIMARY KEY, owner_id TEXT NOT NULL,
                             data BLOB NOT NULL);
    """,
    # 7 -> 8: mail the home server sends later (outbox.py). content is the
    # message, and is emptied once it went out.
    """
    CREATE TABLE outbox (id TEXT PRIMARY KEY, owner_id TEXT NOT NULL,
                         account_id TEXT NOT NULL, send_at INTEGER NOT NULL,
                         state TEXT NOT NULL, tries INTEGER NOT NULL,
                         is_scheduled INTEGER NOT NULL, details BLOB NOT NULL,
                         content BLOB NOT NULL);
    CREATE INDEX outbox_state ON outbox (state, send_at);
    """,
    # 8 -> 9: threads that are away until a time (snooze.py). woke_at is when
    # one came back, and stays: it keeps the thread at that place in the lists.
    """
    CREATE TABLE snoozes (thread_id TEXT PRIMARY KEY, owner_id TEXT NOT NULL,
                          account_id TEXT NOT NULL, until INTEGER NOT NULL,
                          woke_at INTEGER);
    """,
    # 9 -> 10: threads whose new answers skip the inbox (mutes.py).
    """
    CREATE TABLE mutes (thread_id TEXT PRIMARY KEY, owner_id TEXT NOT NULL,
                        account_id TEXT NOT NULL);
    """,
    # 10 -> 11: blocked senders, lists the person left, and which messages are
    # list mail (NULL in mail from before, see note_list_mail).
    """
    CREATE TABLE blocked_senders (owner_id TEXT NOT NULL, ckey TEXT NOT NULL,
                                  addr BLOB NOT NULL, blocked_at INTEGER NOT NULL,
                                  PRIMARY KEY (owner_id, ckey));
    CREATE TABLE unsubscribed (owner_id TEXT NOT NULL, account_id TEXT NOT NULL,
                               ckey TEXT NOT NULL, addr BLOB NOT NULL,
                               unsubscribed_at INTEGER NOT NULL,
                               PRIMARY KEY (owner_id, account_id, ckey));
    ALTER TABLE messages ADD COLUMN is_list_mail INTEGER;
    """,
]

VERSION = len(MIGRATIONS)

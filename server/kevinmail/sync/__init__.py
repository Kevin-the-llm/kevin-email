"""Sync. The background loop per account, the RFC 822 parser (Parser),
and Mailbox (actions a person asked for, applied at the provider then the
store). Calls the NewMessageHook for each new message.
"""

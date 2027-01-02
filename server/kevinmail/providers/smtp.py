"""smtp.py -- send one message over SMTP with TLS (465 direct, or STARTTLS).

Plain-text SMTP is never used: port 25 and any server without STARTTLS are
refused. Every login goes through the same LoginGuard as IMAP.
"""
from __future__ import annotations

import smtplib
import ssl
from typing import Callable

from ..interfaces import LoginFailed, MaybeSent, ProviderError, Refused
from ..logjson import log
from ..models import Account
from . import tls
from .google import GoogleLogin
from .guard import GUARD, LoginGuard

TIMEOUT = 60
LINE_BROKE = "The connection broke while sending. Look in Sent."
MAX_BYTES = 25 * 1024 * 1024     # Gmail's limit; the API answers 413 above it


class TooLarge(Refused):
    """Over 25 MB."""


def _no(codes: list[int], words: str) -> ProviderError:
    """The error for a server's no. 4xx means "not now", 5xx means never."""
    if all(code >= 500 for code in codes):
        return Refused(words)
    return ProviderError(words)


def _pinned(cls, addr: str):
    """cls, but its TCP connection goes to addr. TLS still checks the host
    name given to connect() (smtplib keeps it as _host)."""
    class Pinned(cls):
        def _get_socket(self, host, port, timeout):
            return super()._get_socket(addr, port, timeout)
    return Pinned


def _log_in_with_google(s: smtplib.SMTP, account: Account, google_login: GoogleLogin) -> None:
    """AUTH XOAUTH2. A refusal comes as a challenge, which needs an empty
    answer before Google says 535."""
    def answer(challenge: bytes | None = None) -> str:
        if challenge:
            return ""
        return google_login.xoauth2(account.username)
    s.ehlo_or_helo_if_needed()
    s.auth("XOAUTH2", answer)


def send(account: Account, password: str, rfc822: bytes, recipients: list[str],
         ctx: ssl.SSLContext | None = None, guard: LoginGuard = GUARD,
         gmail: bool = False, on_group: Callable[[str | None], None] | None = None,
         smtp_ssl=smtplib.SMTP_SSL, smtp_plain=smtplib.SMTP, addr: str | None = None,
         google_login: GoogleLogin | None = None) -> None:
    """addr: the address hosts.py checked; connect there, verify the name.
    google_login: sign in with it instead of the password."""
    if addr:
        smtp_ssl, smtp_plain = _pinned(smtp_ssl, addr), _pinned(smtp_plain, addr)
    if len(rfc822) > MAX_BYTES:
        raise TooLarge("The message is over 25 MB.")
    if not recipients:
        raise ProviderError("The message has nobody to go to.")
    if not account.smtp_host:
        raise ProviderError("This account has no outgoing mail server.")
    ctx = ctx or tls.context()
    guard.check(account.id, password)
    try:
        if account.smtp_port == 465:
            s = smtp_ssl(account.smtp_host, account.smtp_port, context=ctx, timeout=TIMEOUT)
        else:
            s = smtp_plain(account.smtp_host, account.smtp_port, timeout=TIMEOUT)
            s.ehlo()
            if not s.has_extn("starttls"):
                s.close()
                raise ProviderError("The outgoing mail server does not offer encryption.")
            s.starttls(context=ctx)
            s.ehlo()
    except (OSError, smtplib.SMTPException) as e:
        if isinstance(e, ProviderError):
            raise
        raise ProviderError("Could not reach the outgoing mail server.") from e
    try:
        group = tls.negotiated_group(s.sock, account.smtp_host, account.smtp_port, ctx, addr)
        if on_group:
            on_group(group)
        guard.before(account.id, password, "smtp")
        try:
            if google_login is not None:
                _log_in_with_google(s, account, google_login)
            else:
                s.login(account.username, password.replace(" ", "") if gmail else password)
        except smtplib.SMTPAuthenticationError as e:
            if e.smtp_code != 535:
                # e.g. Gmail's "454 4.7.0 Too many login attempts": the
                # password may be fine. Back off; never lock the account.
                log("smtp_login_unavailable", account=account.id, code=e.smtp_code)
                raise ProviderError("The outgoing mail server can't sign in right now.") from e
            if google_login is not None and not google_login.refused_for_good():
                log("smtp_access_token_ended", account=account.id)
                raise ProviderError("Google's login needs a new start. Try again.") from e
            guard.refused(account.id, password)
            log("smtp_login_refused", account=account.id)
            raise LoginFailed("The outgoing mail server refused the password.") from e
        guard.ok(account.id)
        try:
            refused = s.sendmail(account.email, recipients, rfc822)
        except smtplib.SMTPRecipientsRefused as e:
            codes = [code for code, _ in e.recipients.values()]
            raise _no(codes, "The mail server would not take any of the addresses.") from e
        except smtplib.SMTPDataError as e:
            raise _no([e.smtp_code], "The mail server would not take the message.") from e
        except smtplib.SMTPServerDisconnected as e:
            # The server can have taken it and lost the line before it said so.
            raise MaybeSent(LINE_BROKE) from e
        except smtplib.SMTPException:
            raise                    # a clear no, handled below
        except OSError as e:
            raise MaybeSent(LINE_BROKE) from e
        if refused:
            log("smtp_some_refused", account=account.id, count=len(refused))
        log("smtp_sent", account=account.id, recipients=len(recipients),
            tls_group=group or "unknown")
    except (OSError, smtplib.SMTPException) as e:
        raise ProviderError("The outgoing mail server dropped the connection.") from e
    finally:
        try:
            s.quit()
        except Exception:  # noqa: BLE001
            pass

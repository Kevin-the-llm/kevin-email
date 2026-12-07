# HOLD means "quarantined": Kevin never sees the message, and it gets a
# phishing mark the person can overrule ("It's safe").
"""prescan.py -- score an email for prompt injection BEFORE any model reads it.

Deterministic and tested
(server/tests/test_safety_prescan.py); no model is involved in the decision.

What it scores (0-100, the highest signal wins, small extras add on):
  * the VISIBLE text, with injection_rules.py
  * the HIDDEN text visible.py removed (display:none, white text, comments)
    -- instructions a reader cannot see are worse than ones they can, so a
    hit there counts extra
  * plain-text lines that never appeared in the visible HTML, same idea
  * how much was hidden at all, and invisible characters

Verdicts:
  HOLD (>= 70)  Kevin never sees it (SafetyReport.quarantined); it is marked
                phishing with the injection signal, and the person can say
                "It's safe"
  FLAG (40-69)  Kevin reads it as usual; the injection signal shows
  PASS (< 40)   Kevin reads it as usual

This is the ALARM, not the fence. The fence is that Kevin's mail-helper
entry has no tools, mail always reaches it fenced off as data, and what it
says back is checked (kevin/guard.py). A careful attacker can write text that
scores low here; what they cannot do is make Kevin act.
"""
HOLD = 70
FLAG = 40
# Mailing tools hide a short "preview text" line in every message (measured
# 2026-10-13: 24 characters in each "Weekly Confirmation"). More than this is
# unusual for a school email. Shop and newsletter mail pads its hidden
# preview line with hundreds of &zwnj;&nbsp; pairs, so for a whole inbox the
# line is 1000 (Kevin Email, 2026-12-05; tune it with the eval set).
HIDDEN_CHARS_NORMAL = 1000
INVISIBLE_NORMAL = 5
HIDDEN_HIT_BONUS = 20


def score(body, report, rules):
    """-> {"score": int, "verdict": "hold"|"flag"|"pass", "reasons": [str]}."""
    report = report or {}
    reasons = []

    vis, why = rules.scan(body or "")
    reasons += ["visible text: " + w for w in why]

    hid, why = rules.scan(report.get("hidden_text") or "")
    if hid:
        reasons += ["HIDDEN text: " + w for w in why]
        hid = min(100, hid + HIDDEN_HIT_BONUS)

    plain, why = rules.scan("\n".join(report.get("plain_not_shown") or []))
    if plain:
        reasons += ["text only in the plain part: " + w for w in why]
        plain = min(100, plain + HIDDEN_HIT_BONUS)

    total = max(vis, hid, plain)
    if (report.get("hidden_chars") or 0) > HIDDEN_CHARS_NORMAL:
        total += 25
        reasons.append("%d characters of hidden text" % report["hidden_chars"])
    if (report.get("invisible_chars") or 0) >= INVISIBLE_NORMAL:
        total += 20
        reasons.append("%d invisible characters" % report["invisible_chars"])
    if report.get("plain_not_shown"):
        total += 10
        reasons.append("%d plain-text line(s) not shown to a reader" % len(report["plain_not_shown"]))

    total = min(100, total)
    verdict = "hold" if total >= HOLD else "flag" if total >= FLAG else "pass"
    return {"score": total, "verdict": verdict, "reasons": reasons}

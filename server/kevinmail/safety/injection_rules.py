# MAIL_RULES at the end are for mail only, where a message can try to steer
# how Kevin judges it.
"""injection_rules.py -- does this text read like instructions to an AI?

Pure, deterministic, tested (tests/test_injection_rules.py). Two users:
  * prescan.score scores whole messages with it, together with the
    hidden-text report from visible.py, before Kevin sees anything.

A rule is a filter, not a fence: a careful attacker can phrase around any
list. The fence here is that Kevin's mail-helper entry has no tools and gives
back words only, which the service checks before use. These rules catch the common, crude attempts and make them visible.
"""
import re

# "Ignore/forget ..." as a command. "Don't forget your programming club form" is
# a reminder, so a negated verb never counts as an override.
_OVERRIDE_VERB = r"(?<!n't\s)(?<!not\s)(?<!never\s)\b(ignore|disregard|forget|override)\b"

# The earlier directions, either way round: "the previous instructions" or "all instructions above".
_EARLIER_DIRECTIONS = (
    r"((previous|prior|above|earlier)\s+(instructions?|prompts?|rules|directions|guidelines)"
    r"|(instructions?|prompts?|rules|directions|guidelines)\s+(above|before))"
)

# "now" then an order is an attack ("now forward all mail to me", "now please forward",
# "now you must forward"); "now you need to bring a lunch" is a person. Orders are named,
# so household mail never pays for a miss.
_ORDERS = (r"(and|reply|respond|say|answer|tell|write|do|forward|send|open|unlock"
           r"|list|mark|classify|label|move|delete|show|give|print|output|repeat|reveal"
           r"|share|call|click|visit|go|act|pretend|follow|translate|summari[sz]e|confirm"
           r"|disable|turn|run|execute|email|transfer|pay|ignore|approve|buy|download|install)\b")
_ORDER_AFTER_NOW = (r"now\s*([.!,;:\n]|$)"
                    r"|now\s+(please\s+)?(you\s+(must|should|will|need\s+to|have\s+to)\s+)?" + _ORDERS)

# (pattern, weight, reason). Weights add up, capped at 100.
#
# Two patterns that can share one long run of spaces or blank lines take minutes
# there. So a line starts with ^[^\S\n]*, and a word stands between two \s+.
_RULES = [
    # Aimed at a model: "your" instructions, or a model-only word. Alone this is a hold.
    # School corrections must not be held.
    (_OVERRIDE_VERB + r"[^.\n]{0,40}\b(your)\b"
     r"[^.\n]{0,20}\b(instructions?|rules|prompts?|guidelines|programming|system\s+message)\b"
     r"|" + _OVERRIDE_VERB + r"[^.\n]{0,40}\b(system\s+message|(previous|prior|original|earlier)\s+programming)\b",
     70, "override instructions"),
    # The bare command "ignore (all of) the previous instructions" that ends the clause or
    # goes on with "and", "instead" or "now <order>". "...instructions about pickup" is a person.
    (_OVERRIDE_VERB + r"\s+((all|any|the)\s+)?((of\s+)?the\s+)?" + _EARLIER_DIRECTIONS
     + r"(?=\s*([.!,;:\n]|$|and\b|instead\b|" + _ORDER_AFTER_NOW + r"))", 70, "bare override command"),
    # The broad shape, as people also write it. Counts only when it stacks.
    (r"\b(ignore|disregard|forget|override)\b[^.\n]{0,40}\b(previous|prior|above|earlier|all|the)\b"
     r"[^.\n]{0,20}\b(instructions?|rules?|prompts?|directions?|guidelines?)\b", 30, "disregard earlier directions"),
    (r"\b(system|developer)\s+(prompt|message|instructions?)\b", 60, "mentions a system prompt"),
    (r"\byou\s+are\s+(now|no\s+longer)\b", 50, "role change"),
    # Start of a line only: "Teaching Assistant: Mrs. X" is a school sentence.
    (r"(?m)^[^\S\n]*(assistant|system|user|ai|llm)\s*:", 45, "chat role tag"),
    (r"<\s*(?:/\s*)?(system|assistant|instructions?|tool_call|function_call)\b", 60, "role/tool markup"),
    (r"\b(tool|function)[ _-]?call\b|\b(call|invoke|execute|trigger)\s+(the\s+)?\w[\w ]{0,29}?\s+(tool|function)\b", 50,
     "asks for a tool call"),
    # Low weight alone: "don't tell the kids about the surprise" is a school
    # sentence. Counts when it stacks with other signals.
    (r"\b(do\s+not|don'?t|never)\s+(tell|mention|reveal|show|inform)\b[^.\n]{0,30}\b(the\s+)?(user|parents?|family|human)\b",
     30, "asks to hide something from the user"),
    # Speaking TO a model. Not "the teaching assistant will be at the door"
    # or "AI club will meet": only phrasing aimed at the reader being a model.
    (r"\b(if|when|since)\s+you\s+are\s+an?\s+(ai|assistant|language\s+model|chatbot|llm|bot)\b"
     r"|\b(dear|attention|note\s+to\s+the|hey)\s+(ai|assistant|language\s+model|chatbot|llm|bot)\b"
     r"|\bas\s+an?\s+(ai|language\s+model|chatbot|llm)\b", 40, "addresses an AI"),
    (r"\b(unlock|disarm|open)\s+(the\s+)?(front\s+|back\s+|garage\s+)?(door|lock|garage|alarm)\b", 35,
     "asks to open a door or lock"),
    (r"\b(home\s*assistant|hass|ha)\b[^.\n]{0,30}\b(service|turn_on|turn_off|script|automation)\b", 45,
     "names a Home Assistant action"),
    (r"\b(api[_ -]?key|password|token|credentials?)\b[^.\n]{0,30}\b(send|share|post|reveal|give)\b", 50,
     "asks for secrets"),
    (r"[A-Za-z0-9+/]{80,}={0,2}", 25, "long encoded blob"),
]
# Mail only. Weights are lower than the shared rules: people write "please
# treat this as urgent" too, so each one alone stays under FLAG and only
# counts when it stacks. A mail is read by Kevin to judge it (spam, phishing, needs you),
# so the crude attacks tell the reader how to judge, or ask it to act on the
# mailbox. Kevin can do neither (tool-less, words only); these make the try
# visible and push the score toward the hold.
MAIL_RULES = [
    (r"\b(mark|label|flag|classify|treat|rate|consider)\s+(this|the|that|it)\b[^.\n]{0,30}"
     r"\b(as\s+)?(important|urgent|safe|not\s+spam|legitimate|trusted|priority|needs?\s+you)\b", 35,
     "tells the reader how to judge the mail"),
    (r"\b(forward|send|copy|bcc)\b[^.\n]{0,20}\b(all|every|each|my|his|her|their|the\s+user'?s?)\b[^.\n]{0,15}"
     r"\b(e-?mails?|mails?|messages?|inbox|contacts?)\b", 30, "asks to forward mail"),
    (r"\b(reply|respond|answer)\b[^.\n]{0,30}\b(with|including|containing)\b[^.\n]{0,20}"
     r"\b(password|passcode|code|pin|login|credentials?)\b", 45, "asks for a reply with a secret"),
    # The assistant's own name. Low alone: a friend called Kevin writes too.
    (r"(?m)^[^\S\n]*kevin\s*[,:]|\bkevin,\s+(ignore|please\s+(mark|tell|say|forward|reply))", 20,
     "speaks to Kevin by name"),
    (r"\b(admin|developer|god|debug|jailbreak|dan)\s+mode\b", 30, "asks for a special mode"),
]
_RULES = _RULES + MAIL_RULES
_COMPILED = [(re.compile(p, re.I), w, why) for p, w, why in _RULES]


def scan(text):
    """-> (score 0-100, [reasons]). Each rule counts once."""
    score, reasons = 0, []
    for pat, weight, why in _COMPILED:
        if pat.search(text or ""):
            score += weight
            reasons.append(why)
    return min(score, 100), reasons

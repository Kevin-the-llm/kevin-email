"""Safety. Rules, no AI, run before Kevin sees anything (Safety in
interfaces.py, implemented by check.RuleSafety):

  rules.py            Authentication-Results, Reply-To, lookalike domains,
                      link text naming another site
  check.py            puts them together with first-time sender and the
                      injection prescan; builds the text Kevin may see
  visible.py          only the text a reader would see
  injection_rules.py  text that reads like instructions to an AI
  prescan.py
"""
from .check import RuleSafety, rules_say_phishing  # noqa: F401

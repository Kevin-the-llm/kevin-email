"""Kevin. Kevin returns words only.

  client.py   LibreChat's tool-less mail-helper entry (the local model only)
  prompts/    one prompt file per feature; prompts.py fences the mail in
  guard.py    checks what Kevin says back before anyone sees it
  gpu.py      one line for the GPU, taps ahead of background work
  service.py  MailKevin: the four on-tap features, screen and triage
  hook.py     NewMail: the NewMessageHook (safety, verdict, spam rule, triage)
  meter.py    the metric verbs Kevin needs from the registry

For main.py, once the real parts land:

    safety, kevin, new_mail = kevinmail.kevin.build(store, mailbox, events, meter)
    sync = Sync(..., hook=new_mail.hook)
"""
from __future__ import annotations

import os


def build(store, mailbox, events=None, meter=None, env=os.environ, transport=None):
    """-> (RuleSafety, MailKevin, NewMail), sharing one GPU line."""
    from ..safety.check import RuleSafety
    from .client import LibreChat
    from .gpu import GpuQueue
    from .hook import NewMail
    from .service import MailKevin

    safety = RuleSafety(store, meter)
    gpu = GpuQueue(threads=1, meter=meter)
    kevin = MailKevin(transport or LibreChat.from_env(env), safety, store, gpu, meter)
    return safety, kevin, NewMail(store, safety, kevin, mailbox, gpu, events, meter)

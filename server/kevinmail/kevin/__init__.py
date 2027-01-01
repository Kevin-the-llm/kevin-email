"""Kevin. Kevin returns words only.

  client.py   LibreChat's tool-less mail-helper entry (the local model only)
  prompts/    one prompt file per feature; prompts.py fences the mail in
  guard.py    checks what Kevin says back before anyone sees it
  gpu.py      one line for the GPU, taps ahead of background work
  shared_gpu.py  background work waits while another program has the GPU
  service.py  MailKevin: the four on-tap features, screen and triage
  briefing.py DailyBriefing: what needs the person, once a day
  hook.py     NewMail: the NewMessageHook (safety, verdict, spam rule, triage)
  meter.py    the metric verbs Kevin needs from the registry

For main.py, once the real parts land:

    safety, kevin, new_mail = kevinmail.kevin.build(store, mailbox, events, meter)
    sync = Sync(..., hook=new_mail.hook)
"""
from __future__ import annotations

import os


def build(store, mailbox, events=None, meter=None, env=os.environ, transport=None, memory=None,
          invitations=None):
    """-> (RuleSafety, MailKevin, NewMail), sharing one GPU line."""
    from ..safety.check import RuleSafety
    from .client import LibreChat
    from .gpu import GpuQueue
    from .hook import NewMail
    from .service import MailKevin
    from .shared_gpu import SharedGpu

    safety = RuleSafety(store, meter)
    ollama_url = env.get("KEVINMAIL_OLLAMA_URL")
    shared_gpu = SharedGpu(ollama_url) if ollama_url else None
    gpu = GpuQueue(threads=1, meter=meter, shared_gpu=shared_gpu)
    kevin = MailKevin(transport or LibreChat.from_env(env), safety, store, gpu, meter)
    return safety, kevin, NewMail(store, safety, kevin, mailbox, gpu, events, meter,
                                  memory=memory, invitations=invitations)

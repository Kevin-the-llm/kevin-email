"""Sender logos for new-mail notifications, the way Gmail shows them (BIMI).

Only for mail whose sender passed DMARC, and only a logo inside a Verified
Mark Certificate that chains to a Mark Verifying Authority, so a spoofed or
lookalike sender can't borrow a brand's logo. The home server does every
lookup and keeps the answers in memory; the phone never contacts anyone else.

  records.py   the BIMI and DMARC records in DNS
  fetch.py     one HTTPS GET to a public address, size and time capped
  vmc.py       check the certificate and take the logo out of it
  render.py    refuse unsafe SVG, then draw it to PNG with resvg
  service.py   SenderLogos: domain -> PNG or None, cached
"""

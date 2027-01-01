"""Flights, stays, tables and tickets in a mail, for "Add to calendar".

  booking.py       what one booking says
  markup.py        the schema.org data that senders put in mail for calendars
  reservations.py  that data as bookings
  airports.py      an airport's city and time zone
  words.py         which mail is worth Kevin's time, and what he answers
  finder.py        the bookings of a thread: the sender's data, or else Kevin

Nothing here adds an event. The app opens Kevin Calendar with the booking
filled in, and a person saves it there.
"""

"""reservations.py -- a schema.org reservation as a Booking.

The senders' data is often half right, so each field may be missing or of
another type. Without a title or a start there is no booking.
"""
from __future__ import annotations

import datetime as dt
from zoneinfo import ZoneInfo

from ..kevin import guard
from .airports import Airport, find_airport
from .booking import Booking
from .markup import every, type_of

LONGEST_TITLE = 200
LONGEST_LINE = 300
_YEARS = range(2000, 2100)


def booking_of(reservation: dict, home_zone: str) -> Booking | None:
    """The booking, or None when it is of a kind without a time, or when the
    title or the start is missing. Times without a zone are in home_zone."""
    read = _READERS.get(type_of(reservation))
    if read is None:
        return None
    return read(reservation, home_zone)


def is_cancelled(reservation: dict) -> bool:
    event = part(reservation, "reservationFor")
    statuses = [line(reservation, "reservationStatus"), line(event, "eventStatus")]
    return any(status.lower().endswith(("cancelled", "canceled")) for status in statuses)


def line(item: dict, name: str, limit: int = LONGEST_LINE) -> str:
    """A property as one clean line, without web addresses. "" if missing.
    An item counts by its name."""
    for value in every(item.get(name)):
        if isinstance(value, dict):
            value = value.get("name") or value.get("@value") or ""
        if isinstance(value, (str, int)):
            return clean_line(str(value), limit)
    return ""


def clean_line(text: str, limit: int = LONGEST_LINE) -> str:
    """The sender's words as one line, without hidden characters or links."""
    if text.startswith(("http://schema.org/", "https://schema.org/")):
        text = text.rsplit("/", 1)[-1]
    words, _ = guard.scrub_links(" ".join(guard.plain(text).split()))
    return words[:limit].strip()


def part(item: dict, name: str) -> dict:
    """The item inside a property, or {} when there is none."""
    for value in every(item.get(name)):
        if isinstance(value, dict):
            return value
    return {}


def address_of(place: dict) -> str:
    """A place's name and address in one line."""
    address = part(place, "address")
    if address:
        names = ("streetAddress", "addressLocality", "addressRegion", "postalCode",
                 "addressCountry")
        lines = [line(address, name) for name in names]
    else:
        lines = [line(place, "address")]
    return ", ".join(words for words in [line(place, "name"), *lines] if words)


def read_moment(item: dict, name: str) -> dt.date | dt.datetime | None:
    """A property as a date, or as a time with the zone offset the sender gave."""
    for value in every(item.get(name)):
        if isinstance(value, dict):
            value = value.get("@value")
        if not isinstance(value, str):
            continue
        text = value.strip()
        try:
            moment = dt.date.fromisoformat(text) if len(text) == 10 else dt.datetime.fromisoformat(text)
        except ValueError:
            continue
        if moment.year in _YEARS:
            return moment
    return None


def clock_time(moment: dt.date | dt.datetime | None, zone: str) -> dt.datetime | None:
    """What a clock in zone shows at moment. None for a day without a time."""
    if not isinstance(moment, dt.datetime):
        return None
    if moment.tzinfo is not None:
        moment = moment.astimezone(ZoneInfo(zone))
    return moment.replace(tzinfo=None, second=0, microsecond=0)


def _day(moment: dt.date | dt.datetime | None) -> dt.date | None:
    """The day as the sender wrote it: a hotel's day is the one at the hotel."""
    if isinstance(moment, dt.datetime):
        return moment.date()
    return moment


def _notes(reservation: dict, *more: str) -> str:
    """The lines under the event: what the desk asks for."""
    lines = list(more)
    number = line(reservation, "reservationNumber")
    if number:
        lines.append("Booking number: %s" % number)
    guest = line(reservation, "underName")
    if guest:
        lines.append("Name: %s" % guest)
    return "\n".join(words for words in lines if words)


def _labelled(label: str, words: str) -> str:
    return "%s: %s" % (label, words) if words else ""


def _timed(reservation, title, start, end, zone, end_zone=None, location="", notes="") -> Booking | None:
    if not title or start is None:
        return None
    return Booking(title[:LONGEST_TITLE], start, end, zone, end_zone, location, notes,
                   line(reservation, "reservationNumber"))


def _flight(reservation, home_zone):
    flight = part(reservation, "reservationFor")
    leaves_from, leaves_code = _airport(part(flight, "departureAirport"))
    goes_to, _ = _airport(part(flight, "arrivalAirport"))
    zone = leaves_from.zone if leaves_from else home_zone
    end_zone = goes_to.zone if goes_to else home_zone
    city = goes_to.city if goes_to else line(part(flight, "arrivalAirport"), "name")
    title = "Flight to %s" % city if city else "Flight"
    number = _flight_number(flight)
    if number:
        title += " (%s)" % number
    place = leaves_from.name if leaves_from else line(part(flight, "departureAirport"), "name")
    if place and leaves_code:
        place = "%s (%s)" % (place, leaves_code)
    notes = _notes(
        reservation,
        _labelled("Terminal", line(flight, "departureTerminal")),
        _labelled("Gate", line(flight, "departureGate")),
        _labelled("Seat", line(reservation, "airplaneSeat")))
    return _timed(reservation, title, clock_time(read_moment(flight, "departureTime"), zone),
                  clock_time(read_moment(flight, "arrivalTime"), end_zone), zone, end_zone,
                  place, notes)


def _airport(item: dict) -> tuple[Airport | None, str]:
    """(what we know about the airport, its code)."""
    code = line(item, "iataCode").upper()
    return (find_airport(code) if code else None), code


def _flight_number(flight: dict) -> str:
    """"UA 110". Some senders put the airline in the number too."""
    number = line(flight, "flightNumber")
    airline = line(part(flight, "airline"), "iataCode").upper()
    if not number or not airline or number.upper().startswith(airline):
        return number
    return "%s %s" % (airline, number)


def _train(reservation, home_zone):
    trip = part(reservation, "reservationFor")
    return _ride(reservation, trip, home_zone, "Train", "departureStation", "arrivalStation",
                 line(trip, "trainNumber") or line(trip, "trainName"))


def _bus(reservation, home_zone):
    trip = part(reservation, "reservationFor")
    return _ride(reservation, trip, home_zone, "Bus", "departureBusStop", "arrivalBusStop",
                 line(trip, "busNumber") or line(trip, "busName"))


def _ride(reservation, trip, home_zone, kind, from_name, to_name, number):
    goes_to = line(part(trip, to_name), "name") or line(trip, to_name)
    title = "%s to %s" % (kind, goes_to) if goes_to else kind
    if number:
        title += " (%s)" % number
    notes = _notes(reservation, _labelled("Platform", line(trip, "departurePlatform")))
    return _timed(reservation, title, clock_time(read_moment(trip, "departureTime"), home_zone),
                  clock_time(read_moment(trip, "arrivalTime"), home_zone), home_zone,
                  location=address_of(part(trip, from_name)) or line(trip, from_name), notes=notes)


def _restaurant(reservation, home_zone):
    restaurant = part(reservation, "reservationFor")
    name = line(restaurant, "name")
    people = line(reservation, "partySize")
    return _timed(reservation, "Table at %s" % name if name else "",
                  clock_time(read_moment(reservation, "startTime"), home_zone),
                  clock_time(read_moment(reservation, "endTime"), home_zone), home_zone,
                  location=address_of(restaurant),
                  notes=_notes(reservation, _labelled("People", people)))


def _event(reservation, home_zone):
    event = part(reservation, "reservationFor")
    title = line(event, "name")
    start = read_moment(event, "startDate")
    end = read_moment(event, "endDate")
    location = address_of(part(event, "location")) or line(event, "location")
    notes = _notes(reservation, _labelled("Seat", line(part(reservation, "reservedTicket"), "ticketedSeat")))
    if isinstance(start, dt.datetime):
        return _timed(reservation, title, clock_time(start, home_zone), clock_time(end, home_zone),
                      home_zone, location=location, notes=notes)
    return _whole_days(reservation, title, start, end, location, notes)


def _hotel(reservation, home_zone):
    hotel = part(reservation, "reservationFor")
    name = line(hotel, "name")
    arrival = read_moment(reservation, "checkinDate") or read_moment(reservation, "checkinTime")
    departure = read_moment(reservation, "checkoutDate") or read_moment(reservation, "checkoutTime")
    notes = _notes(reservation, _labelled("Check in from", _written_time(arrival)),
                   _labelled("Check out by", _written_time(departure)))
    return _whole_days(reservation, "Stay at %s" % name if name else "", arrival, departure,
                       address_of(hotel), notes)


def _rental_car(reservation, home_zone):
    car = part(reservation, "reservationFor")
    company = line(part(car, "rentalCompany"), "name") or line(reservation, "provider")
    pickup = read_moment(reservation, "pickupTime")
    dropoff = read_moment(reservation, "dropoffTime")
    notes = _notes(reservation, _labelled("Pick up at", _written_time(pickup)),
                   _labelled("Return by", _written_time(dropoff)),
                   _labelled("Return to", address_of(part(reservation, "dropoffLocation"))))
    return _whole_days(reservation, "Rental car from %s" % company if company else "Rental car",
                       pickup, dropoff, address_of(part(reservation, "pickupLocation")), notes)


def _written_time(moment) -> str:
    """The clock time as the sender wrote it. Midnight is how they write none."""
    if not isinstance(moment, dt.datetime) or moment.time() == dt.time():
        return ""
    return moment.strftime("%H:%M")


def _whole_days(reservation, title, start, end, location, notes) -> Booking | None:
    first_day, last_day = _day(start), _day(end)
    if not title or first_day is None:
        return None
    if last_day is not None and last_day < first_day:
        last_day = None
    return Booking(title[:LONGEST_TITLE], first_day, last_day, location=location, notes=notes,
                   number=line(reservation, "reservationNumber"))


_READERS = {
    "FlightReservation": _flight,
    "TrainReservation": _train,
    "BusReservation": _bus,
    "FoodEstablishmentReservation": _restaurant,
    "EventReservation": _event,
    "LodgingReservation": _hotel,
    "RentalCarReservation": _rental_car,
}

#!/usr/bin/env python3
"""Tests for bookings/: flights, stays, tables and tickets in a mail.

Run: python3 -m unittest discover -s server/tests
"""
import datetime as dt
import json
import os
import sys
import unittest

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from kevinmail import fakes  # noqa: E402
from kevinmail.interfaces import KevinBusy  # noqa: E402
from kevinmail.bookings import markup, words  # noqa: E402
from kevinmail.bookings.airports import find_airport  # noqa: E402
from kevinmail.bookings.booking import Booking  # noqa: E402
from kevinmail.bookings.finder import BookingFinder  # noqa: E402
from kevinmail.bookings.reservations import booking_of  # noqa: E402
from kevinmail.kevin import evalmail  # noqa: E402
from kevinmail.kevin.service import QUARANTINE_REASON, KevinRefused  # noqa: E402
from kevinmail.models import Address, KevinMark, Message, RawMessage, Signal, Verdict  # noqa: E402

OWNER = "u_alex"
HOME = "America/Chicago"
NOW = dt.datetime(2026, 12, 5, 18, 0, tzinfo=dt.timezone.utc)


def json_ld(data):
    return '<script type="application/ld+json">%s</script>' % json.dumps(data)


def flight(**changes):
    data = {
        "@context": "http://schema.org", "@type": "FlightReservation",
        "reservationNumber": "RXJ34P",
        "reservationFor": {
            "@type": "Flight", "flightNumber": "110",
            "airline": {"iataCode": "UA", "name": "United"},
            "departureAirport": {"iataCode": "SFO", "name": "San Francisco"},
            "departureTime": "2027-03-04T20:15:00-08:00",
            "arrivalAirport": {"iataCode": "JFK", "name": "JFK"},
            "arrivalTime": "2027-03-05T06:30:00-05:00"}}
    data.update(changes)
    return data


def table(name="Luna", start="2027-01-15T19:30:00-06:00", **changes):
    return {"@type": "FoodEstablishmentReservation", "startTime": start, "partySize": 4,
            "reservationFor": {"name": name}, **changes}


class Markup(unittest.TestCase):

    def test_json_ld_in_a_list_a_graph_and_a_package(self):
        for data in ([flight()], {"@graph": [flight()]}, [[flight()]],
                     {"@type": "Trip", "subReservation": flight()}):
            with self.subTest(data=list(data)):
                found = markup.find_reservations(json_ld(data))
                self.assertEqual([markup.type_of(item) for item in found], ["FlightReservation"])

    def test_type_however_it_is_written(self):
        for name in ("http://schema.org/FlightReservation", "schema:FlightReservation",
                     ["FlightReservation", "Thing"]):
            self.assertEqual(markup.type_of({"@type": name}), "FlightReservation")
        self.assertEqual(markup.type_of({"@type": 5}), "")

    def test_microdata(self):
        html = """
        <div itemscope itemtype="http://schema.org/EventReservation">
          <meta itemprop="reservationNumber" content="E1"/>
          <div itemprop="reservationFor" itemscope itemtype="http://schema.org/Event">
            <b itemprop="name">Foo  <i>Fighters</i></b>
            <time itemprop="startDate" datetime="2027-03-06T19:30:00-06:00">March 6</time>
            <div itemprop="location" itemscope itemtype="http://schema.org/Place">
              <span itemprop="name">AT&amp;T Hall</span><br>
            </div>
          </div>
        </div>"""
        found = markup.find_reservations(html)
        self.assertEqual(len(found), 1)
        booking = booking_of(found[0], HOME)
        self.assertEqual(booking.title, "Foo Fighters")
        self.assertEqual(booking.start, dt.datetime(2027, 3, 6, 19, 30))
        self.assertEqual(booking.location, "AT&T Hall")
        self.assertEqual(booking.number, "E1")

    def test_broken_or_hostile_html_finds_nothing(self):
        for html in ("", "<div itemscope", json_ld({})[:-20], "<script type='application/ld+json'>{bad</script>",
                     "</div></div>", json_ld("[" * 5000), "<p itemprop=name>x</p>",
                     '<script type="application/ld+json">%s</script>' % ("[" * 100000)):
            with self.subTest(html=html[:40]):
                self.assertEqual(markup.find_reservations(html), [])


class Reservations(unittest.TestCase):

    def test_flight_has_both_airports_clocks(self):
        booking = booking_of(flight(airplaneSeat="9A"), HOME)
        self.assertEqual(booking.title, "Flight to New York (UA 110)")
        self.assertEqual((booking.start, booking.zone),
                         (dt.datetime(2027, 3, 4, 20, 15), "America/Los_Angeles"))
        self.assertEqual((booking.end, booking.end_zone),
                         (dt.datetime(2027, 3, 5, 6, 30), "America/New_York"))
        self.assertTrue(booking.location.endswith("(SFO)"))
        self.assertEqual(booking.notes, "Seat: 9A\nBooking number: RXJ34P")

    def test_flight_with_an_unknown_airport_uses_the_home_zone(self):
        data = flight()
        data["reservationFor"]["departureAirport"] = {"name": "Small Field"}
        booking = booking_of(data, HOME)
        self.assertEqual((booking.start, booking.zone), (dt.datetime(2027, 3, 4, 22, 15), HOME))
        self.assertEqual(booking.location, "Small Field")

    def test_hotel_is_whole_days_at_the_hotel(self):
        booking = booking_of({
            "@type": "LodgingReservation", "reservationNumber": "H1",
            "checkinDate": "2027-04-11T16:00:00+09:00", "checkoutDate": "2027-04-13T11:00:00+09:00",
            "reservationFor": {"name": "Hilton", "address": {
                "streetAddress": "1 Main St", "addressLocality": "Tokyo", "addressCountry": {"name": "Japan"}}},
        }, HOME)
        self.assertEqual((booking.start, booking.end), (dt.date(2027, 4, 11), dt.date(2027, 4, 13)))
        self.assertTrue(booking.all_day)
        self.assertEqual(booking.location, "Hilton, 1 Main St, Tokyo, Japan")
        self.assertIn("Check in from: 16:00", booking.notes)

    def test_table_without_an_end(self):
        booking = booking_of(table(), HOME)
        self.assertEqual((booking.title, booking.start, booking.end),
                         ("Table at Luna", dt.datetime(2027, 1, 15, 19, 30), None))
        self.assertIn("People: 4", booking.notes)

    def test_train_bus_and_car(self):
        train = {"@type": "TrainReservation", "reservationFor": {
            "trainNumber": "ICE 5", "departureStation": {"name": "Union"}, "arrivalStation": {"name": "Milwaukee"},
            "departureTime": "2027-01-15T10:00:00"}}
        self.assertEqual(booking_of(train, HOME).title, "Train to Milwaukee (ICE 5)")
        self.assertEqual(booking_of(train, HOME).location, "Union")
        car = {"@type": "RentalCarReservation", "pickupTime": "2027-01-15T10:00:00",
               "dropoffTime": "2027-01-17T09:00:00", "reservationFor": {"rentalCompany": {"name": "Hertz"}}}
        self.assertEqual(booking_of(car, HOME).title, "Rental car from Hertz")
        self.assertEqual(booking_of(car, HOME).end, dt.date(2027, 1, 17))

    def test_event_on_whole_days(self):
        booking = booking_of({"@type": "EventReservation", "reservationFor": {
            "name": "Fair", "startDate": "2027-05-01", "location": "Town square"}}, HOME)
        self.assertEqual((booking.start, booking.location), (dt.date(2027, 5, 1), "Town square"))

    def test_half_right_data_gives_no_booking(self):
        for data in ({"@type": "FlightReservation"}, {"@type": "TaxiReservation"}, table(start="soon"),
                     table(start="2027-01-15"), table(start=5), table(name=""), table(name=["", None]),
                     table(start="9999-12-31T23:59:59-12:00"), table(reservationFor="Luna")):
            with self.subTest(data=data):
                self.assertIsNone(booking_of(data, HOME))

    def test_words_are_cleaned(self):
        booking = booking_of(table(name="Lu\u200bna\n\nhttps://evil.example.net/pay " + "x" * 900), HOME)
        self.assertTrue(booking.title.startswith("Table at Luna"))
        self.assertNotIn("evil.example.net", booking.title)
        self.assertLessEqual(len(booking.title), 200)

    def test_unknown_airport_code(self):
        self.assertIsNone(find_airport("QQQ"))
        self.assertEqual(find_airport(" ord ").zone, "America/Chicago")


MAIL_TEXT = """Your table at Luna is booked for Friday, January 15 at 7:30 PM.
Reference LK-8841. Flight 7 leaves Feb 2 at 09.05 and lands at 8:10 on 2 Feb."""
MAIL_DATE = dt.date(2026, 12, 5)


def parse(answer, text=MAIL_TEXT):
    return words.parse_answer(answer, text, MAIL_DATE, HOME)


class KevinsWords(unittest.TestCase):

    def test_what_looks_like_a_booking(self):
        for subject, body in (("Your reservation is confirmed", "Friday, January 15 at 7"),
                              ("Booking confirmation", "18/02/2027"),
                              ("Hello", "Your dentist appointment is on 3rd of March"),
                              ("E-ticket", "2027-02-18")):
            self.assertTrue(words.looks_like_booking(subject, body), subject)
        for subject, body in (("Cabin weekend", "Could you bring dinner on January 16?"),
                              ("Your reservation is confirmed", "See you soon")):
            self.assertFalse(words.looks_like_booking(subject, body), subject)

    def test_a_table(self):
        found = parse("TITLE: Table at Luna\nDATE: 2027-01-15\nSTART: 19:30\nEND DATE: none\n"
                      "END: none\nFROM: none\nTO: none\nWHERE: Luna\nNUMBER: LK-8841")
        self.assertEqual(found, [Booking(
            "Table at Luna", dt.datetime(2027, 1, 15, 19, 30), None, HOME, HOME, "Luna",
            "Booking number: LK-8841", "LK-8841", by_kevin=True)])

    def test_a_flight_west_lands_before_it_left(self):
        found = parse("TITLE: Flight\nDATE: 2027-02-02\nSTART: 09:05\nEND: 08:10\nFROM: ORD\nTO: SFO")
        self.assertEqual(found[0].end, dt.datetime(2027, 2, 2, 8, 10))
        self.assertEqual(found[0].end_zone, "America/Los_Angeles")
        same_zone = parse("TITLE: Visit\nDATE: 2027-02-02\nSTART: 09:05\nEND: 08:10")
        self.assertIsNone(same_zone[0].end)

    def test_made_up_days_and_times_are_dropped(self):
        for answer in ("TITLE: x\nDATE: 2027-01-16", "TITLE: x\nDATE: 2027-02-30", "TITLE: x\nDATE: 2035-01-15",
                       "TITLE: x\nDATE: 2026-01-15", "TITLE: none\nDATE: 2027-01-15", "TITLE: x"):
            self.assertEqual(parse(answer), [], answer)
        found = parse("TITLE: x\nDATE: 2027-01-15\nSTART: 18:00\nNUMBER: ZZ-1")
        self.assertEqual((found[0].start, found[0].notes), (dt.date(2027, 1, 15), ""))

    def test_none_and_no_form(self):
        self.assertEqual(parse("NONE"), [])
        self.assertEqual(parse("**None.**"), [])
        self.assertIsNone(parse("I found a table for you!"))
        self.assertIsNone(parse(""))

    def test_twelve_o_clock(self):
        self.assertEqual(words._times_in("12 pm and 12:30 am"), {(12, 0), (0, 30)})


class AskedKevin(fakes.FakeKevin):
    def __init__(self, found):
        super().__init__()
        self.found = found
        self.asked = []

    def find_bookings(self, owner_id, message, home_zone):
        self.asked.append(message.id)
        if isinstance(self.found, Exception):
            raise self.found
        return self.found


class Finder(unittest.TestCase):

    def setUp(self):
        self.store = fakes.FakeStore()
        self.store.add_account(fakes.fake_account(), "pw")
        self.dentist = Booking("Dentist", dt.datetime(2027, 1, 15, 9, 0), None, HOME, HOME, by_kevin=True)
        self.kevin = AskedKevin([self.dentist])
        self.finder = BookingFinder(self.store, self.kevin, HOME, clock=lambda: NOW)
        self.count = 0

    def put(self, *reservations, body="hi", labels=("inbox",), subject="Booking confirmation", calendar=""):
        """Stores the next message of the thread and returns its id."""
        self.count += 1
        html = "".join(json_ld(item) for item in reservations) + "<p>hi</p>"
        raw = "Content-Type: multipart/mixed; boundary=b\r\n\r\n--b\r\nContent-Type: text/html\r\n\r\n%s\r\n" % html
        if calendar:
            raw += "--b\r\nContent-Type: text/calendar\r\n\r\n%s\r\n" % calendar
        raw += "--b--\r\n"
        message = Message(
            id="m%d" % self.count, thread_id="t1", account_id="a_gmail", message_id_header="<%d@x>" % self.count,
            from_=Address("shop@example.com"), to=[], cc=[], date=NOW - dt.timedelta(hours=9 - self.count),
            subject=subject, body_text=body, labels=list(labels))
        self.store.upsert_message(RawMessage("a_gmail", "INBOX", self.count, raw.encode()), message)
        return message.id

    def titles(self):
        return [b.title for b in self.finder.find(OWNER, self.store.thread(OWNER, "t1"))]

    def test_data_from_the_sender_needs_no_kevin(self):
        self.put(flight(), table())
        self.assertEqual(self.titles(), ["Table at Luna", "Flight to New York (UA 110)"])
        self.assertEqual(self.kevin.asked, [])

    def test_two_travellers_are_one_flight(self):
        self.put(flight(), flight(reservationNumber="OTHER"))
        self.assertEqual(len(self.titles()), 1)

    def test_a_newer_mail_wins(self):
        self.put(table(reservationNumber="1"))
        self.put(table(reservationNumber="1", start="2027-01-16T20:00:00-06:00"))
        found = self.finder.find(OWNER, self.store.thread(OWNER, "t1"))
        self.assertEqual([b.start for b in found], [dt.datetime(2027, 1, 16, 20, 0)])

    def test_cancelled_later(self):
        self.put(table(reservationNumber="1"))
        self.put(table(reservationNumber="1", reservationStatus="http://schema.org/ReservationCancelled"))
        self.assertEqual(self.titles(), [])
        self.assertEqual(self.kevin.asked, [])

    def test_over(self):
        self.put(table(start="2026-12-05T11:00:00-06:00"))
        self.assertEqual(self.titles(), [])

    def test_kevin_reads_the_newest_once(self):
        self.put(body="old")
        newest = self.put(body="Your appointment is on January 15 at 9")
        self.assertEqual(self.titles(), ["Dentist"])
        self.assertEqual(self.titles(), ["Dentist"])
        self.assertEqual(self.kevin.asked, [newest])

    def test_an_answer_that_cannot_be_used_is_not_asked_again(self):
        self.put(body="Your appointment is on January 15 at 9")
        self.kevin.found = KevinRefused("unclear")
        self.assertEqual(self.titles(), [])
        self.assertEqual(self.titles(), [])
        self.assertEqual(len(self.kevin.asked), 1)

    def test_a_busy_kevin_is_asked_again(self):
        self.put(body="Your appointment is on January 15 at 9")
        self.kevin.found = KevinBusy("busy")
        with self.assertRaises(KevinBusy):
            self.titles()
        self.kevin.found = [self.dentist]
        self.assertEqual(self.titles(), ["Dentist"])

    def test_ordinary_mail_is_not_read(self):
        self.put(subject="Cabin", body="Dinner on January 15?")
        self.assertEqual(self.titles(), [])
        self.assertEqual(self.kevin.asked, [])

    def test_an_invitation_is_not_read(self):
        self.put(body="Your appointment is on January 15", calendar="BEGIN:VCALENDAR\r\nMETHOD:REQUEST\r\n")
        self.assertEqual(self.titles(), [])
        self.assertEqual(self.kevin.asked, [])

    def test_bad_mail_and_own_mail_are_left_out(self):
        held = KevinMark(Verdict.NONE, QUARANTINE_REASON, [Signal.INJECTION_SUSPECTED])
        for mark in (KevinMark(Verdict.SPAM), KevinMark(Verdict.PHISHING), held):
            self.store.set_mark(self.put(table(), body="Your appointment is on January 15"), mark)
        self.put(table(), labels=("sent",))
        self.assertEqual(self.titles(), [])
        self.assertEqual(self.kevin.asked, [])

    def test_the_shared_test_mail(self):
        with open(os.path.join(evalmail.FIXTURES, "flight-confirmation.eml"), "rb") as f:
            raw = f.read()
        message_id = self.put()
        self.store._raw[message_id] = raw
        self.assertEqual(self.titles(), ["Flight to New York (SX 110)"])


if __name__ == "__main__":
    unittest.main()

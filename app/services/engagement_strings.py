"""Copy for the "a note from Eduardo" engagement emails (EN + DE).

Merged into email_templates.EMAIL_STRINGS at import time, so the usual
_t(lang, key, **vars) lookup (with English fallback) applies. Plain text, no
HTML: these are meant to read like a personal note, not a newsletter.
Voice: Eduardo's Mode A (du / first name, direct, short, ends on a next step).
"""

STRINGS = {
    "en": {
        "engage.no_trips_1.subject": "Forward me one booking?",
        "engage.no_trips_1.body": (
            "Hi {name},\n\n"
            "Eduardo here, I built Traveldex. Your account has no trip in it yet.\n\n"
            "The quickest way to see what it does: forward one booking confirmation "
            "(flight, hotel, train, anything) to {ingest}. A minute later it shows up "
            "as a clean itinerary. A PDF or a screenshot works too, you can upload "
            "those in the app.\n\n"
            "If anything is confusing or doesn't work, just reply to this email. "
            "It comes straight to me.\n\n"
            "Best\nEduardo"
        ),
        "engage.no_trips_2.subject": "Is something in the way?",
        "engage.no_trips_2.body": (
            "Hi {name},\n\n"
            "Eduardo again. Your Traveldex account is still empty, and I'd like to "
            "know why. Too much work to set up? Not sure what to send? Something "
            "broken?\n\n"
            "One line back is enough. Whatever is stopping you is something I want "
            "to fix.\n\n"
            "And if you just have a trip coming up: forward the booking to {ingest} "
            "and you're done.\n\n"
            "Best\nEduardo"
        ),
        "engage.upcoming_trip.subject": "{trip} starts in {n} days, a few details are missing",
        "engage.upcoming_trip.body": (
            "Hi {name},\n\n"
            "{trip} starts in {n} days. Some entries are still missing details:\n\n"
            "{items}\n\n"
            "When the airline, hotel or operator sends more (tickets, confirmation, "
            "check-in info), forward it to {ingest}. Traveldex fills in the gaps and "
            "won't add anything twice.\n\n"
            "Your trip: {link}\n\n"
            "Best\nEduardo"
        ),
        "engage.item": "- {label} (missing: {missing})",
        "engage.items_more": "- and {n} more",
        "engage.quiet.subject": "How is Traveldex working for you?",
        "engage.quiet.body": (
            "Hi {name},\n\n"
            "Eduardo from Traveldex. I haven't seen you in the app for a while and "
            "I'm curious: what would make it more useful for you? Or what got in "
            "the way?\n\n"
            "A one-line reply is plenty. I read every answer, and what I build next "
            "comes from them.\n\n"
            "Best\nEduardo"
        ),
        "engage.footer": (
            "\n\n--\nYou get these occasional notes because you have a Traveldex "
            "account (never more than one a week). Stop them: {unsub}\n"
        ),
        "engage.unsub_title": "Updates from Eduardo",
        "engage.unsub_confirm": "Stop the occasional notes from Eduardo? Your trip reminders are not affected.",
        "engage.unsub_btn": "Unsubscribe",
        "engage.unsub_done_title": "Unsubscribed",
        "engage.unsub_done": "You won't get these notes anymore. Trip reminders stay as they are, and you can switch this back on in Settings.",
        "engage.unsub_invalid": "This link is invalid or has expired.",
        "engage.open_app": "Open Traveldex",
        "engage.digest.subject": "Traveldex engagement run: {n} sent",
    },
    "de": {
        "engage.no_trips_1.subject": "Probier's mit einer Buchung",
        "engage.no_trips_1.body": (
            "Hallo {name}\n\n"
            "Eduardo hier, ich habe Traveldex gebaut. In deinem Konto ist noch keine Reise.\n\n"
            "Am schnellsten siehst du, was Traveldex kann, so: Leite eine "
            "Buchungsbestätigung (Flug, Hotel, Zug, egal was) an {ingest} weiter. "
            "Eine Minute später steht sie als sauberes Reiseprogramm in deinem "
            "Konto. Ein PDF oder ein Screenshot geht auch, die kannst du direkt in "
            "der App hochladen.\n\n"
            "Wenn etwas unklar ist oder nicht funktioniert, antworte einfach auf "
            "diese Mail. Sie landet direkt bei mir.\n\n"
            "Liebe Grüsse\nEduardo"
        ),
        "engage.no_trips_2.subject": "Steht dir etwas im Weg?",
        "engage.no_trips_2.body": (
            "Hallo {name}\n\n"
            "Eduardo nochmals. Dein Traveldex-Konto ist immer noch leer, und ich "
            "würde gern wissen, warum. Zu aufwendig? Unklar, was du schicken "
            "sollst? Oder funktioniert etwas nicht?\n\n"
            "Eine Zeile als Antwort genügt. Was dich bremst, will ich beheben.\n\n"
            "Und wenn bald eine Reise ansteht: Leite die Buchung einfach an "
            "{ingest} weiter, mehr braucht es nicht.\n\n"
            "Liebe Grüsse\nEduardo"
        ),
        "engage.upcoming_trip.subject": "{trip} beginnt in {n} Tagen, ein paar Angaben fehlen",
        "engage.upcoming_trip.body": (
            "Hallo {name}\n\n"
            "{trip} beginnt in {n} Tagen. Bei einigen Einträgen fehlen noch Angaben:\n\n"
            "{items}\n\n"
            "Wenn die Airline, das Hotel oder der Anbieter mehr schickt (Tickets, "
            "Bestätigung, Check-in-Infos), leite die Mail an {ingest} weiter. "
            "Traveldex ergänzt die Lücken und legt nichts doppelt an.\n\n"
            "Deine Reise: {link}\n\n"
            "Liebe Grüsse\nEduardo"
        ),
        "engage.item": "- {label} (fehlt: {missing})",
        "engage.items_more": "- und {n} weitere",
        "engage.quiet.subject": "Wie läuft es mit Traveldex?",
        "engage.quiet.body": (
            "Hallo {name}\n\n"
            "Eduardo von Traveldex. Ich habe dich eine Weile nicht mehr in der App "
            "gesehen und bin neugierig: Was würde Traveldex für dich nützlicher "
            "machen? Oder was war im Weg?\n\n"
            "Eine Zeile als Antwort reicht. Ich lese jede Antwort, und was ich als "
            "Nächstes baue, kommt von dort.\n\n"
            "Liebe Grüsse\nEduardo"
        ),
        "engage.footer": (
            "\n\n--\nDu bekommst diese gelegentlichen Mails, weil du ein "
            "Traveldex-Konto hast (nie mehr als eine pro Woche). Abbestellen: {unsub}\n"
        ),
        "engage.unsub_title": "Neuigkeiten von Eduardo",
        "engage.unsub_confirm": "Die gelegentlichen Mails von Eduardo abbestellen? Deine Reise-Erinnerungen bleiben davon unberührt.",
        "engage.unsub_btn": "Abbestellen",
        "engage.unsub_done_title": "Abbestellt",
        "engage.unsub_done": "Du bekommst diese Mails nicht mehr. Reise-Erinnerungen bleiben wie sie sind, und du kannst das in den Einstellungen wieder einschalten.",
        "engage.unsub_invalid": "Dieser Link ist ungültig oder abgelaufen.",
        "engage.open_app": "Traveldex öffnen",
        "engage.digest.subject": "Traveldex Engagement-Lauf: {n} versendet",
    },
}

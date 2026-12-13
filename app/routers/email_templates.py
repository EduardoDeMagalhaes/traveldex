"""
email_templates.py — All branded email sending functions for Traveldex.
Standalone — no circular imports. Imported by auth.py and emails.py.

i18n: every outbound email is built from EMAIL_STRINGS[lang], falling back to
English for any missing key (mirrors the front-end t() fallback behaviour).
Callers pass the target recipient's language (users.language, or the
browser-detected locale at registration time); unknown-sender emails default
to English since there's no user record yet to read a language from.
"""
import os, json, smtplib
from email.mime.text import MIMEText
from email.mime.multipart import MIMEMultipart

FROM_EMAIL    = os.getenv("FROM_EMAIL", "add@traveldex.ch")
NOREPLY_EMAIL = os.getenv("NOREPLY_EMAIL", "noreply@traveldex.ch")
FRONTEND_URL  = os.getenv("FRONTEND_URL", "https://traveldex.ch")

SUPPORTED_EMAIL_LANGUAGES = ("en", "de")


# ── i18n string table ───────────────────────────────────────────────────────
EMAIL_STRINGS = {
    "en": {
        "verify.subject":  "Confirm your Traveldex account",
        "verify.heading":  "Confirm your email",
        "verify.greeting": "Hi {username},",
        "verify.greeting_html": "Hi <strong style=\"color:#0a2540\">{username}</strong>,",
        "verify.body_html": "Welcome to Traveldex. Click below to confirm your email address and activate your account.",
        "verify.cta":      "Confirm email address",
        "verify.footnote": "This link expires in 24 hours. If you didn't create a Traveldex account, you can safely ignore this email. This is an automated message — replies to this address aren't received.",
        "verify.text": (
            "Please confirm your email address to activate your Traveldex account:\n{link}\n\n"
            "This link expires in 24 hours. If you didn't register, you can safely ignore this email.\n\n"
            "— Traveldex"
        ),

        "reset.subject":   "Reset your Traveldex password",
        "reset.heading":   "Reset your password",
        "reset.body_html": "We received a request to reset the password for your Traveldex account. Click below to choose a new password.",
        "reset.cta":       "Reset password",
        "reset.footnote":  "This link expires in 1 hour and can only be used once. If you didn't request a password reset, you can safely ignore this email — your account remains secure. This is an automated message — replies to this address aren't received.",
        "reset.text": (
            "We received a request to reset the password for your Traveldex account.\n\n"
            "Reset your password here:\n{link}\n\n"
            "This link expires in 1 hour. If you didn't request this, you can safely ignore this email.\n\n"
            "— Traveldex"
        ),

        "assignment.subject_fallback": "Where should we add this booking?",
        "assignment.heading":  "Where should we add this?",
        "assignment.intro":    "We parsed your forwarded email but weren’t sure which trip to add it to. Tap a button below to assign it:",
        "assignment.footnote": "Didn't forward this? You can ignore this email.",
        "assignment.cta":      "Open Traveldex",
        "assignment.btn_new_trip": "✦ Create new trip",
        "assignment.btn_add_to":   "Add to {label}",
        "assignment.text_intro": "We parsed your forwarded email but weren't sure which trip to add it to.\n\nTap one of the links below to assign the segments:\n\n",
        "assignment.text_new_trip": "  Create new trip: {url}\n",
        "assignment.text_add_to":   "  Add to {label}: {url}\n",
        "assignment.text_outro":    "\n\nOr open Traveldex to manage it manually: {api_url}\n\n— Traveldex",

        "ingest.subject_fallback": "Your Traveldex itinerary update",
        "ingest.ok_heading_created": "Created trip ✨ and added {count} {segword}",
        "ingest.ok_heading_added":   "Added {count} {segword} to your itinerary",
        "ingest.ok_intro":       "We parsed your forwarded email and added the following to Traveldex:",
        "ingest.ok_trip_new_label": "New trip:",
        "ingest.ok_trip_label":     "Trip:",
        "ingest.ok_footnote": "Questions or corrections? Reply to this email or edit directly in Traveldex.",
        "ingest.ok_text": "We parsed your forwarded email and added {count} {segword} to Traveldex{trip_suffix}:\n\n{seg_lines}\n\nView your trip: {app_url}\n\n— Traveldex",

        "ingest.no_segments_heading": "We couldn’t find any travel details",
        "ingest.no_segments_body1": "We received your forwarded email but couldn’t extract any travel segments from it.",
        "ingest.no_segments_body2": "This can happen with heavily formatted emails or scanned documents. You can add segments manually in the app, or try forwarding a plain-text version.",
        "ingest.no_segments_footnote": "If this keeps happening, reply to this email and we’ll take a look.",
        "ingest.no_segments_text": (
            "We received your forwarded email but couldn't extract any travel segments.\n\n"
            "You can add segments manually in the app, or try forwarding a plain-text version.\n\n"
            "Open Traveldex: {app_url}\n\n— Traveldex"
        ),

        "ingest.no_trip_heading": "Couldn’t match your email to a trip",
        "ingest.no_trip_body1": "We parsed your email but couldn’t find a matching trip in your account.",
        "ingest.no_trip_body2": "Open Traveldex to create a trip first, then forward the email again — or add the segment manually.",
        "ingest.no_trip_footnote": "Need help? Reply to this email.",
        "ingest.no_trip_text": (
            "We parsed your email but couldn't find a matching trip in your account.\n\n"
            "Create a trip in Traveldex first, then forward the email again.\n\n"
            "Open Traveldex: {app_url}\n\n— Traveldex"
        ),

        "ingest.error_heading": "Something went wrong",
        "ingest.error_body1": "We received your email but ran into a problem while processing it.",
        "ingest.error_body2": "Please try forwarding it again, or add your travel details manually in the app.",
        "ingest.error_footnote": "If this keeps happening, reply to this email and we’ll investigate.",
        "ingest.error_text": (
            "We received your email but ran into a problem processing it.\n\n"
            "Please try forwarding it again, or add your travel details manually.\n\n"
            "Open Traveldex: {app_url}\n\n— Traveldex"
        ),

        "ingest.cta": "Open Traveldex",
        "unregistered.subject": "Traveldex — we don't recognise this email address",
        "unregistered.heading": "Email not recognised",
        "unregistered.body1": "We received your forwarded email but couldn’t find a Traveldex account registered to <strong style=\"color:#0a2540\">{to}</strong>.",
        "unregistered.body2": "There are two ways to fix this:",
        "unregistered.li_new": "<strong>New to Traveldex?</strong> Create a free account — use this exact email address when you register.",
        "unregistered.li_existing": "<strong>Already have an account?</strong> Log in and add <em>{to}</em> as a source email in your Profile.",
        "unregistered.footnote": "You're receiving this because someone forwarded a travel confirmation from this address to add@traveldex.ch.",
        "unregistered.cta": "Create your account",
        "unregistered.text": (
            "Hi,\n\n"
            "We received your forwarded email but couldn't match {to} to a Traveldex account.\n\n"
            "There are two ways to fix this:\n"
            "1. Create a new Traveldex account using this email address:\n   {register_url}\n\n"
            "2. Already have an account? Add {to} as a source email in your Profile:\n   {profile_url}\n\n"
            "Once set up, forward your travel confirmation emails to add@traveldex.ch "
            "and we'll build your itinerary automatically.\n\n"
            "— Traveldex"
        ),
    },
    "de": {
        "verify.subject":  "Bestätigen Sie Ihr Traveldex-Konto",
        "verify.heading":  "E-Mail bestätigen",
        "verify.greeting": "Hallo {username},",
        "verify.greeting_html": "Hallo <strong style=\"color:#0a2540\">{username}</strong>,",
        "verify.body_html": "Willkommen bei Traveldex. Klicken Sie unten, um Ihre E-Mail-Adresse zu bestätigen und Ihr Konto zu aktivieren.",
        "verify.cta":      "E-Mail-Adresse bestätigen",
        "verify.footnote": "Dieser Link ist 24 Stunden gültig. Wenn Sie kein Traveldex-Konto erstellt haben, können Sie diese E-Mail ignorieren. Dies ist eine automatische Nachricht — Antworten an diese Adresse werden nicht empfangen.",
        "verify.text": (
            "Bitte bestätigen Sie Ihre E-Mail-Adresse, um Ihr Traveldex-Konto zu aktivieren:\n{link}\n\n"
            "Dieser Link ist 24 Stunden gültig. Wenn Sie sich nicht registriert haben, können Sie diese E-Mail ignorieren.\n\n"
            "— Traveldex"
        ),

        "reset.subject":   "Traveldex-Passwort zurücksetzen",
        "reset.heading":   "Passwort zurücksetzen",
        "reset.body_html": "Wir haben eine Anfrage erhalten, das Passwort für Ihr Traveldex-Konto zurückzusetzen. Klicken Sie unten, um ein neues Passwort zu wählen.",
        "reset.cta":       "Passwort zurücksetzen",
        "reset.footnote":  "Dieser Link ist 1 Stunde gültig und kann nur einmal verwendet werden. Wenn Sie keine Passwort-Zurücksetzung angefordert haben, können Sie diese E-Mail ignorieren — Ihr Konto bleibt sicher. Dies ist eine automatische Nachricht — Antworten an diese Adresse werden nicht empfangen.",
        "reset.text": (
            "Wir haben eine Anfrage erhalten, das Passwort für Ihr Traveldex-Konto zurückzusetzen.\n\n"
            "Setzen Sie Ihr Passwort hier zurück:\n{link}\n\n"
            "Dieser Link ist 1 Stunde gültig. Wenn Sie dies nicht angefordert haben, können Sie diese E-Mail ignorieren.\n\n"
            "— Traveldex"
        ),

        "assignment.subject_fallback": "Wo sollen wir diese Buchung hinzufügen?",
        "assignment.heading":  "Wo sollen wir das hinzufügen?",
        "assignment.intro":    "Wir haben Ihre weitergeleitete E-Mail verarbeitet, waren uns aber nicht sicher, welcher Reise wir sie zuordnen sollen. Tippen Sie unten auf eine Schaltfläche, um sie zuzuweisen:",
        "assignment.footnote": "Haben Sie das nicht weitergeleitet? Sie können diese E-Mail ignorieren.",
        "assignment.cta":      "Traveldex öffnen",
        "assignment.btn_new_trip": "✦ Neue Reise erstellen",
        "assignment.btn_add_to":   "Zu {label} hinzufügen",
        "assignment.text_intro": "Wir haben Ihre weitergeleitete E-Mail verarbeitet, waren uns aber nicht sicher, welcher Reise wir sie zuordnen sollen.\n\nTippen Sie auf einen der folgenden Links, um die Segmente zuzuweisen:\n\n",
        "assignment.text_new_trip": "  Neue Reise erstellen: {url}\n",
        "assignment.text_add_to":   "  Zu {label} hinzufügen: {url}\n",
        "assignment.text_outro":    "\n\nOder öffnen Sie Traveldex, um es manuell zu verwalten: {api_url}\n\n— Traveldex",

        "ingest.subject_fallback": "Ihr Traveldex-Reiseprogramm wurde aktualisiert",
        "ingest.ok_heading_created": "Reise erstellt ✨ und {count} {segword} hinzugefügt",
        "ingest.ok_heading_added":   "{count} {segword} zu Ihrem Reiseprogramm hinzugefügt",
        "ingest.ok_intro":       "Wir haben Ihre weitergeleitete E-Mail verarbeitet und Folgendes zu Traveldex hinzugefügt:",
        "ingest.ok_trip_new_label": "Neue Reise:",
        "ingest.ok_trip_label":     "Reise:",
        "ingest.ok_footnote": "Fragen oder Korrekturen? Antworten Sie auf diese E-Mail oder bearbeiten Sie direkt in Traveldex.",
        "ingest.ok_text": "Wir haben Ihre weitergeleitete E-Mail verarbeitet und {count} {segword} zu Traveldex hinzugefügt{trip_suffix}:\n\n{seg_lines}\n\nReise ansehen: {app_url}\n\n— Traveldex",

        "ingest.no_segments_heading": "Wir konnten keine Reisedetails finden",
        "ingest.no_segments_body1": "Wir haben Ihre weitergeleitete E-Mail erhalten, konnten aber keine Reisesegmente daraus extrahieren.",
        "ingest.no_segments_body2": "Das kann bei stark formatierten E-Mails oder gescannten Dokumenten vorkommen. Sie können Segmente manuell in der App hinzufügen oder eine Nur-Text-Version weiterleiten.",
        "ingest.no_segments_footnote": "Falls das öfter vorkommt, antworten Sie auf diese E-Mail — wir schauen uns das an.",
        "ingest.no_segments_text": (
            "Wir haben Ihre weitergeleitete E-Mail erhalten, konnten aber keine Reisesegmente extrahieren.\n\n"
            "Sie können Segmente manuell in der App hinzufügen oder eine Nur-Text-Version weiterleiten.\n\n"
            "Traveldex öffnen: {app_url}\n\n— Traveldex"
        ),

        "ingest.no_trip_heading": "Ihre E-Mail konnte keiner Reise zugeordnet werden",
        "ingest.no_trip_body1": "Wir haben Ihre E-Mail verarbeitet, konnten aber keine passende Reise in Ihrem Konto finden.",
        "ingest.no_trip_body2": "Öffnen Sie Traveldex, um zuerst eine Reise zu erstellen, und leiten Sie die E-Mail dann erneut weiter — oder fügen Sie das Segment manuell hinzu.",
        "ingest.no_trip_footnote": "Brauchen Sie Hilfe? Antworten Sie auf diese E-Mail.",
        "ingest.no_trip_text": (
            "Wir haben Ihre E-Mail verarbeitet, konnten aber keine passende Reise in Ihrem Konto finden.\n\n"
            "Erstellen Sie zuerst eine Reise in Traveldex und leiten Sie die E-Mail dann erneut weiter.\n\n"
            "Traveldex öffnen: {app_url}\n\n— Traveldex"
        ),

        "ingest.error_heading": "Etwas ist schiefgelaufen",
        "ingest.error_body1": "Wir haben Ihre E-Mail erhalten, sind bei der Verarbeitung aber auf ein Problem gestossen.",
        "ingest.error_body2": "Bitte leiten Sie sie erneut weiter oder fügen Sie Ihre Reisedetails manuell hinzu.",
        "ingest.error_footnote": "Falls das öfter vorkommt, antworten Sie auf diese E-Mail — wir sehen uns das an.",
        "ingest.error_text": (
            "Wir haben Ihre E-Mail erhalten, sind bei der Verarbeitung aber auf ein Problem gestossen.\n\n"
            "Bitte leiten Sie sie erneut weiter oder fügen Sie Ihre Reisedetails manuell hinzu.\n\n"
            "Traveldex öffnen: {app_url}\n\n— Traveldex"
        ),

        "ingest.cta": "Traveldex öffnen",
        "unregistered.subject": "Traveldex — diese E-Mail-Adresse ist uns nicht bekannt",
        "unregistered.heading": "E-Mail nicht erkannt",
        "unregistered.body1": "Wir haben Ihre weitergeleitete E-Mail erhalten, konnten aber kein Traveldex-Konto finden, das auf <strong style=\"color:#0a2540\">{to}</strong> registriert ist.",
        "unregistered.body2": "Es gibt zwei Möglichkeiten, das zu beheben:",
        "unregistered.li_new": "<strong>Neu bei Traveldex?</strong> Erstellen Sie ein kostenloses Konto — verwenden Sie bei der Registrierung genau diese E-Mail-Adresse.",
        "unregistered.li_existing": "<strong>Haben Sie bereits ein Konto?</strong> Melden Sie sich an und fügen Sie <em>{to}</em> als Quell-E-Mail in Ihrem Profil hinzu.",
        "unregistered.footnote": "Sie erhalten diese E-Mail, weil jemand eine Reisebestätigung von dieser Adresse an add@traveldex.ch weitergeleitet hat.",
        "unregistered.cta": "Konto erstellen",
        "unregistered.text": (
            "Hallo,\n\n"
            "Wir haben Ihre weitergeleitete E-Mail erhalten, konnten {to} aber keinem Traveldex-Konto zuordnen.\n\n"
            "Es gibt zwei Möglichkeiten, das zu beheben:\n"
            "1. Erstellen Sie ein neues Traveldex-Konto mit dieser E-Mail-Adresse:\n   {register_url}\n\n"
            "2. Haben Sie bereits ein Konto? Fügen Sie {to} als Quell-E-Mail in Ihrem Profil hinzu:\n   {profile_url}\n\n"
            "Sobald das eingerichtet ist, leiten Sie Ihre Reisebestätigungen an add@traveldex.ch weiter, "
            "und wir erstellen automatisch Ihr Reiseprogramm.\n\n"
            "— Traveldex"
        ),
    },
}


_STATIC_LOCALES_DIR = os.path.join(os.path.dirname(__file__), "..", "..", "static", "locales")
_shared_ui_strings_cache = {}

# ── trip-starting-soon reminder strings ─────────────────────────────────────
EMAIL_STRINGS["en"].update({
    "reminder.subject":      "Pack your bags: {trip} starts {when}",
    "reminder.heading":      "Pack your bags!",
    "reminder.when_today":    "today",
    "reminder.when_tomorrow": "tomorrow",
    "reminder.when_weekday":  "on {weekday}",
    "reminder.when_date":     "on {date}",
    "reminder.body_html":    "Your trip <strong style=\"color:#0a2540\">{trip}</strong> starts {when}. Open your itinerary to check everything, make updates or share your plans.",
    "reminder.first_up":     "First up",
    "reminder.cta":          "View itinerary",
    "reminder.footnote":     "You're getting this because trip reminders are switched on for your Traveldex account. <a href=\"{unsub_url}\" style=\"color:#0568c4;\">Turn off trip reminders</a>, or change how many days ahead we send them, under Settings in Traveldex. This is an automated message — replies to this address aren't received.",
    "reminder.text": (
        "Pack your bags! {trip} starts {when}.\n\n"
        "First up: {first}\n\n"
        "View your itinerary: {link}\n\n"
        "Turn off trip reminders: {unsub_url}\n\n— Traveldex"
    ),
    "reminder.unsub_title":   "Trip reminders",
    "reminder.unsub_confirm": "Turn off trip reminder emails for your account?",
    "reminder.unsub_btn":     "Turn off reminders",
    "reminder.unsub_done_title": "Reminders turned off",
    "reminder.unsub_done":    "You won't get trip-starting-soon emails any more. You can turn them back on any time under Settings in Traveldex.",
    "reminder.unsub_invalid": "This link isn't valid any more. Please manage reminders under Settings in Traveldex.",
    "reminder.open_app":      "Open Traveldex",
})
EMAIL_STRINGS["de"].update({
    "reminder.subject":      "Koffer packen: {trip} beginnt {when}",
    "reminder.heading":      "Koffer packen!",
    "reminder.when_today":    "heute",
    "reminder.when_tomorrow": "morgen",
    "reminder.when_weekday":  "am {weekday}",
    "reminder.when_date":     "am {date}",
    "reminder.body_html":    "Ihre Reise <strong style=\"color:#0a2540\">{trip}</strong> beginnt {when}. Öffnen Sie Ihr Reiseprogramm, um alles zu prüfen, Änderungen vorzunehmen oder Ihre Pläne zu teilen.",
    "reminder.first_up":     "Als Erstes",
    "reminder.cta":          "Reiseprogramm ansehen",
    "reminder.footnote":     "Sie erhalten diese E-Mail, weil Reiseerinnerungen für Ihr Traveldex-Konto aktiviert sind. <a href=\"{unsub_url}\" style=\"color:#0568c4;\">Reiseerinnerungen ausschalten</a> oder die Vorlaufzeit unter Einstellungen in Traveldex ändern. Dies ist eine automatische Nachricht — Antworten an diese Adresse werden nicht empfangen.",
    "reminder.text": (
        "Koffer packen! {trip} beginnt {when}.\n\n"
        "Als Erstes: {first}\n\n"
        "Reiseprogramm ansehen: {link}\n\n"
        "Reiseerinnerungen ausschalten: {unsub_url}\n\n— Traveldex"
    ),
    "reminder.unsub_title":   "Reiseerinnerungen",
    "reminder.unsub_confirm": "Reiseerinnerungen per E-Mail für Ihr Konto ausschalten?",
    "reminder.unsub_btn":     "Erinnerungen ausschalten",
    "reminder.unsub_done_title": "Erinnerungen ausgeschaltet",
    "reminder.unsub_done":    "Sie erhalten keine E-Mails mehr kurz vor Reisebeginn. Unter Einstellungen in Traveldex können Sie sie jederzeit wieder einschalten.",
    "reminder.unsub_invalid": "Dieser Link ist nicht mehr gültig. Bitte verwalten Sie die Erinnerungen unter Einstellungen in Traveldex.",
    "reminder.open_app":      "Traveldex öffnen",
})
_WEEKDAYS = {
    "en": ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"],
    "de": ["Montag", "Dienstag", "Mittwoch", "Donnerstag", "Freitag", "Samstag", "Sonntag"],
}



# ── duplicate-booking reply strings ───────────────────────────────────────────
EMAIL_STRINGS["en"].update({
    "ingest.dup_heading":  "Already in your itinerary",
    "ingest.dup_body1":    "These bookings were already in Traveldex, so nothing was added twice.",
    "ingest.dup_body2":    "Any new details from this message were merged into the existing entries.",
    "ingest.dup_text":     "These bookings were already in Traveldex, so nothing was added twice. Any new details were merged into the existing entries.\n\nOpen your itinerary: {app_url}\n\n— Traveldex",
    "ingest.dup_footnote": "You're receiving this because you sent a travel confirmation to Traveldex.",
    "ingest.overlap_heading": "Possible double booking",
    "ingest.overlap_body": "The entries below look like a second booking of something you already have (same hotel and dates, or same flight), under a different reference. If the new one replaces the old one, forward the cancellation email here, or open Traveldex and mark the old one as cancelled. Nothing was cancelled automatically.",
    "ingest.overlap_text": "Possible double booking: {items}. If the new booking replaces the old one, forward the cancellation email here, or mark the old one as cancelled in Traveldex. Nothing was cancelled automatically.",
    "ingest.overlap_item": "{label}: new reference {new_ref}, existing reference {ref}",
    "ingest.times_heading": "Flight times updated",
    "ingest.times_body": "The airline changed these times. Traveldex now shows the new ones:",
    "ingest.times_item": "{label}: {old} → {new}",
    "ingest.times_src": "from a message dated {date}",
    "ingest.times_pending": "proposed by the airline, not yet confirmed (a later booking or e-ticket will confirm it)",
    "ingest.times_text": "Flight times updated: {items}.",
    "ingest.xfer_arr": "Check your transfer ({tlabel}) at {when}: the flight now arrives at {new} (was {old}).",
    "ingest.xfer_dep": "Check your transfer ({tlabel}) at {when}: the flight now departs at {new} (was {old}).",
    "ingest.kept_heading": "Newer times kept",
    "ingest.kept_body": "Traveldex already has newer information than this message, so these times were not changed:",
    "ingest.kept_item": "{label}: kept {kept} (this message shows {seen}{date_part})",
    "ingest.kept_text": "Newer times kept, nothing changed: {items}.",
    "ingest.cancel_heading": "Marked as cancelled",
    "ingest.cancel_body1": "These bookings were cancelled, so Traveldex marked them as cancelled in your itinerary.",
    "ingest.cancel_body2": "They stay visible, struck through, and you will get no reminders or alerts for them. Delete them whenever you like.",
    "ingest.cancel_text": "These bookings were cancelled, so Traveldex marked them as cancelled in your itinerary. They stay visible, struck through, and you will get no reminders or alerts for them.\n\nOpen your itinerary: {app_url}\n\n— Traveldex",
    "ingest.cu_heading": "Cancellation received",
    "ingest.cu_body": "This message says a booking was cancelled, but that booking is not in Traveldex, so there was nothing to change.",
    "ingest.cu_text": "This message says a booking was cancelled, but that booking is not in Traveldex, so there was nothing to change.\n\nOpen your itinerary: {app_url}\n\n— Traveldex",
})
EMAIL_STRINGS["de"].update({
    "ingest.dup_heading":  "Bereits in Ihrem Reiseprogramm",
    "ingest.dup_body1":    "Diese Buchungen waren bereits in Traveldex, daher wurde nichts doppelt hinzugefügt.",
    "ingest.dup_body2":    "Neue Details aus dieser Nachricht wurden in die bestehenden Einträge übernommen.",
    "ingest.dup_text":     "Diese Buchungen waren bereits in Traveldex, daher wurde nichts doppelt hinzugefügt. Neue Details wurden in die bestehenden Einträge übernommen.\n\nReiseprogramm öffnen: {app_url}\n\n— Traveldex",
    "ingest.dup_footnote": "Sie erhalten diese Nachricht, weil Sie eine Reisebestätigung an Traveldex gesendet haben.",
    "ingest.overlap_heading": "Mögliche Doppelbuchung",
    "ingest.overlap_body": "Die folgenden Einträge sehen nach einer zweiten Buchung von etwas aus, das Sie schon haben (gleiches Hotel und gleiche Daten, oder gleicher Flug), mit einer anderen Referenz. Wenn die neue die alte ersetzt, leiten Sie die Stornierungs-E-Mail hierher weiter oder markieren Sie die alte in Traveldex als storniert. Es wurde nichts automatisch storniert.",
    "ingest.overlap_text": "Mögliche Doppelbuchung: {items}. Wenn die neue Buchung die alte ersetzt, leiten Sie die Stornierungs-E-Mail hierher weiter oder markieren Sie die alte in Traveldex als storniert. Es wurde nichts automatisch storniert.",
    "ingest.overlap_item": "{label}: neue Referenz {new_ref}, bestehende Referenz {ref}",
    "ingest.times_heading": "Flugzeiten aktualisiert",
    "ingest.times_body": "Die Airline hat diese Zeiten geändert. Traveldex zeigt jetzt die neuen:",
    "ingest.times_item": "{label}: {old} → {new}",
    "ingest.times_src": "aus einer Nachricht vom {date}",
    "ingest.times_pending": "von der Airline vorgeschlagen, noch nicht bestätigt (eine spätere Buchung oder ein E-Ticket bestätigt sie)",
    "ingest.times_text": "Flugzeiten aktualisiert: {items}.",
    "ingest.xfer_arr": "Bitte Transfer prüfen ({tlabel}) um {when}: Der Flug landet jetzt um {new} (vorher {old}).",
    "ingest.xfer_dep": "Bitte Transfer prüfen ({tlabel}) um {when}: Der Flug startet jetzt um {new} (vorher {old}).",
    "ingest.kept_heading": "Neuere Zeiten beibehalten",
    "ingest.kept_body": "Traveldex hat bereits neuere Informationen als diese Nachricht, daher wurden diese Zeiten nicht geändert:",
    "ingest.kept_item": "{label}: beibehalten {kept} (diese Nachricht zeigt {seen}{date_part})",
    "ingest.kept_text": "Neuere Zeiten beibehalten, nichts geändert: {items}.",
    "ingest.cancel_heading": "Als storniert markiert",
    "ingest.cancel_body1": "Diese Buchungen wurden storniert, daher hat Traveldex sie in Ihrem Reiseprogramm als storniert markiert.",
    "ingest.cancel_body2": "Sie bleiben sichtbar, durchgestrichen, und Sie erhalten dafür keine Erinnerungen oder Warnungen. Sie können sie jederzeit löschen.",
    "ingest.cancel_text": "Diese Buchungen wurden storniert, daher hat Traveldex sie in Ihrem Reiseprogramm als storniert markiert. Sie bleiben sichtbar, durchgestrichen, und Sie erhalten dafür keine Erinnerungen oder Warnungen.\n\nReiseprogramm öffnen: {app_url}\n\n— Traveldex",
    "ingest.cu_heading": "Stornierung erhalten",
    "ingest.cu_body": "Diese Nachricht meldet eine Stornierung, aber die Buchung ist nicht in Traveldex, daher gab es nichts zu ändern.",
    "ingest.cu_text": "Diese Nachricht meldet eine Stornierung, aber die Buchung ist nicht in Traveldex, daher gab es nichts zu ändern.\n\nReiseprogramm öffnen: {app_url}\n\n— Traveldex",
})


# ── "details still missing" note strings ──────────────────────────────────────
EMAIL_STRINGS["en"].update({
    "ingest.poor_heading": "Some details are still missing",
    "ingest.poor_body": "We couldn't find everything Traveldex normally shows for the entries below. When the airline, hotel or operator sends more information (tickets, confirmation, check-in details), forward that email to this address too. Traveldex will complete the existing entries and won't add anything twice.",
    "ingest.poor_text": "Some details are still missing for: {items}. When more information arrives (tickets, confirmation, check-in details), forward that email here too. Traveldex will complete the existing entries and won't add anything twice.",
    "ingest.poor_field.origin": "from / location",
    "ingest.poor_field.destination": "to / check-out",
    "ingest.poor_field.departs_time": "departure time",
    "ingest.poor_field.departs_at": "date",
    "ingest.poor_field.arrives_at": "arrival time",
    "ingest.poor_field.carrier": "carrier / flight number",
    "ingest.poor_field.confirmation_ref": "booking reference",
})
EMAIL_STRINGS["de"].update({
    "ingest.poor_heading": "Einige Details fehlen noch",
    "ingest.poor_body": "Für die folgenden Einträge konnten wir nicht alles finden, was Traveldex normalerweise anzeigt. Sobald die Fluggesellschaft, das Hotel oder der Anbieter weitere Informationen schickt (Tickets, Bestätigung, Check-in-Details), leiten Sie diese E-Mail ebenfalls an diese Adresse weiter. Traveldex ergänzt die bestehenden Einträge und fügt nichts doppelt hinzu.",
    "ingest.poor_text": "Einige Details fehlen noch bei: {items}. Sobald weitere Informationen eintreffen (Tickets, Bestätigung, Check-in-Details), leiten Sie die E-Mail ebenfalls hierher weiter. Traveldex ergänzt die bestehenden Einträge und fügt nichts doppelt hinzu.",
    "ingest.poor_field.origin": "Von / Ort",
    "ingest.poor_field.destination": "Nach / Check-out",
    "ingest.poor_field.departs_time": "Abflugzeit",
    "ingest.poor_field.departs_at": "Datum",
    "ingest.poor_field.arrives_at": "Ankunftszeit",
    "ingest.poor_field.carrier": "Airline / Flugnummer",
    "ingest.poor_field.confirmation_ref": "Buchungsreferenz",
})

EMAIL_STRINGS["en"].update({
    "unverified.subject": "Traveldex — please confirm your account first",
    "unverified.heading": "Account not confirmed yet",
    "unverified.text": (
        "Hi {username},\n\n"
        "We received your forwarded email, but your Traveldex account for {to} "
        "hasn't been confirmed yet — so we can't file anything to it.\n\n"
        "Look for the \"Confirm your Traveldex account\" email we sent when you "
        "first signed up (check spam/promotions if it's not in your inbox), and "
        "click the confirmation link there. That link is still valid.\n\n"
        "Once confirmed, forward this email again to add@traveldex.ch and we'll "
        "build your itinerary automatically.\n\n"
        "— Traveldex"
    ),
    "unverified.body1": "We received your forwarded email, but your account for <strong style=\"color:#0a2540\">{to}</strong> hasn&#39;t been confirmed yet — so we can&#39;t file anything to it.",
    "unverified.body2": "Look for the <strong>\"Confirm your Traveldex account\"</strong> email from when you first signed up (check spam/promotions too) and click the confirmation link — it's still valid. Then just forward this booking email again.",
    "pendingsrc.subject": "Traveldex — please confirm this email address first",
    "pendingsrc.heading": "Source email not confirmed yet",
    "pendingsrc.text": (
        "Hi,\n\n"
        "We received your forwarded email. {to} was already added to a Traveldex "
        "account as a source email, but it was never confirmed — so we can't "
        "file anything to it yet.\n\n"
        "Look for the \"Confirm your Traveldex source email\" message sent to "
        "{to} (check spam/promotions too) and click the confirmation link there.\n\n"
        "Once confirmed, forward this email again to add@traveldex.ch.\n\n"
        "— Traveldex"
    ),
    "pendingsrc.body1": "<strong style=\"color:#0a2540\">{to}</strong> was already added as a source email on a Traveldex account, but it was never confirmed — so we can&#39;t file anything to it yet.",
    "pendingsrc.body2": "Look for the <strong>\"Confirm your Traveldex source email\"</strong> message sent to this address (check spam/promotions too) and click the confirmation link. Then just forward this booking email again.",
    "bounce.cta": "Open Traveldex",
})
EMAIL_STRINGS["de"].update({
    "unverified.subject": "Traveldex — bitte bestätige zuerst dein Konto",
    "unverified.heading": "Konto noch nicht bestätigt",
    "unverified.text": (
        "Hallo {username},\n\n"
        "wir haben deine weitergeleitete E-Mail erhalten, aber dein Traveldex-Konto für {to} "
        "ist noch nicht bestätigt — deshalb können wir nichts darin ablegen.\n\n"
        "Suche nach der E-Mail «Bestätige dein Traveldex-Konto», die wir dir bei der "
        "Registrierung geschickt haben (schau auch im Spam-/Werbeordner nach), und "
        "klicke dort auf den Bestätigungslink. Der Link ist weiterhin gültig.\n\n"
        "Sobald dein Konto bestätigt ist, leite diese E-Mail erneut an add@traveldex.ch weiter, "
        "dann erstellen wir dein Reiseprogramm automatisch.\n\n"
        "— Traveldex"
    ),
    "unverified.body1": "Wir haben deine weitergeleitete E-Mail erhalten, aber dein Konto für <strong style=\"color:#0a2540\">{to}</strong> ist noch nicht bestätigt — deshalb können wir nichts darin ablegen.",
    "unverified.body2": "Suche nach der E-Mail <strong>«Bestätige dein Traveldex-Konto»</strong> von deiner Registrierung (auch im Spam-/Werbeordner) und klicke auf den Bestätigungslink — er ist weiterhin gültig. Leite dann diese Buchungs-E-Mail einfach erneut weiter.",
    "pendingsrc.subject": "Traveldex — bitte bestätige zuerst diese E-Mail-Adresse",
    "pendingsrc.heading": "Quell-E-Mail noch nicht bestätigt",
    "pendingsrc.text": (
        "Hallo,\n\n"
        "wir haben deine weitergeleitete E-Mail erhalten. {to} wurde bereits als Quell-E-Mail "
        "zu einem Traveldex-Konto hinzugefügt, aber nie bestätigt — deshalb können wir "
        "noch nichts darin ablegen.\n\n"
        "Suche nach der Nachricht «Bestätige deine Traveldex-Quell-E-Mail» an "
        "{to} (auch im Spam-/Werbeordner) und klicke dort auf den Bestätigungslink.\n\n"
        "Sobald die Adresse bestätigt ist, leite diese E-Mail erneut an add@traveldex.ch weiter.\n\n"
        "— Traveldex"
    ),
    "pendingsrc.body1": "<strong style=\"color:#0a2540\">{to}</strong> wurde bereits als Quell-E-Mail zu einem Traveldex-Konto hinzugefügt, aber nie bestätigt — deshalb können wir noch nichts darin ablegen.",
    "pendingsrc.body2": "Suche nach der Nachricht <strong>«Bestätige deine Traveldex-Quell-E-Mail»</strong> an diese Adresse (auch im Spam-/Werbeordner) und klicke auf den Bestätigungslink. Leite dann diese Buchungs-E-Mail einfach erneut weiter.",
    "bounce.cta": "Traveldex öffnen",
})


# Fields each segment type is expected to have to meet the app's standard.
_EXPECTED_FIELDS = {
    "flight": ["origin", "destination", "departs_time", "arrives_at", "carrier", "confirmation_ref"],
    "train":  ["origin", "destination", "departs_time", "arrives_at", "confirmation_ref"],
    "hotel":  ["origin", "departs_at", "destination", "confirmation_ref"],
    "car":    ["origin", "destination", "departs_time"],
    "taxi":   ["origin", "destination", "departs_time"],
}
_DEFAULT_EXPECTED = ["departs_at", "origin"]

def _poor_segments(segs, lang="en"):
    """[(label, [missing field names])] for segments missing 2+ expected fields."""
    out = []
    for s in (segs or []):
        if s.get("cancelled"):
            continue
        t = (s.get("type") or "other").lower()
        miss = []
        for f in _EXPECTED_FIELDS.get(t, _DEFAULT_EXPECTED):
            if f == "departs_time":
                d = str(s.get("departs_at") or "")
                ok = "T" in d and not d.split("T", 1)[1].startswith("00:00")
            elif f == "origin":
                ok = bool(s.get("origin") or s.get("address"))
            else:
                ok = bool(s.get(f))
            if not ok:
                miss.append(_t(lang, "ingest.poor_field." + f))
        if len(miss) >= 2:
            route = " → ".join(x for x in (s.get("origin"), s.get("destination")) if x and t != "hotel") or (s.get("origin") or s.get("carrier") or "")
            _lbl = _t(lang, "type." + t + ".label")
            if _lbl == "type." + t + ".label":      # custom/unknown type: no translation
                _lbl = t.capitalize()
            out.append((f"{_lbl} {route}".strip(), miss))
    return out

def _shared_ui_strings(lang: str) -> dict:
    """The app's own locale JSON (static/locales/{lang}.json), used as a
    shared-terminology fallback: a term already translated for the UI
    (keyed "shared.*") is reused here instead of being retranslated in
    EMAIL_STRINGS, so wording can't drift between the app and its emails.
    Cached per-process; missing/unreadable files just yield no shared terms."""
    if lang not in _shared_ui_strings_cache:
        try:
            path = os.path.join(_STATIC_LOCALES_DIR, f"{lang}.json")
            with open(path, encoding="utf-8") as f:
                _shared_ui_strings_cache[lang] = json.load(f)
        except (OSError, json.JSONDecodeError):
            _shared_ui_strings_cache[lang] = {}
    return _shared_ui_strings_cache[lang]


def _t(lang: str, key: str, **vars) -> str:
    """Look up an email string: EMAIL_STRINGS[lang] → the app's own UI strings
    for that language (shared terminology) → EMAIL_STRINGS['en'] → the app's
    English UI strings → the key itself."""
    val = (EMAIL_STRINGS.get(lang) or {}).get(key)
    if val is None:
        val = _shared_ui_strings(lang).get(key)
    if val is None:
        val = EMAIL_STRINGS["en"].get(key)
    if val is None:
        val = _shared_ui_strings("en").get(key, key)
    return val.format(**vars) if vars else val


def _norm_lang(lang):
    return lang if lang in SUPPORTED_EMAIL_LANGUAGES else "en"


# Plural-category rule per language — mirrors static/js/i18n.js's PLURAL_RULES
# so the two runtimes pick the same grammatical form for the same count.
# _default covers English, German and most other Germanic/Romance languages
# (singular only for exactly 1); a language with richer plural forms needs
# its own entry here, same as on the JS side.
_PLURAL_RULES = {}

def _plural_category(lang: str, n: int) -> str:
    rule = _PLURAL_RULES.get(lang)
    if rule:
        return rule(n)
    return "one" if n == 1 else "other"


def _tc(lang: str, base_key: str, n: int, **vars) -> str:
    """tc('shared.segment', 3, lang='de') → picks base_key_<category> by
    count, where the category comes from _plural_category(). Falls back to
    base_key_other if that specific category has no string anywhere."""
    category = _plural_category(lang, n)
    key = f"{base_key}_{category}"
    has_key = (
        key in (EMAIL_STRINGS.get(lang) or {}) or key in _shared_ui_strings(lang)
        or key in EMAIL_STRINGS["en"] or key in _shared_ui_strings("en")
    )
    if not has_key and category != "other":
        key = f"{base_key}_other"
    return _t(lang, key, n=n, **vars)


def send_email(to: str, subject: str, html: str, text: str, from_email: str = None, headers: dict = None):
    """from_email overrides the default sender (add@traveldex.ch) — used for
    verification/reset emails, which go out as NOREPLY_EMAIL: that mailbox
    silently discards anything sent to it (see /etc/postfix/virtual_traveldex),
    so a user replying to "did you request this reset?" doesn't vanish into
    the booking-email parser or bounce weirdly."""
    sender = from_email or FROM_EMAIL
    msg = MIMEMultipart("alternative")
    msg["Subject"] = subject
    msg["From"]    = f"Traveldex <{sender}>"
    msg["To"]      = to
    for k, v in (headers or {}).items():
        msg[k] = v
    msg.attach(MIMEText(text, "plain"))
    msg.attach(MIMEText(html, "html"))
    with smtplib.SMTP("localhost") as s:
        s.sendmail(sender, [to], msg.as_string())


def _email_template(heading: str, body_html: str, cta_url: str, cta_label: str, footnote: str, contact_email: str = None, lang: str = "en") -> str:
    """Branded HTML email — Traveldex visual identity."""
    return f"""<!DOCTYPE html>
<html lang="{lang}">
<head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{heading}</title></head>
<body style="margin:0;padding:0;background:#e9f4fc;font-family:'DM Sans',Arial,sans-serif;">
<table width="100%" cellpadding="0" cellspacing="0" style="background:#e9f4fc;padding:40px 16px;">
<tr><td align="center">
<table width="520" cellpadding="0" cellspacing="0" style="max-width:520px;width:100%;">
  <tr><td style="padding-bottom:24px;text-align:center;">
    <span style="font-family:Georgia,serif;font-size:22px;font-weight:700;color:#0a2540;letter-spacing:.5px;">
      &#10022; Traveldex
    </span>
  </td></tr>
  <tr><td style="background:#ffffff;border-radius:12px;padding:40px 36px;box-shadow:0 2px 8px rgba(10,37,64,.08);">
    <h1 style="margin:0 0 16px;font-family:Georgia,serif;font-size:26px;font-weight:700;color:#0a2540;line-height:1.2;">
      {heading}
    </h1>
    {body_html}
    <table cellpadding="0" cellspacing="0" style="margin:32px 0 0;">
      <tr><td style="background:#0568c4;border-radius:8px;">
        <a href="{cta_url}" style="display:inline-block;padding:14px 32px;color:#fff;
           font-family:'DM Sans',Arial,sans-serif;font-size:15px;font-weight:600;
           text-decoration:none;letter-spacing:.2px;">{cta_label}</a>
      </td></tr>
    </table>
    <p style="margin:20px 0 0;font-size:12px;color:#5c7891;word-break:break-all;">
      Or copy this link: <a href="{cta_url}" style="color:#0568c4;">{cta_url}</a>
    </p>
    <hr style="margin:32px 0;border:none;border-top:1px solid #d8ecf9;">
    <p style="margin:0;font-size:12px;color:#5c7891;line-height:1.6;">{footnote}</p>
  </td></tr>
  <tr><td style="padding-top:24px;text-align:center;">
    <p style="margin:0;font-size:11px;color:#8fa8bd;">Traveldex &middot; {contact_email or "add@traveldex.ch"}</p>
  </td></tr>
</table>
</td></tr>
</table>
</body></html>"""


def send_verification_email(to: str, username: str, token: str, lang: str = "en"):
    lang = _norm_lang(lang)
    link = f"{FRONTEND_URL}/api/auth/verify-email?token={token}"
    subject = _t(lang, "verify.subject")
    text = (
        f"{_t(lang, 'verify.greeting', username=username)}\n\n"
        f"{_t(lang, 'verify.text', link=link)}"
    )
    body = (
        f"<p style=\"margin:0 0 16px;font-size:16px;color:#3d5872;line-height:1.6;\">"
        f"  {_t(lang, 'verify.greeting_html', username=username)}"
        f"</p>"
        f"<p style=\"margin:0;font-size:15px;color:#3d5872;line-height:1.7;\">"
        f"  {_t(lang, 'verify.body_html')}"
        f"</p>"
    )
    html = _email_template(
        heading=_t(lang, "verify.heading"),
        body_html=body,
        cta_url=link,
        cta_label=_t(lang, "verify.cta"),
        footnote=_t(lang, "verify.footnote"),
        contact_email=NOREPLY_EMAIL,
        lang=lang,
    )
    send_email(to, subject, html, text, from_email=NOREPLY_EMAIL)


def send_reset_email(to: str, username: str, token: str, lang: str = "en"):
    lang = _norm_lang(lang)
    link = f"{FRONTEND_URL}/reset-password?token={token}"
    subject = _t(lang, "reset.subject")
    text = (
        f"{_t(lang, 'verify.greeting', username=username)}\n\n"
        f"{_t(lang, 'reset.text', link=link)}"
    )
    body = (
        f"<p style=\"margin:0 0 16px;font-size:16px;color:#3d5872;line-height:1.6;\">"
        f"  {_t(lang, 'verify.greeting_html', username=username)}"
        f"</p>"
        f"<p style=\"margin:0;font-size:15px;color:#3d5872;line-height:1.7;\">"
        f"  {_t(lang, 'reset.body_html')}"
        f"</p>"
    )
    html = _email_template(
        heading=_t(lang, "reset.heading"),
        body_html=body,
        cta_url=link,
        cta_label=_t(lang, "reset.cta"),
        footnote=_t(lang, "reset.footnote"),
        contact_email=NOREPLY_EMAIL,
        lang=lang,
    )
    send_email(to, subject, html, text, from_email=NOREPLY_EMAIL)


SEGMENT_ICONS = {
    "flight":   "✈",
    "train":    "🚄",
    "hotel":    "🏨",
    "car":      "🚗",
    "activity": "🎟",
    "other":    "📌",
}

def _fmt_segment_row(seg_data: dict) -> str:
    """One-line summary of a segment for the reply email."""
    icon  = SEGMENT_ICONS.get(seg_data.get("type", "other"), "📌")
    typ   = (seg_data.get("type") or "segment").capitalize()
    orig  = seg_data.get("origin") or ""
    dest  = seg_data.get("destination") or ""
    route = f"{orig} → {dest}" if orig and dest else (orig or dest or "")
    date  = ""
    dep   = seg_data.get("departs_at") or seg_data.get("check_in") or ""
    if dep and "T" in dep:
        date = dep[:10]
    elif dep:
        date = dep[:10]
    carrier = seg_data.get("carrier") or seg_data.get("hotel_name") or ""
    ref     = seg_data.get("confirmation_ref") or ""

    parts = [p for p in [route, carrier, ref] if p]
    detail = " · ".join(parts)
    line = f"{icon} {typ}"
    if date:    line += f" &nbsp;·&nbsp; {date}"
    if detail:  line += f" &nbsp;·&nbsp; {detail}"
    return line


def send_assignment_email(to: str, subject: str, segments_data: list, trips_and_tokens: list, lang: str = "en"):
    """
    Send a 'where should we add this?' email.
    trips_and_tokens: list of (token_str, trip_or_None)
    """
    lang = _norm_lang(lang)
    api_url = os.getenv("FRONTEND_URL", "https://traveldex.ch")
    resolve_base = f"{api_url}/api/emails/resolve"
    reply_subject = f"Re: {subject}" if subject else _t(lang, "assignment.subject_fallback")

    seg_rows = "".join(
        '<li style="padding:6px 0;border-bottom:1px solid #d8ecf9;font-size:14px;color:#3d5872;">' +
        _fmt_segment_row(s) + "</li>"
        for s in segments_data
    )
    seg_block = (
        '<ul style="margin:0 0 24px;padding:0;list-style:none;">' + seg_rows + "</ul>"
    )

    # Build trip option buttons
    btn_style = (
        'display:inline-block;margin:6px 4px;padding:10px 18px;' +
        'background:#b5651d;color:#fff;border-radius:8px;' +
        'text-decoration:none;font-size:14px;font-weight:500'
    )
    new_style = btn_style.replace("#b5651d", "#6b7f5e")

    btns_html = ""
    btns_plain = ""
    for (tok, trip) in trips_and_tokens:
        url = f"{resolve_base}/{tok}"
        if trip is None:
            btn_label = _t(lang, "assignment.btn_new_trip")
            btns_html  += f'<a href="{url}" style="{new_style}">{btn_label}</a>\n'
            btns_plain += _t(lang, "assignment.text_new_trip", url=url)
        else:
            label = f"{trip.name}"
            if trip.start_date:
                label += f" ({trip.start_date[:7]})"
            btn_label = _t(lang, "assignment.btn_add_to", label=label)
            btns_html  += f'<a href="{url}" style="{btn_style}">{btn_label}</a>\n'
            btns_plain += _t(lang, "assignment.text_add_to", label=label, url=url)

    body_html = (
        '<p style="margin:0 0 16px;font-size:15px;color:#3d5872;line-height:1.7;">' +
        _t(lang, "assignment.intro") +
        "</p>" +
        seg_block +
        '<div style="margin:0 0 8px;">' + btns_html + "</div>"
    )
    plain = (
        _t(lang, "assignment.text_intro") +
        btns_plain +
        _t(lang, "assignment.text_outro", api_url=api_url)
    )

    html = _email_template(
        heading=_t(lang, "assignment.heading"),
        body_html=body_html,
        cta_url=api_url,
        cta_label=_t(lang, "assignment.cta"),
        footnote=_t(lang, "assignment.footnote"),
        lang=lang,
    )
    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = reply_subject
        msg["From"]    = f"Traveldex <{FROM_EMAIL}>"
        msg["To"]      = to
        msg["Reply-To"] = "Traveldex <add@traveldex.ch>"
        msg.attach(MIMEText(plain, "plain"))
        msg.attach(MIMEText(html,  "html"))
        with smtplib.SMTP("localhost") as sv:
            sv.sendmail(FROM_EMAIL, [to], msg.as_string())
    except Exception as e:
        import logging
        logging.getLogger("traveldex").warning(f"Could not send assignment email to {to}: {e}")


def send_ingest_reply(to: str, status: str, subject: str,
                      segments_data: list = None, trip_name: str = None,
                      error: str = None, trip_created: bool = False, lang: str = "en",
                      check_segments: list = None, overlaps: list = None,
                      time_changes: list = None, time_conflicts: list = None):
    """Reply to sender summarising what Traveldex did with their forwarded email."""
    lang = _norm_lang(lang)
    app_url = FRONTEND_URL
    reply_subject = f"Re: {subject}" if subject else _t(lang, "ingest.subject_fallback")

    if status == "ok" and segments_data:
        count = len(segments_data)
        segword = _tc(lang, "shared.segment", count)
        if trip_created:
            heading = _t(lang, "ingest.ok_heading_created", count=count, segword=segword)
        else:
            heading = _t(lang, "ingest.ok_heading_added", count=count, segword=segword)
        if trip_name:
            label = _t(lang, "ingest.ok_trip_new_label") if trip_created else _t(lang, "ingest.ok_trip_label")
            trip_line = (
                f'<p style="margin:0 0 20px;font-size:13px;color:#5c7891;">'
                f'{label} <strong style="color:#3d5872">{trip_name}</strong></p>'
            )
        else:
            trip_line = ""
        seg_rows = "".join(
            '<li style="padding:6px 0;border-bottom:1px solid #d8ecf9;'
            'font-size:14px;color:#3d5872;">'
            + _fmt_segment_row(s) + "</li>"
            for s in segments_data
        )
        body_html = (
            '<p style="margin:0 0 16px;font-size:15px;color:#3d5872;line-height:1.7;">'
            + _t(lang, "ingest.ok_intro")
            + "</p>"
            + trip_line
            + '<ul style="margin:0 0 8px;padding:0;list-style:none;">'
            + seg_rows + "</ul>"
        )
        plain = _t(
            lang, "ingest.ok_text",
            count=count, segword=segword,
            trip_suffix=f" ({trip_name})" if trip_name else "",
            seg_lines="\n".join(
                "  - " + _fmt_segment_row(s).replace("&nbsp;", " ").replace("·", "|")
                for s in segments_data
            ),
            app_url=app_url,
        )
        footnote = _t(lang, "ingest.ok_footnote")

    elif status == "duplicate":
        _k = "cancel" if (segments_data and all(s.get("cancelled") for s in segments_data)) else "dup"
        heading = _t(lang, f"ingest.{_k}_heading")
        trip_line = (
            f'<p style="margin:0 0 20px;font-size:13px;color:#5c7891;">'
            f'{_t(lang, "ingest.ok_trip_label")} <strong style="color:#3d5872">{trip_name}</strong></p>'
        ) if trip_name else ""
        seg_rows = "".join(
            '<li style="padding:6px 0;border-bottom:1px solid #d8ecf9;font-size:14px;color:#3d5872;">'
            + _fmt_segment_row(s) + "</li>"
            for s in (segments_data or [])
        )
        body_html = (
            '<p style="margin:0 0 12px;font-size:15px;color:#3d5872;line-height:1.7;">'
            + _t(lang, f"ingest.{_k}_body1") + "</p>"
            '<p style="margin:0 0 16px;font-size:15px;color:#3d5872;line-height:1.7;">'
            + _t(lang, f"ingest.{_k}_body2") + "</p>"
            + trip_line
            + '<ul style="margin:0 0 8px;padding:0;list-style:none;">' + seg_rows + "</ul>"
        )
        plain = _t(lang, f"ingest.{_k}_text", app_url=app_url)
        footnote = _t(lang, "ingest.dup_footnote")

    elif status == "cancel_unmatched":
        heading = _t(lang, "ingest.cu_heading")
        body_html = ('<p style="margin:0 0 16px;font-size:15px;color:#3d5872;line-height:1.7;">'
                     + _t(lang, "ingest.cu_body") + "</p>")
        plain = _t(lang, "ingest.cu_text", app_url=app_url)
        footnote = _t(lang, "ingest.dup_footnote")

    elif status == "no_segments":
        heading = _t(lang, "ingest.no_segments_heading")
        body_html = (
            '<p style="margin:0 0 16px;font-size:15px;color:#3d5872;line-height:1.7;">'
            + _t(lang, "ingest.no_segments_body1")
            + "</p>"
            '<p style="margin:0;font-size:15px;color:#3d5872;line-height:1.7;">'
            + _t(lang, "ingest.no_segments_body2")
            + "</p>"
        )
        plain = _t(lang, "ingest.no_segments_text", app_url=app_url)
        footnote = _t(lang, "ingest.no_segments_footnote")

    elif status == "no_trip":
        heading = _t(lang, "ingest.no_trip_heading")
        body_html = (
            '<p style="margin:0 0 16px;font-size:15px;color:#3d5872;line-height:1.7;">'
            + _t(lang, "ingest.no_trip_body1")
            + "</p>"
            '<p style="margin:0;font-size:15px;color:#3d5872;line-height:1.7;">'
            + _t(lang, "ingest.no_trip_body2")
            + "</p>"
        )
        plain = _t(lang, "ingest.no_trip_text", app_url=app_url)
        footnote = _t(lang, "ingest.no_trip_footnote")

    else:
        heading = _t(lang, "ingest.error_heading")
        body_html = (
            '<p style="margin:0 0 16px;font-size:15px;color:#3d5872;line-height:1.7;">'
            + _t(lang, "ingest.error_body1")
            + "</p>"
            '<p style="margin:0;font-size:15px;color:#3d5872;line-height:1.7;">'
            + _t(lang, "ingest.error_body2")
            + "</p>"
        )
        plain = _t(lang, "ingest.error_text", app_url=app_url)
        footnote = _t(lang, "ingest.error_footnote")

    if status in ("ok", "duplicate"):
        _poor = _poor_segments(check_segments if check_segments is not None else segments_data, lang)
        if _poor:
            _items = "".join(
                '<li style="padding:4px 0;font-size:14px;color:#3d5872;"><strong>' + lbl + "</strong>: " + ", ".join(m) + "</li>"
                for lbl, m in _poor
            )
            body_html += (
                '<p style="margin:20px 0 6px;font-size:15px;font-weight:600;color:#0a2540;">'
                + _t(lang, "ingest.poor_heading") + "</p>"
                '<p style="margin:0 0 8px;font-size:14px;color:#3d5872;line-height:1.7;">'
                + _t(lang, "ingest.poor_body") + "</p>"
                '<ul style="margin:0 0 8px;padding-left:20px;">' + _items + "</ul>"
            )
            plain += "\n\n" + _t(lang, "ingest.poor_text",
                                   items="; ".join(f"{lbl} ({', '.join(m)})" for lbl, m in _poor))

    if status in ("ok", "duplicate") and (time_changes or time_conflicts):
        import html as _html
        _li = lambda x: '<li style="padding:4px 0;font-size:14px;color:#3d5872;">' + x + "</li>"
        if time_changes:
            _items = []
            for c in time_changes:
                x = _t(lang, "ingest.times_item", label=c["label"], old=c["old"], new=c["new"])
                if c.get("date"):
                    x += " (" + _t(lang, "ingest.times_src", date=c["date"]) + ")"
                if c.get("pending"):
                    x += " – " + _t(lang, "ingest.times_pending")
                for _n in c.get("transfers") or []:
                    x += " ⚠ " + _t(lang, "ingest.xfer_" + _n["kind"], tlabel=_n["tlabel"], when=_n["when"],
                                    old=_n["old"], new=_n["new"])
                _items.append(x)
            if status == "duplicate":
                heading = _t(lang, "ingest.times_heading")
            body_html += (
                '<p style="margin:20px 0 6px;font-size:15px;font-weight:600;color:#0a2540;">'
                + _t(lang, "ingest.times_heading") + "</p>"
                '<p style="margin:0 0 8px;font-size:14px;color:#3d5872;line-height:1.7;">'
                + _t(lang, "ingest.times_body") + "</p>"
                '<ul style="margin:0 0 8px;padding-left:20px;">' + "".join(_li(_html.escape(x)) for x in _items) + "</ul>"
            )
            plain = _t(lang, "ingest.times_text", items="; ".join(_items)) + "\n\n" + plain
        if time_conflicts:
            _kept = []
            for c in time_conflicts:
                _kept.append(_t(lang, "ingest.kept_item", label=c["label"], kept=c["kept"], seen=c["seen"],
                                date_part=(", " + c["date"]) if c.get("date") else ""))
            body_html += (
                '<p style="margin:20px 0 6px;font-size:15px;font-weight:600;color:#0a2540;">'
                + _t(lang, "ingest.kept_heading") + "</p>"
                '<p style="margin:0 0 8px;font-size:14px;color:#3d5872;line-height:1.7;">'
                + _t(lang, "ingest.kept_body") + "</p>"
                '<ul style="margin:0 0 8px;padding-left:20px;">' + "".join(_li(_html.escape(x)) for x in _kept) + "</ul>"
            )
            plain += "\n\n" + _t(lang, "ingest.kept_text", items="; ".join(_kept))

    if status == "ok" and overlaps:
        _ov = [_t(lang, "ingest.overlap_item", label=o["label"], ref=o["ref"], new_ref=o.get("new_ref") or "—") for o in overlaps]
        body_html += (
            '<p style="margin:20px 0 6px;font-size:15px;font-weight:600;color:#0a2540;">'
            + _t(lang, "ingest.overlap_heading") + "</p>"
            '<p style="margin:0 0 8px;font-size:14px;color:#3d5872;line-height:1.7;">'
            + _t(lang, "ingest.overlap_body") + "</p>"
            '<ul style="margin:0 0 8px;padding-left:20px;">'
            + "".join('<li style="padding:4px 0;font-size:14px;color:#3d5872;">' + x + "</li>" for x in _ov) + "</ul>"
        )
        plain += "\n\n" + _t(lang, "ingest.overlap_text", items="; ".join(_ov))

    html = _email_template(
        heading=heading,
        body_html=body_html,
        cta_url=app_url,
        cta_label=_t(lang, "ingest.cta"),
        footnote=footnote,
        lang=lang,
    )
    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = reply_subject
        msg["From"]    = f"Traveldex <{FROM_EMAIL}>"
        msg["To"]      = to
        msg["Reply-To"] = "Traveldex <add@traveldex.ch>"
        msg.attach(MIMEText(plain, "plain"))
        msg.attach(MIMEText(html, "html"))
        with smtplib.SMTP("localhost") as s:
            s.sendmail(FROM_EMAIL, [to], msg.as_string())
    except Exception as e:
        import logging
        logging.getLogger("traveldex").warning(f"Could not send ingest reply to {to}: {e}")




def _send_bounce(to: str, lang: str, prefix: str, **vars):
    lang = _norm_lang(lang)
    subject = _t(lang, f"{prefix}.subject")
    body_text = _t(lang, f"{prefix}.text", to=to, **vars)
    body_html = (
        "<p style=\"margin:0 0 12px;font-size:15px;color:#3d5872;line-height:1.7;\">"
        + _t(lang, f"{prefix}.body1", to=to, **vars) + "</p>"
        "<p style=\"margin:0;font-size:15px;color:#3d5872;line-height:1.7;\">"
        + _t(lang, f"{prefix}.body2", to=to, **vars) + "</p>"
    )
    html = _email_template(
        heading=_t(lang, f"{prefix}.heading"),
        body_html=body_html,
        cta_url=FRONTEND_URL,
        cta_label=_t(lang, "bounce.cta"),
        footnote=_t(lang, "unregistered.footnote"),
        lang=lang,
    )
    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"]    = f"Traveldex <{FROM_EMAIL}>"
        msg["To"]      = to
        msg.attach(MIMEText(body_text, "plain"))
        msg.attach(MIMEText(html, "html"))
        with smtplib.SMTP("localhost") as s:
            s.sendmail(FROM_EMAIL, [to], msg.as_string())
    except Exception as e:
        import logging; logging.getLogger("traveldex").warning(f"Could not send {prefix} reply: {e}")


def send_unverified_account_reply(to: str, username: str, lang: str = "en"):
    """Reply when the sender IS a registered account that was never confirmed."""
    _send_bounce(to, lang, "unverified", username=username)


def send_pending_source_email_reply(to: str, lang: str = "en"):
    """Reply when this address was added as a source email but never confirmed."""
    _send_bounce(to, lang, "pendingsrc")


def send_unregistered_reply(to: str, lang: str = "en"):
    """Send a branded reply when sender is not a registered user.
    There's no user record yet to read a language from, so this always
    defaults to English unless a caller can supply one."""
    lang = _norm_lang(lang)
    register_url = FRONTEND_URL
    profile_url  = f"{FRONTEND_URL}#profile"
    subject = _t(lang, "unregistered.subject")
    body_text = _t(lang, "unregistered.text", to=to, register_url=register_url, profile_url=profile_url)
    body_html = (
        "<p style=\"margin:0 0 12px;font-size:15px;color:#3d5872;line-height:1.7;\">"
        + _t(lang, "unregistered.body1", to=to)
        + "</p>"
        "<p style=\"margin:0 0 12px;font-size:15px;color:#3d5872;line-height:1.7;\">"
        + _t(lang, "unregistered.body2")
        + "</p>"
        "<ul style=\"margin:0 0 16px;padding-left:20px;font-size:14px;color:#3d5872;line-height:1.8;\">"
        "  <li>" + _t(lang, "unregistered.li_new") + "</li>"
        "  <li>" + _t(lang, "unregistered.li_existing", to=to) + "</li>"
        "</ul>"
    )
    html = _email_template(
        heading=_t(lang, "unregistered.heading"),
        body_html=body_html,
        cta_url=register_url,
        cta_label=_t(lang, "unregistered.cta"),
        footnote=_t(lang, "unregistered.footnote"),
        lang=lang,
    )
    try:
        msg = MIMEMultipart("alternative")
        msg["Subject"] = subject
        msg["From"]    = f"Traveldex <{FROM_EMAIL}>"
        msg["To"]      = to
        msg.attach(MIMEText(body_text, "plain"))
        msg.attach(MIMEText(html, "html"))
        with smtplib.SMTP("localhost") as s:
            s.sendmail(FROM_EMAIL, [to], msg.as_string())
    except Exception as e:
        import logging; logging.getLogger("traveldex").warning(f"Could not send unregistered reply: {e}")


# ── Trip-starting-soon reminder ─────────────────────────────────────────────
import html as _html


def _reminder_when(lang: str, days_until: int, dep_local) -> str:
    if days_until <= 0:
        return _t(lang, "reminder.when_today")
    if days_until == 1:
        return _t(lang, "reminder.when_tomorrow")
    if days_until <= 6:
        return _t(lang, "reminder.when_weekday", weekday=_WEEKDAYS[lang][dep_local.weekday()])
    return _t(lang, "reminder.when_date", date=dep_local.strftime("%d/%m/%Y"))


def _reminder_first_line(lang: str, seg: dict, dep_local, date_only: bool):
    """(icon, plain-text summary) of the first segment, e.g. ('✈', 'Flight · LX392 · ZRH → HRG · 10/10/2026 07:15')."""
    typ = seg.get("type") or "other"
    icon = SEGMENT_ICONS.get(typ, "📌")
    label = _t(lang, f"type.{typ}.label")
    if label == f"type.{typ}.label":          # custom segment type: no translation exists
        label = typ.replace("_", " ").capitalize()
    meta = seg.get("meta") or {}
    ident = meta.get("flight_iata") or seg.get("carrier") or ""
    # taxi/car/hotel places are often full postal addresses: keep the name part
    orig = (seg.get("origin") or "").split(",")[0].strip()
    dest = (seg.get("destination") or "").split(",")[0].strip()
    route = f"{orig} → {dest}" if orig and dest else (orig or dest)
    when = dep_local.strftime("%d/%m/%Y") + ("" if date_only else dep_local.strftime(" %H:%M"))
    return icon, " · ".join(p for p in (label, ident, route, when) if p)


def send_trip_reminder_email(to: str, username: str, trip_id: str, trip_name: str,
                             days_until: int, dep_local, date_only: bool, first_seg: dict,
                             unsub_token: str, lang: str = "en"):
    lang = _norm_lang(lang)
    when = _reminder_when(lang, days_until, dep_local)
    link = f"{FRONTEND_URL}/trip/{trip_id}"
    unsub_url = f"{FRONTEND_URL}/api/auth/trip-reminders/unsubscribe?token={unsub_token}"
    icon, first = _reminder_first_line(lang, first_seg, dep_local, date_only)
    esc = _html.escape

    subject = _t(lang, "reminder.subject", trip=trip_name, when=when)
    text = (f"{_t(lang, 'verify.greeting', username=username)}\n\n"
            f"{_t(lang, 'reminder.text', trip=trip_name, when=when, first=first, link=link, unsub_url=unsub_url)}")
    body = (
        f"<p style=\"margin:0 0 16px;font-size:16px;color:#3d5872;line-height:1.6;\">"
        f"  {_t(lang, 'verify.greeting_html', username=esc(username))}</p>"
        f"<p style=\"margin:0 0 20px;font-size:15px;color:#3d5872;line-height:1.7;\">"
        f"  {_t(lang, 'reminder.body_html', trip=esc(trip_name), when=when)}</p>"
        f"<p style=\"margin:0 0 6px;font-size:11px;letter-spacing:.8px;text-transform:uppercase;color:#5c7891;\">"
        f"  {_t(lang, 'reminder.first_up')}</p>"
        f"<p style=\"margin:0;padding:12px 14px;background:#f3f8fd;border-radius:8px;font-size:14px;color:#0a2540;line-height:1.5;\">"
        f"  {icon} {esc(first)}</p>"
    )
    html = _email_template(
        heading=_t(lang, "reminder.heading"),
        body_html=body,
        cta_url=link,
        cta_label=_t(lang, "reminder.cta"),
        footnote=_t(lang, "reminder.footnote", unsub_url=unsub_url),
        contact_email=NOREPLY_EMAIL,
        lang=lang,
    )
    send_email(to, subject, html, text, from_email=NOREPLY_EMAIL, headers={
        "List-Unsubscribe": f"<{unsub_url}>",
        "List-Unsubscribe-Post": "List-Unsubscribe=One-Click",
    })


def trip_reminder_unsub_page(lang: str, state: str, token: str = "") -> str:
    """Tiny standalone page for the unsubscribe link. state: confirm | done | invalid."""
    lang = _norm_lang(lang)
    esc = _html.escape
    if state == "confirm":
        title = _t(lang, "reminder.unsub_title")
        inner = (f"<p>{_t(lang, 'reminder.unsub_confirm')}</p>"
                 f"<form method=\"post\" action=\"/api/auth/trip-reminders/unsubscribe?token={esc(token)}\">"
                 f"<button type=\"submit\">{_t(lang, 'reminder.unsub_btn')}</button></form>")
    elif state == "done":
        title = _t(lang, "reminder.unsub_done_title")
        inner = f"<p>{_t(lang, 'reminder.unsub_done')}</p><p><a href=\"{FRONTEND_URL}\">{_t(lang, 'reminder.open_app')}</a></p>"
    else:
        title = _t(lang, "reminder.unsub_title")
        inner = f"<p>{_t(lang, 'reminder.unsub_invalid')}</p><p><a href=\"{FRONTEND_URL}\">{_t(lang, 'reminder.open_app')}</a></p>"
    return f"""<!DOCTYPE html>
<html lang="{lang}"><head><meta charset="utf-8"><meta name="viewport" content="width=device-width,initial-scale=1">
<title>{title} · Traveldex</title>
<style>body{{margin:0;padding:48px 16px;background:#e9f4fc;font-family:'DM Sans',Arial,sans-serif;color:#3d5872;text-align:center}}
.card{{max-width:440px;margin:0 auto;background:#fff;border-radius:12px;padding:36px 32px;box-shadow:0 2px 8px rgba(10,37,64,.08)}}
h1{{font-family:Georgia,serif;font-size:22px;color:#0a2540;margin:0 0 16px}}p{{line-height:1.6;margin:0 0 16px}}
button{{background:#0568c4;color:#fff;border:0;border-radius:8px;padding:12px 28px;font-size:15px;font-weight:600;cursor:pointer}}
a{{color:#0568c4}}</style></head>
<body><div class="card"><h1>&#10022; {title}</h1>{inner}</div></body></html>"""


# --- engagement email strings (merged at import) ---
from app.services.engagement_strings import STRINGS as _ENGAGE_STRINGS
for _lg, _d in _ENGAGE_STRINGS.items():
    EMAIL_STRINGS[_lg].update(_d)

import base64
import hashlib
import hmac
import json
import os
import secrets
import time as time_module
from datetime import date, datetime, time, timedelta
from pathlib import Path
from zoneinfo import ZoneInfo

import requests
import streamlit as st
from google.auth.transport.requests import Request
from google.oauth2.credentials import Credentials
from google_auth_oauthlib.flow import Flow, InstalledAppFlow
from googleapiclient.discovery import build
from googleapiclient.errors import HttpError

APP_DIR = Path(__file__).resolve().parent
CLIENT_FILE = APP_DIR / "credentials.json"
TOKEN_FILE = APP_DIR / "token.json"
SCOPES = ["https://www.googleapis.com/auth/calendar.events"]
LOCAL_TZ = ZoneInfo("Asia/Kolkata")
OPENAI_MODEL = "gpt-6-luna"

st.set_page_config(page_title="Smart Calendar AI", page_icon="📅")
st.title("📅 Smart Calendar AI")
st.write("Connect your Google Calendar to create and manage events.")


def get_google_web_config():
    """Return deployment OAuth settings when a [google_oauth] secret exists."""
    try:
        config = dict(st.secrets["google_oauth"])
    except Exception:
        return None
    required = ("client_id", "client_secret", "redirect_uri")
    if not all(config.get(key) for key in required):
        return None
    return config


def make_signed_oauth_state(client_secret):
    payload = f"{int(time_module.time())}:{secrets.token_urlsafe(24)}"
    signature = hmac.new(client_secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
    return base64.urlsafe_b64encode(f"{payload}:{signature}".encode()).decode().rstrip("=")


def is_valid_oauth_state(state, client_secret):
    try:
        padded = state + "=" * (-len(state) % 4)
        decoded = base64.urlsafe_b64decode(padded.encode()).decode()
        payload, signature = decoded.rsplit(":", 1)
        issued_at = int(payload.split(":", 1)[0])
        expected = hmac.new(client_secret.encode(), payload.encode(), hashlib.sha256).hexdigest()
        return hmac.compare_digest(signature, expected) and 0 <= time_module.time() - issued_at <= 600
    except Exception:
        return False


def make_oauth_code_verifier(state, client_secret):
    """Derive a stable PKCE verifier from the signed, random OAuth state."""
    digest = hmac.new(
        client_secret.encode(), f"pkce:{state}".encode(), hashlib.sha256
    ).digest()
    return base64.urlsafe_b64encode(digest).decode().rstrip("=")


def make_google_web_flow(config, state, code_verifier):
    client_config = {
        "web": {
            "client_id": config["client_id"],
            "client_secret": config["client_secret"],
            "auth_uri": "https://accounts.google.com/o/oauth2/auth",
            "token_uri": "https://oauth2.googleapis.com/token",
            "redirect_uris": [config["redirect_uri"]],
        }
    }
    flow = Flow.from_client_config(client_config, scopes=SCOPES, state=state)
    flow.redirect_uri = config["redirect_uri"]
    # The callback runs in a fresh Streamlit request, so restore the same
    # verifier used to create the authorization URL instead of generating a new one.
    flow.code_verifier = code_verifier
    flow.autogenerate_code_verifier = False
    return flow


def handle_google_web_callback(config):
    error = st.query_params.get("error")
    if error:
        st.session_state["oauth_callback_error"] = (
            "Google sign-in was cancelled or denied. "
            f"Google returned: {error}"
        )
        st.query_params.clear()
        return
    code = st.query_params.get("code")
    if not code:
        return
    state = st.query_params.get("state", "")
    if not is_valid_oauth_state(state, config["client_secret"]):
        st.session_state["oauth_callback_error"] = (
            "Google sign-in callback could not be verified. "
            "Check that Streamlit's client_secret matches the currently enabled "
            "secret for this Web OAuth client, then try Connect again."
        )
        st.query_params.clear()
        return
    try:
        code_verifier = make_oauth_code_verifier(state, config["client_secret"])
        flow = make_google_web_flow(config, state, code_verifier)
        flow.fetch_token(code=code)
        TOKEN_FILE.write_text(flow.credentials.to_json(), encoding="utf-8")
        st.query_params.clear()
        st.rerun()
    except Exception as exc:
        st.session_state["oauth_callback_error"] = (
            f"Google sign-in could not finish ({type(exc).__name__}): {exc}"
        )
        st.query_params.clear()


def load_saved_credentials():
    """Load a saved token only if it has the current Calendar permission."""
    st.session_state.pop("saved_token_error", None)
    if not TOKEN_FILE.exists():
        return None
    try:
        token_data = json.loads(TOKEN_FILE.read_text(encoding="utf-8"))
        saved_scopes = set(token_data.get("scopes", []))
        if not set(SCOPES).issubset(saved_scopes):
            st.session_state["saved_token_error"] = (
                "Google login returned, but the saved token is missing Calendar "
                "events permission. Reconnect and allow the Calendar permission."
            )
            return None
        web_config = get_google_web_config()
        if web_config and token_data.get("client_id") != web_config["client_id"]:
            st.session_state["saved_token_error"] = (
                "The saved Google token belongs to a different OAuth client. "
                "Reconnect using the client ID configured in Streamlit Secrets."
            )
            return None
        creds = Credentials.from_authorized_user_file(str(TOKEN_FILE), SCOPES)
        if creds.expired and creds.refresh_token:
            creds.refresh(Request())
            TOKEN_FILE.write_text(creds.to_json(), encoding="utf-8")
        if not creds.valid:
            st.session_state["saved_token_error"] = (
                "The saved Google login is no longer valid. Connect Google Calendar again."
            )
            return None
        return creds
    except Exception as exc:
        # A revoked or unreadable token cannot be reused. Remove it so the
        # owner can complete a clean OAuth consent flow on the next attempt.
        try:
            TOKEN_FILE.unlink(missing_ok=True)
        except OSError:
            pass
        st.session_state["saved_token_error"] = (
            "The saved Google login was invalid and has been cleared "
            f"({type(exc).__name__}). Click Connect Google Calendar and "
            "approve access again."
        )
        return None


def get_openai_api_key():
    try:
        key = st.secrets.get("OPENAI_API_KEY")
    except Exception:
        key = None
    return key or os.getenv("OPENAI_API_KEY")


def format_event_start(event):
    start = event.get("start", {})
    if start.get("dateTime"):
        event_start = datetime.fromisoformat(start["dateTime"]).astimezone(LOCAL_TZ)
        return event_start.strftime("%d %b %Y, %I:%M %p")
    if start.get("date"):
        event_date = date.fromisoformat(start["date"])
        return f"{event_date.strftime('%d %b %Y')} (all day)"
    return "Time not listed"


REMINDER_CHOICES = [
    "10 minutes before",
    "30 minutes before",
    "60 minutes before",
    "No reminder",
    "Google Calendar default",
]


def timed_event_body(title, event_date, start_time, duration, reminder_choice="Google Calendar default"):
    start = datetime.combine(event_date, start_time, tzinfo=LOCAL_TZ)
    end = start + timedelta(minutes=int(duration))
    body = {
        "summary": title.strip(),
        "start": {"dateTime": start.isoformat(), "timeZone": "Asia/Kolkata"},
        "end": {"dateTime": end.isoformat(), "timeZone": "Asia/Kolkata"},
    }
    if reminder_choice == "Google Calendar default":
        body["reminders"] = {"useDefault": True}
    elif reminder_choice == "No reminder":
        body["reminders"] = {"useDefault": False, "overrides": []}
    else:
        reminder_minutes = int(reminder_choice.split()[0])
        body["reminders"] = {
            "useDefault": False,
            "overrides": [{"method": "popup", "minutes": reminder_minutes}],
        }
    return body


def insert_timed_event(service, title, event_date, start_time, duration):
    body = timed_event_body(title, event_date, start_time, duration)
    return service.events().insert(calendarId="primary", body=body).execute()


def find_overlapping_events(service, start, end):
    """Return existing primary-calendar events that overlap this time range."""
    result = service.events().list(
        calendarId="primary",
        timeMin=start.isoformat(),
        timeMax=end.isoformat(),
        maxResults=50,
        singleEvents=True,
        orderBy="startTime",
    ).execute()
    conflicts = []
    for event in result.get("items", []):
        event_start_data = event.get("start", {})
        event_end_data = event.get("end", {})
        if event_start_data.get("dateTime"):
            event_start = datetime.fromisoformat(event_start_data["dateTime"]).astimezone(LOCAL_TZ)
            event_end = datetime.fromisoformat(event_end_data["dateTime"]).astimezone(LOCAL_TZ)
        elif event_start_data.get("date") and event_end_data.get("date"):
            event_start = datetime.combine(date.fromisoformat(event_start_data["date"]), time.min, tzinfo=LOCAL_TZ)
            event_end = datetime.combine(date.fromisoformat(event_end_data["date"]), time.min, tzinfo=LOCAL_TZ)
        else:
            continue
        if event_start < end and event_end > start:
            conflicts.append(event)
    return conflicts


def create_or_queue_event(service, title, event_date, start_time, duration, reminder_choice, source):
    start = datetime.combine(event_date, start_time, tzinfo=LOCAL_TZ)
    end = start + timedelta(minutes=int(duration))
    conflicts = find_overlapping_events(service, start, end)
    if conflicts:
        st.session_state["pending_event_confirmation"] = {
            "body": timed_event_body(title, event_date, start_time, duration, reminder_choice),
            "conflicts": [
                {"title": item.get("summary", "(No title)"), "when": format_event_start(item)}
                for item in conflicts
            ],
            "source": source,
        }
        st.rerun()
    service.events().insert(
        calendarId="primary",
        body=timed_event_body(title, event_date, start_time, duration, reminder_choice),
    ).execute()
    if source == "ai":
        st.session_state.pop("ai_event_draft", None)
    st.success("Event created in your primary Google Calendar.")


def show_conflict_confirmation(service):
    pending = st.session_state.get("pending_event_confirmation")
    if not pending:
        return
    st.warning("This time overlaps with an existing calendar event:")
    for conflict in pending["conflicts"]:
        st.write(f"• **{conflict['title']}** — {conflict['when']}")
    with st.form("confirm_overlapping_event"):
        confirmed = st.checkbox("I still want to create this event despite the conflict.")
        create_anyway = st.form_submit_button("Create anyway")
        cancel = st.form_submit_button("Cancel and choose another time")
    if cancel:
        st.session_state.pop("pending_event_confirmation", None)
        st.rerun()
    elif create_anyway:
        if not confirmed:
            st.error("Tick the confirmation box before creating an overlapping event.")
        else:
            try:
                service.events().insert(calendarId="primary", body=pending["body"]).execute()
                st.session_state.pop("pending_event_confirmation", None)
                if pending.get("source") == "ai":
                    st.session_state.pop("ai_event_draft", None)
                st.success("Event created in your primary Google Calendar.")
            except HttpError as exc:
                st.error(f"Google Calendar could not create the event: {exc}")


def parse_natural_language_request(text, api_key):
    now = datetime.now(LOCAL_TZ)
    schema = {
        "type": "object",
        "properties": {
            "title": {"type": "string"},
            "start_datetime": {"type": "string"},
            "duration_minutes": {"type": "integer"},
            "needs_clarification": {"type": "boolean"},
            "clarification": {"type": "string"},
        },
        "required": ["title", "start_datetime", "duration_minutes", "needs_clarification", "clarification"],
        "additionalProperties": False,
    }
    instructions = (
        "Extract exactly one timed calendar event from the user's request. "
        "Understand Marathi and English. The current local date and time is "
        f"{now.strftime('%Y-%m-%d %H:%M')} in Asia/Kolkata. Resolve relative dates from this value. "
        "Return start_datetime as an ISO 8601 datetime with the +05:30 offset. "
        "If the date or start time is missing or ambiguous, set needs_clarification=true, "
        "leave start_datetime empty, and ask one short question in the user's language. "
        "If duration is omitted, use 60 minutes. If the request is for an all-day event, "
        "ask for a start time because this app currently creates timed events. "
        "Do not claim that an event was created."
    )
    response = requests.post(
        "https://api.openai.com/v1/responses",
        headers={"Authorization": f"Bearer {api_key}", "Content-Type": "application/json"},
        json={
            "model": OPENAI_MODEL,
            "instructions": instructions,
            "input": text,
            "store": False,
            "text": {
                "format": {
                    "type": "json_schema",
                    "name": "calendar_event_request",
                    "strict": True,
                    "schema": schema,
                }
            },
        },
        timeout=45,
    )
    if not response.ok:
        try:
            detail = response.json().get("error", {}).get("message", "OpenAI API request failed.")
        except Exception:
            detail = "OpenAI API request failed."
        raise RuntimeError(detail)

    payload = response.json()
    for item in payload.get("output", []):
        if item.get("type") == "message":
            for content in item.get("content", []):
                if content.get("type") == "output_text":
                    return json.loads(content["text"])
    raise RuntimeError("OpenAI returned no event details. Try describing the event more clearly.")


def natural_language_event_form(service):
    st.subheader("Create with AI")
    st.caption("Describe the event in Marathi or English. AI will prepare a draft; review it before saving.")
    api_key = get_openai_api_key()
    if not api_key:
        st.info("Add your OpenAI API key in .streamlit/secrets.toml to enable this feature.")
        return

    request_text = st.text_input(
        "Describe your event",
        placeholder="उद्या सकाळी 10 वाजता dentist appointment",
        key="natural_event_request",
    )
    if st.button("Understand with AI", key="understand_event"):
        if not request_text.strip():
            st.warning("Describe the event first.")
        else:
            try:
                st.session_state["ai_event_draft"] = parse_natural_language_request(request_text.strip(), api_key)
            except requests.RequestException:
                st.error("Could not reach OpenAI. Check your internet connection and try again.")
            except Exception as exc:
                st.error(f"Could not understand the event: {exc}")

    draft = st.session_state.get("ai_event_draft")
    if not draft:
        return
    if draft.get("needs_clarification") or not draft.get("start_datetime"):
        st.warning(draft.get("clarification") or "Please add a clear date and start time to your request.")
        return

    try:
        start_dt = datetime.fromisoformat(draft["start_datetime"]).astimezone(LOCAL_TZ)
    except (TypeError, ValueError):
        st.error("AI returned an invalid date/time. Try a clearer request.")
        return
    if start_dt <= datetime.now(LOCAL_TZ):
        st.warning("That time has already passed. Update the date/time below before creating the event.")

    st.markdown("**Review the event before saving**")
    with st.form("review_ai_event"):
        title = st.text_input("Event name", value=draft.get("title", ""), key="ai_review_title")
        event_date = st.date_input("Date", value=start_dt.date(), key="ai_review_date")
        start_time = st.time_input("Start time", value=start_dt.time().replace(tzinfo=None, second=0, microsecond=0), key="ai_review_time")
        duration = st.number_input(
            "Duration (minutes)", min_value=1, max_value=1440,
            value=max(1, min(1440, int(draft.get("duration_minutes", 60)))),
            step=5, key="ai_review_duration",
        )
        reminder_choice = st.selectbox("Reminder", REMINDER_CHOICES, index=0, key="ai_review_reminder")
        confirmed = st.form_submit_button("Create this event")

    if confirmed:
        if not title.strip():
            st.error("Enter an event name first.")
            return
        start = datetime.combine(event_date, start_time, tzinfo=LOCAL_TZ)
        if start <= datetime.now(LOCAL_TZ):
            st.error("Choose a future date and time before creating the event.")
            return
        try:
            create_or_queue_event(service, title, event_date, start_time, duration, reminder_choice, "ai")
        except HttpError as exc:
            st.error(f"Google Calendar could not create the event: {exc}")


def create_event_form(service):
    with st.expander("Create manually", expanded=False):
        with st.form("create_calendar_event", clear_on_submit=True):
            title = st.text_input("Event name")
            event_date = st.date_input("Date", value=date.today() + timedelta(days=1))
            start_time = st.time_input("Start time", value=time(9, 0))
            duration = st.selectbox("Duration", [30, 60, 90, 120], index=1, format_func=lambda minutes: f"{minutes} minutes")
            reminder_choice = st.selectbox("Reminder", REMINDER_CHOICES, index=0, key="manual_reminder")
            submitted = st.form_submit_button("Create event")

        if submitted:
            if not title.strip():
                st.error("Enter an event name first.")
                return
            if datetime.combine(event_date, start_time, tzinfo=LOCAL_TZ) <= datetime.now(LOCAL_TZ):
                st.error("Choose a future date and time.")
                return
            try:
                create_or_queue_event(service, title, event_date, start_time, duration, reminder_choice, "manual")
            except HttpError as exc:
                st.error(f"Google Calendar could not create the event: {exc}")


def manage_event(service, event):
    event_id = event.get("id")
    title = event.get("summary", "(No title)")
    with st.expander(f"{title} — {format_event_start(event)}"):
        start_data = event.get("start", {})
        end_data = event.get("end", {})
        if start_data.get("dateTime") and end_data.get("dateTime"):
            start_dt = datetime.fromisoformat(start_data["dateTime"]).astimezone(LOCAL_TZ)
            end_dt = datetime.fromisoformat(end_data["dateTime"]).astimezone(LOCAL_TZ)
            minutes = max(1, min(1440, round((end_dt - start_dt).total_seconds() / 60)))
            with st.form(f"edit_event_{event_id}"):
                new_title = st.text_input("Event name", value=title)
                new_date = st.date_input("Date", value=start_dt.date(), key=f"edit_date_{event_id}")
                new_time = st.time_input("Start time", value=start_dt.time().replace(tzinfo=None, second=0, microsecond=0), key=f"edit_time_{event_id}")
                new_duration = st.number_input("Duration (minutes)", min_value=1, max_value=1440, value=minutes, step=5, key=f"edit_duration_{event_id}")
                save_changes = st.form_submit_button("Save changes")
            if save_changes:
                if not new_title.strip():
                    st.error("Event name cannot be empty.")
                else:
                    new_start = datetime.combine(new_date, new_time, tzinfo=LOCAL_TZ)
                    new_end = new_start + timedelta(minutes=int(new_duration))
                    body = {
                        "summary": new_title.strip(),
                        "start": {"dateTime": new_start.isoformat(), "timeZone": "Asia/Kolkata"},
                        "end": {"dateTime": new_end.isoformat(), "timeZone": "Asia/Kolkata"},
                    }
                    try:
                        service.events().patch(calendarId="primary", eventId=event_id, body=body).execute()
                        st.success("Event updated.")
                        st.rerun()
                    except HttpError as exc:
                        st.error(f"Google Calendar could not update the event: {exc}")
        else:
            st.info("All-day events can be deleted here. Timed-event editing is available for timed events.")

        with st.form(f"delete_event_{event_id}"):
            confirmed = st.checkbox(f"I confirm I want to delete {title}", key=f"confirm_delete_{event_id}")
            delete_event = st.form_submit_button("Delete event")
        if delete_event:
            if not confirmed:
                st.warning("Tick the confirmation box before deleting.")
            else:
                try:
                    service.events().delete(calendarId="primary", eventId=event_id).execute()
                    st.success("Event deleted.")
                    st.rerun()
                except HttpError as exc:
                    st.error(f"Google Calendar could not delete the event: {exc}")


def show_events(service):
    try:
        now = datetime.now(LOCAL_TZ).isoformat()
        result = service.events().list(
            calendarId="primary",
            timeMin=now,
            maxResults=10,
            singleEvents=True,
            orderBy="startTime",
        ).execute()
        events = result.get("items", [])
        st.subheader("Your next events")
        if not events:
            st.info("No upcoming events found.")
            return
        for event in events:
            manage_event(service, event)
    except HttpError as exc:
        st.error(f"Google Calendar returned an error: {exc}")


web_oauth_config = get_google_web_config()
if web_oauth_config:
    handle_google_web_callback(web_oauth_config)

oauth_callback_error = st.session_state.pop("oauth_callback_error", None)
if oauth_callback_error:
    st.error(oauth_callback_error)

creds = load_saved_credentials()
saved_token_error = st.session_state.pop("saved_token_error", None)
if saved_token_error:
    st.error(saved_token_error)
if creds:
    st.success("Google Calendar connected.")
    calendar_service = build("calendar", "v3", credentials=creds)
    show_conflict_confirmation(calendar_service)
    natural_language_event_form(calendar_service)
    create_event_form(calendar_service)
    show_events(calendar_service)
    if st.button("Disconnect Google Calendar"):
        TOKEN_FILE.unlink(missing_ok=True)
        st.rerun()
else:
    if web_oauth_config:
        web_state = make_signed_oauth_state(web_oauth_config["client_secret"])
        web_code_verifier = make_oauth_code_verifier(
            web_state, web_oauth_config["client_secret"]
        )
        web_flow = make_google_web_flow(
            web_oauth_config, web_state, web_code_verifier
        )
        auth_url, _ = web_flow.authorization_url(
            access_type="offline",
            prompt="consent select_account",
        )
        st.link_button("Connect Google Calendar", auth_url)
        st.caption("Deployment OAuth is set up for one private app owner. Keep this Streamlit app private.")
    elif not CLIENT_FILE.exists():
        st.error("credentials.json was not found next to app.py. Put your downloaded Desktop OAuth JSON file in this project folder.")
    elif st.button("Connect Google Calendar"):
        try:
            flow = InstalledAppFlow.from_client_secrets_file(str(CLIENT_FILE), SCOPES)
            creds = flow.run_local_server(port=0, open_browser=True, prompt="select_account")
            TOKEN_FILE.write_text(creds.to_json(), encoding="utf-8")
            st.rerun()
        except Exception as exc:
            st.error(f"Sign-in could not finish: {exc}")
            st.caption("Google will ask for permission to read, create, update and delete calendar events. Check that your Google account is allowed as a test user.")


from datetime import datetime, time
from zoneinfo import ZoneInfo

import streamlit as st

TZ = ZoneInfo("Asia/Kolkata")
LABELS = {"pending": "Pending", "in_progress": "In progress", "completed": "Completed", "cancelled": "Dismissed"}


def render(api):
    st.header("Reminders")
    try:
        data = api("GET", "/reminders")
        calendar = api("GET", "/calendar")
        tasks = data["tasks"]
        done = sum(t["status"] == "completed" for t in tasks)
        total = sum(t["status"] != "cancelled" for t in tasks)
        if total:
            st.progress(done / total, text=f"{done} of {total} tasks completed · {done/total:.0%}")
        left, right = st.columns([3, 1])
        with right:
            if st.button("Refresh reminders"):
                st.rerun()
        with left:
            if calendar["connected"]:
                st.session_state.pop("calendar_url", None)
                st.caption("Google Calendar connected · Primary calendar · India time")
                if st.button("Disconnect Calendar", help="Forgets access here. Existing events remain on Google."):
                    api("DELETE", "/calendar")
                    st.rerun()
            elif calendar["configured"]:
                if st.button("Connect Google Calendar"):
                    st.session_state.calendar_url = api("POST", "/calendar/connect")["url"]
                if st.session_state.get("calendar_url"):
                    st.link_button("Continue to Google", st.session_state.calendar_url)
                    st.caption("After approval, return here and refresh reminders.")
            else:
                st.caption("Calendar setup is incomplete. You can still track tasks here.")
        for scan in data["scans"]:
            failed = scan["reminder_scan"] == "failed"
            st.text(("Scan failed · " if failed else "Scanning · ") + scan["title"])
            if st.button("Retry" if failed else "Resume if interrupted", key=str(scan["id"])):
                api("POST", "/reminders/scan/" + scan["id"])
                st.rerun()
        if not tasks:
            st.info("Save a typed, uploaded or voice note in Documents. Future tasks will appear here for review.")
        else:
            view = st.radio("Show", ["Overview", "Open", "Completed", "Dismissed"], horizontal=True)
            for task in tasks:
                group = LABELS[task["status"]] if task["status"] in ("completed", "cancelled") else "Open"
                if view == group or (view == "Overview" and group != "Dismissed"):
                    card(api, task, calendar["connected"])
    except RuntimeError as exc:
        st.error(str(exc))


def card(api, task, linked):
    path = "/reminders/" + task["id"]
    key = task["id"] + str(len(task["history"]))
    status = task["status"]
    due = task["due"]
    scheduled = task["scheduled"]
    now = datetime.now(TZ)
    with st.container(border=True):
        left, right = st.columns([4, 1])
        checked = left.checkbox(task["title"], value=status == "completed", key="check"+key)
        if checked != (status == "completed"):
            api("PATCH", path, json={"status": "completed" if checked else "pending"})
            st.rerun()
        new = right.selectbox("Status", list(LABELS), index=list(LABELS).index(status),
                              format_func=LABELS.get, key="status"+key, label_visibility="collapsed")
        if new != status:
            api("PATCH", path, json={"status": new})
            st.rerun()
        active = status in ("pending", "in_progress")
        when = "No deadline"
        if due:
            when = "Due " + due.replace("T", " ")
            delta = (datetime.fromisoformat(due).date() - now.date()).days
            if active:
                when += " · " + ("Overdue" if delta < 0 else "Today" if delta == 0 else f"in {delta} days")
        st.caption(when)
        if scheduled:
            st.info("Calendar · " + datetime.fromisoformat(scheduled).strftime("%d %b %Y, %H:%M IST"))
            if not active:
                st.warning("This event is still on Google Calendar. Remove it to stop its alert.")
            if linked and st.button("Remove Calendar event", key="remove"+key):
                api("POST", path+"/calendar")
                st.rerun()
        if active and linked:
            with st.expander("Reschedule event" if scheduled else "Add to Google Calendar"):
                st.caption("One private 15-minute event with a popup 10 minutes before. Confirm the date and time in IST.")
                default = datetime.fromisoformat(due or scheduled) if due or scheduled else None
                with st.form("schedule"+key):
                    day = st.date_input("Date", value=default.date() if default else None)
                    clock = st.time_input("Time", value=default.time() if default and (not due or "T" in due)
                                          else time(9), step=60)
                    if st.form_submit_button("Confirm and update" if scheduled else "Confirm and create"):
                        if not day:
                            st.warning("Select a date first.")
                        else:
                            api("POST", path+"/calendar", json={"start": datetime.combine(day, clock, TZ).isoformat()})
                            st.rerun()
        with st.expander("Activity and source notes"):
            for item in reversed(task["history"]):
                st.caption(item["at"][:16].replace("T", " ") + " · " + LABELS[item["status"]])
                if "evidence" in item:
                    st.text(item["note"] + " · " + item["reference"][:10])
                    st.text(item["evidence"])
                elif "calendar" in item:
                    st.text("Calendar · " + item["calendar"])
                else:
                    st.text("Updated manually")

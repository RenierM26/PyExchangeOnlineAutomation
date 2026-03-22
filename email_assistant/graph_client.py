"""Thin Microsoft Graph mail client used by the email assistant CLI."""

from __future__ import annotations

from datetime import datetime, timedelta, timezone
from html import escape
from typing import Any, Dict, List

import requests

GRAPH_BASE = "https://graph.microsoft.com/v1.0"


class GraphClient:
    """Wrap common mailbox read, move, draft, and send operations."""
    def __init__(self, access_token: str, mailbox_user_id: str = "me"):
        self.mailbox_user_id = mailbox_user_id
        self.session = requests.Session()
        self.session.headers.update(
            {
                "Authorization": f"Bearer {access_token}",
                "Accept": "application/json",
                "Content-Type": "application/json",
            }
        )

    def _mailbox_prefix(self) -> str:
        return "/me" if self.mailbox_user_id == "me" else f"/users/{self.mailbox_user_id}"

    def _list_folder_messages(self, folder_id: str, top_n: int = 50) -> List[Dict[str, Any]]:
        url = f"{GRAPH_BASE}{self._mailbox_prefix()}/mailFolders/{folder_id}/messages"
        params = {
            "$select": "id,subject,from,receivedDateTime,bodyPreview,isRead,conversationId,internetMessageId",
            "$orderby": "receivedDateTime desc",
            "$top": str(top_n),
        }
        r = self.session.get(url, params=params, timeout=30)
        r.raise_for_status()
        return r.json().get("value", [])

    def list_recent_inbox(self, lookback_minutes: int = 60, top_n: int = 15) -> List[Dict[str, Any]]:
        since = (datetime.now(timezone.utc) - timedelta(minutes=lookback_minutes)).isoformat()
        url = f"{GRAPH_BASE}{self._mailbox_prefix()}/mailFolders/inbox/messages"
        params = {
            "$select": "id,subject,from,receivedDateTime,bodyPreview,isRead,conversationId,internetMessageId",
            "$orderby": "receivedDateTime desc",
            "$top": str(top_n),
            "$filter": f"receivedDateTime ge {since}",
        }
        r = self.session.get(url, params=params, timeout=30)
        r.raise_for_status()
        data = r.json()
        return data.get("value", [])

    def _list_folders(self, url: str) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        next_url: str | None = url
        params: Dict[str, str] | None = {"$top": "200"}

        while next_url:
            r = self.session.get(next_url, params=params, timeout=30)
            r.raise_for_status()
            data = r.json()
            out.extend(data.get("value", []))
            next_url = data.get("@odata.nextLink")
            params = None

        return out

    def find_folder_id(self, display_name: str, parent_id: str | None = None) -> str | None:
        target = display_name.strip().lower()

        if parent_id:
            base = f"{GRAPH_BASE}{self._mailbox_prefix()}/mailFolders/{parent_id}/childFolders"
            for f in self._list_folders(base):
                if (f.get("displayName") or "").strip().lower() == target:
                    return f.get("id")
            return None

        # Search all top-level folders with pagination.
        base = f"{GRAPH_BASE}{self._mailbox_prefix()}/mailFolders"
        for f in self._list_folders(base):
            if (f.get("displayName") or "").strip().lower() == target:
                return f.get("id")

        return None

    def resolve_folder_path_id(self, folder_path: str) -> str | None:
        parts = [p.strip() for p in folder_path.split("/") if p.strip()]
        if not parts:
            return None

        current_id: str | None
        first = parts[0].lower()
        if first == "inbox":
            current_id = "inbox"
            parts = parts[1:]
        else:
            current_id = self.find_folder_id(parts[0])
            parts = parts[1:]

        if not current_id:
            return None

        for segment in parts:
            next_id = self.find_folder_id(segment, parent_id=current_id)
            if not next_id:
                return None
            current_id = next_id

        return current_id

    def list_messages_in_folder(self, folder_name: str, top_n: int = 100) -> List[Dict[str, Any]]:
        folder_id = self.resolve_folder_path_id(folder_name)
        if not folder_id:
            raise RuntimeError(f"Folder not found: {folder_name}")
        return self._list_folder_messages(folder_id, top_n=top_n)

    def list_messages_in_child_folder(
        self,
        parent_name: str,
        child_name: str,
        top_n: int = 100,
    ) -> List[Dict[str, Any]]:
        parent_id = self.find_folder_id(parent_name)
        if not parent_id:
            raise RuntimeError(f"Parent folder not found: {parent_name}")
        child_id = self.find_folder_id(child_name, parent_id=parent_id)
        if not child_id:
            raise RuntimeError(f"Child folder not found: {parent_name}/{child_name}")
        return self._list_folder_messages(child_id, top_n=top_n)

    def move_message_to_child_folder(self, message_id: str, parent_name: str, child_name: str) -> Dict[str, Any]:
        parent_id = self.resolve_folder_path_id(parent_name)
        if not parent_id:
            raise RuntimeError(f"Parent folder not found: {parent_name}")
        child_id = self.find_folder_id(child_name, parent_id=parent_id)
        if not child_id:
            raise RuntimeError(f"Child folder not found: {parent_name}/{child_name}")

        url = f"{GRAPH_BASE}{self._mailbox_prefix()}/messages/{message_id}/move"
        r = self.session.post(url, json={"destinationId": child_id}, timeout=30)
        r.raise_for_status()
        return r.json()

    def search_messages(
        self,
        query: str,
        top_n: int = 20,
        folder_name: str | None = None,
        from_address: str | None = None,
        days: int | None = None,
    ) -> List[Dict[str, Any]]:
        """Search mailbox messages using Graph $search with optional client-side filters."""
        if folder_name:
            messages = self.list_messages_in_folder(folder_name, top_n=max(top_n * 5, 100))
        else:
            url = f"{GRAPH_BASE}{self._mailbox_prefix()}/messages"
            params = {
                "$search": f'"{query}"',
                "$select": (
                    "id,subject,from,toRecipients,receivedDateTime,bodyPreview,"
                    "isRead,conversationId,internetMessageId"
                ),
                "$top": str(max(top_n * 5, 100)),
            }
            headers = {"ConsistencyLevel": "eventual"}
            r = self.session.get(url, params=params, headers=headers, timeout=30)
            r.raise_for_status()
            messages = r.json().get("value", [])

        query_lower = query.strip().lower()
        filtered = [
            item
            for item in messages
            if not query_lower
            or query_lower in (item.get("subject") or "").lower()
            or query_lower in (item.get("bodyPreview") or "").lower()
            or query_lower
            in ((((item.get("from") or {}).get("emailAddress") or {}).get("address")) or "").lower()
        ]

        if from_address:
            sender_lower = from_address.strip().lower()
            filtered = [
                item
                for item in filtered
                if ((((item.get("from") or {}).get("emailAddress") or {}).get("address")) or "").strip().lower()
                == sender_lower
            ]

        if days is not None:
            cutoff = datetime.now(timezone.utc) - timedelta(days=days)
            kept: List[Dict[str, Any]] = []
            for item in filtered:
                raw = item.get("receivedDateTime") or ""
                try:
                    received = datetime.fromisoformat(raw.replace("Z", "+00:00"))
                except ValueError:
                    continue
                if received >= cutoff:
                    kept.append(item)
            filtered = kept

        filtered.sort(key=lambda item: item.get("receivedDateTime") or "", reverse=True)
        return filtered[:top_n]

    def get_message(self, message_id: str) -> Dict[str, Any]:
        """Fetch a single message by exact Graph message id."""
        url = self._message_url(message_id)
        params = {
            "$select": (
                "id,subject,from,toRecipients,ccRecipients,bccRecipients,"
                "receivedDateTime,sentDateTime,body,bodyPreview,isRead,"
                "conversationId,internetMessageId,replyTo,flag,importance,categories"
            ),
        }
        r = self.session.get(url, params=params, timeout=30)
        r.raise_for_status()
        return r.json()

    def update_message_flag(self, message_id: str, flag_status: str) -> Dict[str, Any]:
        """Update a message flag state using Graph."""
        if flag_status not in {"flagged", "notFlagged", "complete"}:
            raise ValueError(f"Unsupported flag status: {flag_status}")
        url = self._message_url(message_id)
        payload = {"flag": {"flagStatus": flag_status}}
        r = self.session.patch(url, json=payload, timeout=30)
        r.raise_for_status()
        return self.get_message(message_id)

    def list_conversation_messages(self, conversation_id: str, top_n: int = 50) -> List[Dict[str, Any]]:
        """List messages in a conversation/thread by conversation id.

        Graph filtering on conversationId has been unreliable here, so this uses
        a bounded recent-message scan and filters client-side.
        """
        url = f"{GRAPH_BASE}{self._mailbox_prefix()}/messages"
        params = {
            "$select": (
                "id,subject,from,toRecipients,receivedDateTime,sentDateTime,"
                "bodyPreview,isRead,conversationId,internetMessageId"
            ),
            "$orderby": "receivedDateTime desc",
            "$top": str(max(top_n * 5, 100)),
        }
        r = self.session.get(url, params=params, timeout=30)
        r.raise_for_status()
        items = r.json().get("value", [])
        matches = [item for item in items if item.get("conversationId") == conversation_id]
        matches.sort(key=lambda item: item.get("receivedDateTime") or "")
        return matches[:top_n]

    def _message_url(self, message_id: str) -> str:
        return f"{GRAPH_BASE}{self._mailbox_prefix()}/messages/{message_id}"

    def _to_simple_html(self, text: str) -> str:
        lines = [escape(line.strip()) for line in (text or "").splitlines()]
        blocks = [f"<p>{line}</p>" for line in lines if line]
        return "\n".join(blocks) if blocks else "<p></p>"

    def create_draft_reply(self, original_message_id: str, comment_text: str) -> Dict[str, Any]:
        # 1) Create reply draft without injecting inline comment.
        create_url = f"{GRAPH_BASE}{self._mailbox_prefix()}/messages/{original_message_id}/createReply"
        r = self.session.post(create_url, json={}, timeout=30)
        r.raise_for_status()
        draft = r.json()
        draft_id = draft.get("id")
        if not draft_id:
            return draft

        # 2) Fetch generated reply body (contains quoted original thread in HTML).
        get_url = self._message_url(draft_id)
        rg = self.session.get(get_url, params={"$select": "body"}, timeout=30)
        rg.raise_for_status()
        body = (rg.json().get("body") or {}).get("content", "")

        # 3) Prepend nicely formatted assistant text to existing quoted body.
        intro_html = self._to_simple_html(comment_text)
        merged_html = f"{intro_html}\n\n{body}"

        patch_payload = {"body": {"contentType": "HTML", "content": merged_html}}
        rp = self.session.patch(get_url, json=patch_payload, timeout=30)
        rp.raise_for_status()

        return draft

    def send_mail(
        self,
        to_addresses: List[str],
        subject: str,
        body_text: str,
        save_to_sent_items: bool = True,
        from_address: str | None = None,
    ) -> None:
        if not to_addresses:
            raise ValueError("At least one recipient is required")

        recipients = [{"emailAddress": {"address": addr}} for addr in to_addresses]
        message = {
            "subject": subject,
            "body": {
                "contentType": "Text",
                "content": body_text,
            },
            "toRecipients": recipients,
        }
        if from_address:
            message["from"] = {"emailAddress": {"address": from_address}}

        payload = {
            "message": message,
            "saveToSentItems": save_to_sent_items,
        }

        url = f"{GRAPH_BASE}{self._mailbox_prefix()}/sendMail"
        r = self.session.post(url, json=payload, timeout=30)
        r.raise_for_status()

    def list_calendar_view(
        self,
        start_dt: datetime,
        end_dt: datetime,
        top_n: int = 20,
    ) -> List[Dict[str, Any]]:
        """Return events in the mailbox calendar for a time window."""
        if start_dt.tzinfo is None or end_dt.tzinfo is None:
            raise ValueError("start_dt and end_dt must be timezone-aware datetimes")

        url = f"{GRAPH_BASE}{self._mailbox_prefix()}/calendarView"
        params = {
            "startDateTime": start_dt.isoformat(),
            "endDateTime": end_dt.isoformat(),
            "$top": str(top_n),
            "$orderby": "start/dateTime",
            "$select": "id,subject,start,end,location,isAllDay,organizer,showAs",
        }
        r = self.session.get(url, params=params, timeout=30)
        r.raise_for_status()
        return r.json().get("value", [])

    def create_calendar_event(
        self,
        subject: str,
        start_dt: datetime,
        end_dt: datetime,
        body_text: str = "",
        location: str | None = None,
        is_all_day: bool = False,
    ) -> Dict[str, Any]:
        """Create a calendar event in the mailbox's default calendar."""
        if start_dt.tzinfo is None or end_dt.tzinfo is None:
            raise ValueError("start_dt and end_dt must be timezone-aware datetimes")
        if end_dt <= start_dt:
            raise ValueError("end_dt must be after start_dt")

        payload: Dict[str, Any] = {
            "subject": subject,
            "start": {"dateTime": start_dt.isoformat(), "timeZone": "UTC"},
            "end": {"dateTime": end_dt.isoformat(), "timeZone": "UTC"},
            "isAllDay": is_all_day,
        }
        if body_text:
            payload["body"] = {"contentType": "Text", "content": body_text}
        if location:
            payload["location"] = {"displayName": location}

        url = f"{GRAPH_BASE}{self._mailbox_prefix()}/events"
        r = self.session.post(url, json=payload, timeout=30)
        r.raise_for_status()
        return r.json()

    def update_calendar_event(
        self,
        event_id: str,
        subject: str | None = None,
        start_dt: datetime | None = None,
        end_dt: datetime | None = None,
        body_text: str | None = None,
        location: str | None = None,
        is_all_day: bool | None = None,
    ) -> Dict[str, Any]:
        """Update selected fields on an existing calendar event."""
        payload: Dict[str, Any] = {}
        if subject is not None:
            payload["subject"] = subject
        if start_dt is not None:
            if start_dt.tzinfo is None:
                raise ValueError("start_dt must be timezone-aware")
            payload["start"] = {"dateTime": start_dt.isoformat(), "timeZone": "UTC"}
        if end_dt is not None:
            if end_dt.tzinfo is None:
                raise ValueError("end_dt must be timezone-aware")
            payload["end"] = {"dateTime": end_dt.isoformat(), "timeZone": "UTC"}
        if body_text is not None:
            payload["body"] = {"contentType": "Text", "content": body_text}
        if location is not None:
            payload["location"] = {"displayName": location}
        if is_all_day is not None:
            payload["isAllDay"] = is_all_day
        if not payload:
            raise ValueError("At least one field must be provided for update")

        url = f"{GRAPH_BASE}{self._mailbox_prefix()}/events/{event_id}"
        r = self.session.patch(url, json=payload, timeout=30)
        r.raise_for_status()
        if r.content:
            return r.json()
        rg = self.session.get(url, timeout=30)
        rg.raise_for_status()
        return rg.json()

    def delete_calendar_event(self, event_id: str) -> None:
        """Delete an existing calendar event from the mailbox."""
        url = f"{GRAPH_BASE}{self._mailbox_prefix()}/events/{event_id}"
        r = self.session.delete(url, timeout=30)
        r.raise_for_status()

    def list_contacts(self, top_n: int = 50, filter_expr: str | None = None) -> List[Dict[str, Any]]:
        """Return contacts from the mailbox default contacts store."""
        url = f"{GRAPH_BASE}{self._mailbox_prefix()}/contacts"
        first_params: Dict[str, str] = {
            "$top": str(min(top_n, 100)),
            "$orderby": "displayName",
            "$select": (
                "id,displayName,givenName,surname,emailAddresses,"
                "businessPhones,mobilePhone,companyName"
            ),
        }
        if filter_expr:
            first_params["$filter"] = filter_expr
        params: Dict[str, str] | None = first_params
        out: List[Dict[str, Any]] = []
        next_url: str | None = url
        while next_url and len(out) < top_n:
            r = self.session.get(next_url, params=params, timeout=30)
            r.raise_for_status()
            data = r.json()
            out.extend(data.get("value", []))
            next_url = data.get("@odata.nextLink")
            params = None
        return out[:top_n]

    def get_contact(self, contact_id: str) -> Dict[str, Any]:
        """Fetch a single contact by Graph contact id."""
        url = f"{GRAPH_BASE}{self._mailbox_prefix()}/contacts/{contact_id}"
        params = {
            "$select": (
                "id,displayName,givenName,surname,emailAddresses,"
                "businessPhones,mobilePhone,companyName"
            )
        }
        r = self.session.get(url, params=params, timeout=30)
        r.raise_for_status()
        return r.json()

    def create_contact(
        self,
        display_name: str,
        email: str | None = None,
        mobile_phone: str | None = None,
        company_name: str | None = None,
    ) -> Dict[str, Any]:
        """Create a contact in the mailbox default contacts store."""
        payload: Dict[str, Any] = {"displayName": display_name}
        if email:
            payload["emailAddresses"] = [{"address": email, "name": display_name}]
        if mobile_phone:
            payload["mobilePhone"] = mobile_phone
        if company_name:
            payload["companyName"] = company_name

        url = f"{GRAPH_BASE}{self._mailbox_prefix()}/contacts"
        r = self.session.post(url, json=payload, timeout=30)
        r.raise_for_status()
        return r.json()

    def update_contact(
        self,
        contact_id: str,
        display_name: str | None = None,
        email: str | None = None,
        mobile_phone: str | None = None,
        company_name: str | None = None,
    ) -> Dict[str, Any]:
        """Update selected fields on an existing contact."""
        payload: Dict[str, Any] = {}
        if display_name is not None:
            payload["displayName"] = display_name
        if email is not None:
            payload["emailAddresses"] = [{"address": email, "name": display_name or ""}]
        if mobile_phone is not None:
            payload["mobilePhone"] = mobile_phone
        if company_name is not None:
            payload["companyName"] = company_name
        if not payload:
            raise ValueError("At least one field must be provided for update")

        url = f"{GRAPH_BASE}{self._mailbox_prefix()}/contacts/{contact_id}"
        r = self.session.patch(url, json=payload, timeout=30)
        r.raise_for_status()
        if r.content:
            return r.json()
        rg = self.session.get(url, timeout=30)
        rg.raise_for_status()
        return rg.json()

    def delete_contact(self, contact_id: str) -> None:
        """Delete an existing contact from the mailbox."""
        url = f"{GRAPH_BASE}{self._mailbox_prefix()}/contacts/{contact_id}"
        r = self.session.delete(url, timeout=30)
        r.raise_for_status()

    def list_task_lists(self, top_n: int = 50) -> List[Dict[str, Any]]:
        """Return Microsoft To Do task lists for the mailbox."""
        url = f"{GRAPH_BASE}{self._mailbox_prefix()}/todo/lists"
        params = {
            "$top": str(top_n),
        }
        r = self.session.get(url, params=params, timeout=30)
        r.raise_for_status()
        return r.json().get("value", [])

    def list_tasks(self, list_id: str, top_n: int = 50) -> List[Dict[str, Any]]:
        """Return tasks from a Microsoft To Do task list."""
        url = f"{GRAPH_BASE}{self._mailbox_prefix()}/todo/lists/{list_id}/tasks"
        params = {
            "$top": str(top_n),
        }
        r = self.session.get(url, params=params, timeout=30)
        r.raise_for_status()
        return r.json().get("value", [])

    def get_task(self, list_id: str, task_id: str) -> Dict[str, Any]:
        """Fetch a single Microsoft To Do task by id.

        Graph's direct `/tasks/{id}` lookup has been inconsistent in this environment,
        so we do a bounded list scan and match by id.
        """
        tasks = self.list_tasks(list_id=list_id, top_n=200)
        for item in tasks:
            if item.get("id") == task_id:
                return item
        raise RuntimeError(f"Task not found in list {list_id}: {task_id}")

    def get_task_raw(self, list_id: str, task_id: str) -> Dict[str, Any]:
        """Fetch a single task with practical debug metadata."""
        tasks = self.list_tasks(list_id=list_id, top_n=200)
        matched = next((item for item in tasks if item.get("id") == task_id), None)
        return {
            "lookup_method": "list-scan",
            "list_id": list_id,
            "task_id": task_id,
            "tasks_scanned": len(tasks),
            "found": matched is not None,
            "etag": ((matched or {}).get("@odata.etag") or (matched or {}).get("etag")),
            "task": matched,
        }

    def create_task(
        self,
        list_id: str,
        title: str,
        body_text: str = "",
        due_date: str | None = None,
    ) -> Dict[str, Any]:
        """Create a Microsoft To Do task in the specified list."""
        payload: Dict[str, Any] = {"title": title}
        if body_text:
            payload["body"] = {"content": body_text, "contentType": "text"}
        if due_date:
            payload["dueDateTime"] = {"dateTime": f"{due_date}T00:00:00", "timeZone": "UTC"}

        url = f"{GRAPH_BASE}{self._mailbox_prefix()}/todo/lists/{list_id}/tasks"
        r = self.session.post(url, json=payload, timeout=30)
        r.raise_for_status()
        return r.json()

    def update_task(
        self,
        list_id: str,
        task_id: str,
        title: str | None = None,
        body_text: str | None = None,
        due_date: str | None = None,
        status: str | None = None,
    ) -> Dict[str, Any]:
        """Update selected fields on a Microsoft To Do task."""
        payload: Dict[str, Any] = {}
        if title is not None:
            payload["title"] = title
        if body_text is not None:
            payload["body"] = {"content": body_text, "contentType": "text"}
        if due_date is not None:
            payload["dueDateTime"] = {"dateTime": f"{due_date}T00:00:00", "timeZone": "UTC"}
        if status is not None:
            payload["status"] = status
        if not payload:
            raise ValueError("At least one field must be provided for update")

        url = f"{GRAPH_BASE}{self._mailbox_prefix()}/todo/lists/{list_id}/tasks/{task_id}"
        r = self.session.patch(url, json=payload, timeout=30)
        r.raise_for_status()
        if r.content:
            return r.json()
        rg = self.session.get(url, timeout=30)
        rg.raise_for_status()
        return rg.json()

    def delete_task(self, list_id: str, task_id: str) -> None:
        """Delete a Microsoft To Do task from a list."""
        url = f"{GRAPH_BASE}{self._mailbox_prefix()}/todo/lists/{list_id}/tasks/{task_id}"
        rg = self.session.get(url, timeout=30)
        rg.raise_for_status()
        etag = rg.headers.get("ETag")
        headers = {"If-Match": etag} if etag else None
        r = self.session.delete(url, headers=headers, timeout=30)
        r.raise_for_status()

    def create_draft_mail(
        self,
        to_addresses: List[str],
        subject: str,
        body_text: str,
        from_address: str | None = None,
    ) -> Dict[str, Any]:
        if not to_addresses:
            raise ValueError("At least one recipient is required")

        recipients = [{"emailAddress": {"address": addr}} for addr in to_addresses]
        payload = {
            "subject": subject,
            "body": {
                "contentType": "Text",
                "content": body_text,
            },
            "toRecipients": recipients,
        }
        if from_address:
            payload["from"] = {"emailAddress": {"address": from_address}}

        url = f"{GRAPH_BASE}{self._mailbox_prefix()}/messages"
        r = self.session.post(url, json=payload, timeout=30)
        r.raise_for_status()
        return r.json()

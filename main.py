from __future__ import annotations

import argparse
import json
from datetime import datetime, timedelta, timezone
from pathlib import Path
from typing import Any

from email_assistant.auth import GraphAppOnlyAuthenticator
from email_assistant.config import load_settings, load_shared_app_only_config, load_triage_app_only_config
from email_assistant.graph_client import GraphClient
from email_assistant.pipeline import build_suggestions, to_dict_rows


def _run_dir(base: Path) -> Path:
    ts = datetime.utcnow().strftime("%Y%m%dT%H%M%SZ")
    d = base / "runs" / ts
    d.mkdir(parents=True, exist_ok=True)
    return d


def _app_only_client(which: str) -> GraphClient:
    if which == "triage":
        cfg = load_triage_app_only_config()
    elif which == "shared":
        cfg = load_shared_app_only_config()
    else:
        raise ValueError(f"Unknown app-only client type: {which}")

    auth = GraphAppOnlyAuthenticator(
        tenant_id=cfg.tenant_id,
        client_id=cfg.client_id,
        cert_thumbprint=cfg.cert_thumbprint,
        cert_path=cfg.cert_path,
        key_path=cfg.key_path,
    )
    token = auth.acquire_token()
    return GraphClient(token["access_token"], cfg.mailbox_user_id)


def cmd_run() -> None:
    s = load_settings()
    client = _app_only_client("triage")
    messages = client.list_recent_inbox(lookback_minutes=s.lookback_minutes, top_n=s.top_n)
    suggestions = build_suggestions(
        messages,
        tone=s.reply_tone,
        detail_level=s.reply_detail_level,
        preference_profile=s.preference_profile,
        enable_research=s.enable_research,
        max_alternatives=s.max_alternatives,
        github_priority_repos=s.github_priority_repos,
        github_deferred_repos=s.github_deferred_repos,
    )

    out_dir = _run_dir(s.data_dir)
    json_path = out_dir / "suggestions.json"
    md_path = out_dir / "digest.md"

    rows = to_dict_rows(suggestions)
    json_path.write_text(json.dumps(rows, indent=2, ensure_ascii=False))

    lines = ["# Email Assistant Digest", "", f"Messages processed: {len(rows)}", ""]
    for idx, row in enumerate(rows, start=1):
        lines.append(f"## {idx}. [{row['classification']}] {row['subject'] or '(no subject)'}")
        lines.append(f"- From: {row['from_address']}")
        lines.append(f"- Received: {row['received_at']}")
        lines.append(f"- Confidence: {row['confidence']}")
        lines.append(f"- Source type: {row.get('source_type', 'email')}")
        lines.append(f"- Intent: {row.get('intent', 'general-reply')}")
        if row.get("source_type") == "github":
            lines.append(f"- GitHub repo: {row.get('github_repo') or '(unknown)'}")
            lines.append(f"- GitHub bucket: {row.get('github_bucket') or 'low'}")
            if row.get("action_hint"):
                lines.append(f"- Action hint: {row['action_hint']}")
        lines.append(f"- Draft recommended: {row['draft_recommended']}")
        if row.get("skip_reason"):
            lines.append(f"- Skip reason: {row['skip_reason']}")
        for b in row["summary_3_bullets"]:
            lines.append(f"- {b}")
        for note in row.get("research_notes", []):
            lines.append(f"- Research: {note}")
        if row.get("alternatives"):
            lines.append("- Alternatives to compare:")
            for alt in row["alternatives"]:
                lines.append(f"  - {alt}")
        if row.get("intent") == "recommend-compare":
            lines.append("- Decision matrix: Cost | Risk | Effort | Compatibility")
        if row.get("suggested_reply_draft"):
            lines.append("- Suggested reply draft:")
            lines.append("```")
            lines.append(row["suggested_reply_draft"])
            lines.append("```")
        lines.append("")

    md_path.write_text("\n".join(lines))
    print(f"Wrote: {json_path}")
    print(f"Wrote: {md_path}")


def cmd_github_run(as_json: bool = False) -> None:
    s = load_settings()
    client = _app_only_client("triage")
    messages = client.list_messages_in_folder(s.github_source_folder, top_n=max(100, s.top_n))
    suggestions = build_suggestions(
        messages,
        tone=s.reply_tone,
        detail_level=s.reply_detail_level,
        preference_profile=s.preference_profile,
        enable_research=s.enable_research,
        max_alternatives=s.max_alternatives,
        github_priority_repos=s.github_priority_repos,
        github_deferred_repos=s.github_deferred_repos,
    )

    out_dir = _run_dir(s.data_dir)
    json_path = out_dir / "suggestions.json"
    md_path = out_dir / "digest.md"
    rows = to_dict_rows(suggestions)
    json_path.write_text(json.dumps(rows, indent=2, ensure_ascii=False))
    md_path.write_text("# GitHub source-folder run\n\nUse `python main.py github-digest` for bucketed summary.\n")
    if as_json:
        _emit_json({
            "ok": True,
            "dry_run": False,
            "action": "github-run",
            "run_dir": str(out_dir),
            "suggestions_path": str(json_path),
            "digest_path": str(md_path),
            "count": len(rows),
        })
        return
    print(f"Wrote: {json_path}")
    print(f"Wrote: {md_path}")


def cmd_github_digest(as_json: bool = False) -> None:
    s = load_settings()
    runs_dir = s.data_dir / "runs"
    if not runs_dir.exists():
        raise RuntimeError("No run outputs found. Execute `python main.py run` first.")
    latest = sorted([p for p in runs_dir.iterdir() if p.is_dir()])[-1]
    suggestions_path = latest / "suggestions.json"
    if not suggestions_path.exists():
        raise RuntimeError(f"Missing suggestions file: {suggestions_path}")
    rows = json.loads(suggestions_path.read_text())
    gh = [r for r in rows if r.get("source_type") == "github"]
    buckets: dict[str, list[dict[str, object]]] = {"priority": [], "deferred": [], "low": []}
    for row in gh:
        bucket = row.get("github_bucket") or "low"
        buckets.setdefault(bucket, []).append(row)
    counts_line = (
        f"Priority: {len(buckets.get('priority', []))} | "
        f"Deferred: {len(buckets.get('deferred', []))} | "
        f"Low: {len(buckets.get('low', []))}"
    )
    out_lines = [
        "# GitHub Mail Digest",
        "",
        f"Total GitHub notifications in latest run: {len(gh)}",
        counts_line,
        "",
    ]
    for bucket_name in ["priority", "deferred", "low"]:
        items = buckets.get(bucket_name, [])
        if not items:
            continue
        out_lines.append(f"## {bucket_name.title()}")
        for row in items[:10]:
            repo = row.get("github_repo") or "(repo unknown)"
            subj = row.get("subject") or "(no subject)"
            hint = row.get("action_hint") or ""
            out_lines.append(f"- [{repo}] {subj}")
            if hint:
                out_lines.append(f"  - {hint}")
        out_lines.append("")
    out_path = latest / "github_digest.md"
    out_path.write_text("\n".join(out_lines))
    if as_json:
        _emit_json({
            "ok": True,
            "dry_run": False,
            "action": "github-digest",
            "run_dir": str(latest),
            "digest_path": str(out_path),
            "count": len(gh),
            "buckets": {k: len(v) for k, v in buckets.items()},
        })
        return
    print(f"Wrote: {out_path}")


def cmd_github_move(as_json: bool = False) -> None:
    s = load_settings()
    client = _app_only_client("triage")
    runs_dir = s.data_dir / "runs"
    if not runs_dir.exists():
        raise RuntimeError("No run outputs found. Execute `python main.py github-run` first.")
    latest = sorted([p for p in runs_dir.iterdir() if p.is_dir()])[-1]
    suggestions_path = latest / "suggestions.json"
    if not suggestions_path.exists():
        raise RuntimeError(f"Missing suggestions file: {suggestions_path}")
    rows = json.loads(suggestions_path.read_text())
    moved = []
    skipped = []
    bucket_to_folder = {
        "priority": s.github_priority_folder,
        "deferred": s.github_deferred_folder,
        "low": s.github_low_folder,
    }
    for row in rows:
        if row.get("source_type") != "github":
            continue
        message_id = row.get("message_id")
        bucket = row.get("github_bucket") or "low"
        target_folder = bucket_to_folder.get(bucket, s.github_low_folder)
        if not message_id:
            skipped.append({"reason": "missing message_id", "subject": row.get("subject")})
            continue
        try:
            client.move_message_to_child_folder(message_id, s.github_source_folder, target_folder)
            moved.append({"message_id": message_id, "bucket": bucket, "target_folder": target_folder})
        except Exception as exc:
            skipped.append({"message_id": message_id, "reason": str(exc), "target_folder": target_folder})
    moved_path = latest / "github_moved.json"
    skipped_path = latest / "github_move_skipped.json"
    moved_path.write_text(json.dumps(moved, indent=2))
    skipped_path.write_text(json.dumps(skipped, indent=2))
    if as_json:
        _emit_json({
            "ok": True,
            "dry_run": False,
            "action": "github-move",
            "run_dir": str(latest),
            "count": len(moved),
            "moved_count": len(moved),
            "skipped_count": len(skipped),
            "moved_path": str(moved_path),
            "skipped_path": str(skipped_path),
        })
        return
    print(f"Moved {len(moved)} GitHub messages. Details: {moved_path}")
    print(f"Skipped {len(skipped)} messages. Details: {skipped_path}")


def cmd_create_drafts(as_json: bool = False) -> None:
    s = load_settings()
    client = _app_only_client("triage")
    runs_dir = s.data_dir / "runs"
    if not runs_dir.exists():
        raise RuntimeError("No run outputs found. Execute `python main.py run` first.")
    latest = sorted([p for p in runs_dir.iterdir() if p.is_dir()])[-1]
    suggestions_path = latest / "suggestions.json"
    if not suggestions_path.exists():
        raise RuntimeError(f"Missing suggestions file: {suggestions_path}")
    suggestions = json.loads(suggestions_path.read_text())
    created = []
    skipped = []
    for row in suggestions:
        if not row.get("draft_recommended") or not row.get("suggested_reply_draft"):
            skipped.append({
                "source_message_id": row.get("message_id"),
                "reason": row.get("skip_reason") or "draft not recommended",
            })
            continue
        draft = client.create_draft_reply(row["message_id"], row["suggested_reply_draft"])
        created.append({"source_message_id": row["message_id"], "draft_id": draft.get("id")})
    out_path = latest / "created_drafts.json"
    out_path.write_text(json.dumps(created, indent=2))
    skipped_path = latest / "skipped_drafts.json"
    skipped_path.write_text(json.dumps(skipped, indent=2))
    if as_json:
        _emit_json({
            "ok": True,
            "dry_run": False,
            "action": "create-drafts",
            "run_dir": str(latest),
            "count": len(created),
            "created_count": len(created),
            "skipped_count": len(skipped),
            "created_path": str(out_path),
            "skipped_path": str(skipped_path),
        })
        return
    print(f"Created {len(created)} drafts. Details: {out_path}")
    print(f"Skipped {len(skipped)} items. Details: {skipped_path}")


def cmd_send_mail(
    to: str,
    subject: str,
    body: str,
    body_file: str | None,
    dry_run: bool,
    as_json: bool = False,
) -> None:
    """Send a new outbound message from the shared mailbox."""
    s = load_settings()
    cfg = load_shared_app_only_config()
    final_body = body
    if body_file:
        final_body = Path(body_file).read_text().strip()
    recipients = [addr.strip() for addr in to.split(",") if addr.strip()]
    if not recipients:
        raise RuntimeError("At least one recipient is required via --to")
    if dry_run:
        if as_json:
            _emit_json({
                "ok": True,
                "dry_run": True,
                "action": "send-mail",
                "to": recipients,
                "subject": subject,
                "body": final_body,
            })
            return
        print("DRY RUN (no email sent)")
        print(f"To: {', '.join(recipients)}")
        print(f"Subject: {subject}")
        print("Body:")
        print(final_body)
        return
    if not s.allow_send:
        raise RuntimeError("Sending is disabled. Set ALLOW_SEND=true in .env to enable send-mail.")
    client = _app_only_client("shared")
    client.send_mail(recipients, subject=subject, body_text=final_body, from_address=cfg.from_address)
    if as_json:
        _emit_json({
            "ok": True,
            "dry_run": False,
            "action": "send-mail",
            "mailbox": cfg.mailbox_user_id,
            "from": cfg.from_address,
            "to": recipients,
            "subject": subject,
        })
        return
    print(f"Email sent to: {', '.join(recipients)}")


def cmd_reply_draft(
    message_id: str | None,
    conversation_id: str | None,
    body: str,
    body_file: str | None,
    dry_run: bool,
    as_json: bool = False,
) -> None:
    """Create a reply draft for an existing message or the newest message in a conversation."""
    cfg = load_triage_app_only_config()
    final_body = body
    if body_file:
        final_body = Path(body_file).read_text().strip()
    if not final_body.strip():
        raise RuntimeError("Reply body is required via --body or --body-file")
    if bool(message_id) == bool(conversation_id):
        raise RuntimeError("Provide exactly one of --message-id or --conversation-id")

    client = _app_only_client("triage")
    resolved_message_id = message_id
    if conversation_id:
        messages = client.list_conversation_messages(conversation_id=conversation_id, top_n=20)
        if not messages:
            raise RuntimeError(f"No messages found for conversation: {conversation_id}")
        mailbox_lower = cfg.mailbox_user_id.strip().lower()
        replyable = [
            item
            for item in messages
            if (((item.get("from") or {}).get("emailAddress") or {}).get("address") or "").strip().lower()
            != mailbox_lower
        ]
        target = replyable[-1] if replyable else messages[-1]
        resolved_message_id = target.get("id")
        if not resolved_message_id:
            raise RuntimeError(f"Resolved message in conversation has no id: {conversation_id}")

    if dry_run:
        if as_json:
            _emit_json({
                "ok": True,
                "dry_run": True,
                "action": "reply-draft",
                "mailbox": cfg.mailbox_user_id,
                "message_id": resolved_message_id,
                "conversation_id": conversation_id,
                "body": final_body,
            })
            return
        print("DRY RUN (no reply draft created)")
        print(f"Mailbox: {cfg.mailbox_user_id}")
        if conversation_id:
            print(f"Conversation id: {conversation_id}")
        print(f"Message id: {resolved_message_id}")
        print("Body:")
        print(final_body)
        return

    if not resolved_message_id:
        raise RuntimeError("Could not resolve a source message id for reply draft")
    draft = client.create_draft_reply(resolved_message_id, final_body)
    if as_json:
        _emit_json({
            "ok": True,
            "dry_run": False,
            "action": "reply-draft",
            "mailbox": cfg.mailbox_user_id,
            "message_id": resolved_message_id,
            "conversation_id": conversation_id,
            "draft_id": draft.get("id"),
        })
        return
    print(f"Reply draft created in mailbox: {cfg.mailbox_user_id}")
    if conversation_id:
        print(f"Conversation id: {conversation_id}")
    print(f"Source message id: {resolved_message_id}")
    print(f"Draft id: {draft.get('id')}")


def cmd_draft_mail(
    to: str,
    subject: str,
    body: str,
    body_file: str | None,
    as_json: bool = False,
) -> None:
    cfg = load_shared_app_only_config()
    final_body = body
    if body_file:
        final_body = Path(body_file).read_text().strip()
    recipients = [addr.strip() for addr in to.split(",") if addr.strip()]
    if not recipients:
        raise RuntimeError("At least one recipient is required via --to")
    client = _app_only_client("shared")
    draft = client.create_draft_mail(recipients, subject=subject, body_text=final_body, from_address=cfg.from_address)
    if as_json:
        _emit_json({
            "ok": True,
            "dry_run": False,
            "action": "draft-mail",
            "mailbox": cfg.mailbox_user_id,
            "from": cfg.from_address,
            "to": recipients,
            "subject": subject,
            "draft_id": draft.get("id"),
        })
        return
    print(f"Draft created for: {', '.join(recipients)}")
    print(f"Draft id: {draft.get('id')}")


def _print_messages(mailbox_user_id: str, messages: list[dict[str, Any]]) -> None:
    """Render a compact message list with IDs and sender/subject fields."""
    print(f"Messages against mailbox: {mailbox_user_id}")
    print(f"Messages returned: {len(messages)}")
    for item in messages:
        message_id = item.get("id") or "(no id)"
        subject = item.get("subject") or "(no subject)"
        sender = (((item.get("from") or {}).get("emailAddress") or {}).get("address")) or "(unknown)"
        received = item.get("receivedDateTime") or ""
        convo = item.get("conversationId") or ""
        print(f"- ID: {message_id}")
        line = f"  {received} | {sender} | {subject}"
        if convo:
            line += f" | conversation {convo}"
        print(line)


def cmd_mail_find(
    query: str,
    top_n: int,
    from_address: str | None = None,
    folder: str | None = None,
    days: int | None = None,
    as_json: bool = False,
) -> None:
    """Search mailbox messages by free-text query."""
    cfg = load_triage_app_only_config()
    client = _app_only_client("triage")
    messages = client.search_messages(
        query=query,
        top_n=top_n,
        folder_name=folder,
        from_address=from_address,
        days=days,
    )
    if as_json:
        _emit_json({
            "ok": True,
            "dry_run": False,
            "action": "mail-find",
            "mailbox": cfg.mailbox_user_id,
            "query": query,
            "from": from_address,
            "folder": folder,
            "days": days,
            "count": len(messages),
            "messages": messages,
        })
        return
    print(f"Mail find against mailbox: {cfg.mailbox_user_id}")
    print(f"Query: {query}")
    if from_address:
        print(f"From: {from_address}")
    if folder:
        print(f"Folder: {folder}")
    if days is not None:
        print(f"Days: {days}")
    _print_messages(cfg.mailbox_user_id, messages)


def cmd_mail_get(message_id: str, as_json: bool = False) -> None:
    """Fetch one message by exact Graph message id."""
    cfg = load_triage_app_only_config()
    client = _app_only_client("triage")
    message = client.get_message(message_id)
    if as_json:
        _emit_json({
            "ok": True,
            "dry_run": False,
            "action": "mail-get",
            "mailbox": cfg.mailbox_user_id,
            "message": message,
        })
        return
    print(f"Mail get against mailbox: {cfg.mailbox_user_id}")
    _print_messages(cfg.mailbox_user_id, [message])
    body = ((message.get("body") or {}).get("content")) or ""
    if body:
        print("Body:")
        print(body)


def cmd_mail_flag(message_id: str, dry_run: bool, as_json: bool = False) -> None:
    """Flag a message so it shows in flagged/Todo workflows."""
    cfg = load_triage_app_only_config()
    if dry_run:
        if as_json:
            _emit_json({
                "ok": True,
                "dry_run": True,
                "action": "mail-flag",
                "mailbox": cfg.mailbox_user_id,
                "message_id": message_id,
                "flag": {"flagStatus": "flagged"},
            })
            return
        print("DRY RUN (message not flagged)")
        print(f"Mailbox: {cfg.mailbox_user_id}")
        print(f"Message id: {message_id}")
        return
    client = _app_only_client("triage")
    message = client.update_message_flag(message_id, "flagged")
    if as_json:
        _emit_json({
            "ok": True,
            "dry_run": False,
            "action": "mail-flag",
            "mailbox": cfg.mailbox_user_id,
            "message": message,
        })
        return
    print(f"Message flagged in mailbox: {cfg.mailbox_user_id}")
    print(f"Message id: {message_id}")


def cmd_mail_unflag(message_id: str, dry_run: bool, as_json: bool = False) -> None:
    """Remove a message flag."""
    cfg = load_triage_app_only_config()
    if dry_run:
        if as_json:
            _emit_json({
                "ok": True,
                "dry_run": True,
                "action": "mail-unflag",
                "mailbox": cfg.mailbox_user_id,
                "message_id": message_id,
                "flag": {"flagStatus": "notFlagged"},
            })
            return
        print("DRY RUN (message not unflagged)")
        print(f"Mailbox: {cfg.mailbox_user_id}")
        print(f"Message id: {message_id}")
        return
    client = _app_only_client("triage")
    message = client.update_message_flag(message_id, "notFlagged")
    if as_json:
        _emit_json({
            "ok": True,
            "dry_run": False,
            "action": "mail-unflag",
            "mailbox": cfg.mailbox_user_id,
            "message": message,
        })
        return
    print(f"Message unflagged in mailbox: {cfg.mailbox_user_id}")
    print(f"Message id: {message_id}")


def cmd_mail_complete_flag(message_id: str, dry_run: bool, as_json: bool = False) -> None:
    """Mark a flagged message as complete."""
    cfg = load_triage_app_only_config()
    if dry_run:
        if as_json:
            _emit_json({
                "ok": True,
                "dry_run": True,
                "action": "mail-complete-flag",
                "mailbox": cfg.mailbox_user_id,
                "message_id": message_id,
                "flag": {"flagStatus": "complete"},
            })
            return
        print("DRY RUN (message flag not completed)")
        print(f"Mailbox: {cfg.mailbox_user_id}")
        print(f"Message id: {message_id}")
        return
    client = _app_only_client("triage")
    message = client.update_message_flag(message_id, "complete")
    if as_json:
        _emit_json({
            "ok": True,
            "dry_run": False,
            "action": "mail-complete-flag",
            "mailbox": cfg.mailbox_user_id,
            "message": message,
        })
        return
    print(f"Message flag completed in mailbox: {cfg.mailbox_user_id}")
    print(f"Message id: {message_id}")


def cmd_thread_get(conversation_id: str, top_n: int, as_json: bool = False) -> None:
    """Fetch messages for a thread/conversation by conversation id."""
    cfg = load_triage_app_only_config()
    client = _app_only_client("triage")
    messages = client.list_conversation_messages(conversation_id=conversation_id, top_n=top_n)
    if as_json:
        _emit_json({
            "ok": True,
            "dry_run": False,
            "action": "thread-get",
            "mailbox": cfg.mailbox_user_id,
            "conversation_id": conversation_id,
            "count": len(messages),
            "messages": messages,
        })
        return
    print(f"Thread get against mailbox: {cfg.mailbox_user_id}")
    print(f"Conversation id: {conversation_id}")
    _print_messages(cfg.mailbox_user_id, messages)


def cmd_app_test_read(which: str, folder: str, top_n: int, as_json: bool = False) -> None:
    cfg = load_triage_app_only_config() if which == "triage" else load_shared_app_only_config()
    client = _app_only_client(which)
    messages = client.list_messages_in_folder(folder, top_n=top_n)
    if as_json:
        _emit_json({
            "ok": True,
            "dry_run": False,
            "action": "app-test-read",
            "which": which,
            "mailbox": cfg.mailbox_user_id,
            "folder": folder,
            "count": len(messages),
            "messages": messages,
        })
        return
    print(f"App-only {which} read test against mailbox: {cfg.mailbox_user_id}")
    print(f"Folder: {folder}")
    print(f"Messages returned: {len(messages)}")
    for item in messages[:top_n]:
        sender = (((item.get("from") or {}).get("emailAddress") or {}).get("address")) or "(unknown)"
        print(f"- {item.get('receivedDateTime')} | {sender} | {item.get('subject') or '(no subject)'}")


def cmd_app_test_draft(
    which: str,
    to: str,
    subject: str,
    body: str,
    body_file: str | None,
    as_json: bool = False,
) -> None:
    cfg = load_triage_app_only_config() if which == "triage" else load_shared_app_only_config()
    client = _app_only_client(which)
    final_body = body
    if body_file:
        final_body = Path(body_file).read_text().strip()
    recipients = [addr.strip() for addr in to.split(",") if addr.strip()]
    if not recipients:
        raise RuntimeError("At least one recipient is required via --to")
    draft = client.create_draft_mail(recipients, subject=subject, body_text=final_body, from_address=cfg.from_address)
    if as_json:
        _emit_json({
            "ok": True,
            "dry_run": False,
            "action": "app-test-draft",
            "which": which,
            "mailbox": cfg.mailbox_user_id,
            "from": cfg.from_address,
            "to": recipients,
            "subject": subject,
            "draft_id": draft.get("id"),
        })
        return
    print(f"App-only {which} draft test created for: {', '.join(recipients)}")
    print(f"Mailbox: {cfg.mailbox_user_id}")
    if cfg.from_address:
        print(f"From: {cfg.from_address}")
    print(f"Draft id: {draft.get('id')}")


def cmd_app_test_send(
    which: str,
    to: str,
    subject: str,
    body: str,
    body_file: str | None,
    dry_run: bool,
    as_json: bool = False,
) -> None:
    cfg = load_triage_app_only_config() if which == "triage" else load_shared_app_only_config()
    final_body = body
    if body_file:
        final_body = Path(body_file).read_text().strip()
    recipients = [addr.strip() for addr in to.split(",") if addr.strip()]
    if not recipients:
        raise RuntimeError("At least one recipient is required via --to")
    if dry_run:
        if as_json:
            _emit_json({
                "ok": True,
                "dry_run": True,
                "action": "app-test-send",
                "which": which,
                "mailbox": cfg.mailbox_user_id,
                "from": cfg.from_address,
                "to": recipients,
                "subject": subject,
                "body": final_body,
            })
            return
        print(f"DRY RUN app-only {which} send test")
        print(f"Mailbox: {cfg.mailbox_user_id}")
        if cfg.from_address:
            print(f"From: {cfg.from_address}")
        print(f"To: {', '.join(recipients)}")
        print(f"Subject: {subject}")
        print("Body:")
        print(final_body)
        return
    client = _app_only_client(which)
    client.send_mail(recipients, subject=subject, body_text=final_body, from_address=cfg.from_address)
    if as_json:
        _emit_json({
            "ok": True,
            "dry_run": False,
            "action": "app-test-send",
            "which": which,
            "mailbox": cfg.mailbox_user_id,
            "from": cfg.from_address,
            "to": recipients,
            "subject": subject,
        })
        return
    print(f"App-only {which} send test completed to: {', '.join(recipients)}")


def _emit_json(data: dict[str, Any] | list[dict[str, Any]]) -> None:
    """Emit stable JSON for automation-friendly CLI usage."""
    print(json.dumps(data, indent=2, ensure_ascii=False))


def _emit_error_json(exc: Exception, command: str | None = None) -> None:
    """Emit stable JSON error output for automation-friendly CLI usage."""
    _emit_json({
        "ok": False,
        "error_type": exc.__class__.__name__,
        "error": str(exc),
        "command": command,
    })


def _print_calendar_events(
    mailbox_user_id: str,
    start_dt: datetime,
    end_dt: datetime,
    events: list[dict[str, Any]],
) -> None:
    """Render a compact event list for calendar read commands."""
    print(f"Calendar against mailbox: {mailbox_user_id}")
    print(f"Window: {start_dt.isoformat()} -> {end_dt.isoformat()}")
    print(f"Events returned: {len(events)}")
    for item in events:
        start = (item.get("start") or {}).get("dateTime") or "(unknown start)"
        end = (item.get("end") or {}).get("dateTime") or "(unknown end)"
        subject = item.get("subject") or "(no subject)"
        location = ((item.get("location") or {}).get("displayName")) or ""
        line = f"- {start} -> {end} | {subject}"
        if location:
            line += f" | {location}"
        print(line)


def cmd_calendar_test_read(days: int, top_n: int, as_json: bool = False) -> None:
    """Test read-only calendar access using the triage app."""
    cfg = load_triage_app_only_config()
    client = _app_only_client("triage")
    start_dt = datetime.now(timezone.utc)
    end_dt = start_dt + timedelta(days=days)
    events = client.list_calendar_view(start_dt=start_dt, end_dt=end_dt, top_n=top_n)
    if as_json:
        _emit_json({
            "ok": True,
            "dry_run": False,
            "action": "calendar-test-read",
            "mailbox": cfg.mailbox_user_id,
            "window": {"start": start_dt.isoformat(), "end": end_dt.isoformat()},
            "count": len(events),
            "events": events,
        })
        return
    _print_calendar_events(cfg.mailbox_user_id, start_dt, end_dt, events)


def cmd_calendar_list(days: int, top_n: int, as_json: bool = False) -> None:
    """List upcoming events from the triage mailbox calendar."""
    cfg = load_triage_app_only_config()
    client = _app_only_client("triage")
    start_dt = datetime.now(timezone.utc)
    end_dt = start_dt + timedelta(days=days)
    events = client.list_calendar_view(start_dt=start_dt, end_dt=end_dt, top_n=top_n)
    if as_json:
        _emit_json({
            "ok": True,
            "dry_run": False,
            "action": "calendar-list",
            "mailbox": cfg.mailbox_user_id,
            "window": {"start": start_dt.isoformat(), "end": end_dt.isoformat()},
            "count": len(events),
            "events": events,
        })
        return
    _print_calendar_events(cfg.mailbox_user_id, start_dt, end_dt, events)


def cmd_calendar_today(top_n: int, as_json: bool = False) -> None:
    """List events for the current UTC day from the triage mailbox calendar."""
    cfg = load_triage_app_only_config()
    client = _app_only_client("triage")
    now = datetime.now(timezone.utc)
    start_dt = now.replace(hour=0, minute=0, second=0, microsecond=0)
    end_dt = start_dt + timedelta(days=1)
    events = client.list_calendar_view(start_dt=start_dt, end_dt=end_dt, top_n=top_n)
    if as_json:
        _emit_json({
            "ok": True,
            "dry_run": False,
            "action": "calendar-today",
            "mailbox": cfg.mailbox_user_id,
            "window": {"start": start_dt.isoformat(), "end": end_dt.isoformat()},
            "count": len(events),
            "events": events,
        })
        return
    _print_calendar_events(cfg.mailbox_user_id, start_dt, end_dt, events)


def cmd_calendar_add(
    subject: str,
    start_iso: str,
    end_iso: str,
    body: str,
    location: str | None,
    all_day: bool,
    dry_run: bool,
    as_json: bool = False,
) -> None:
    """Create a calendar event in the triage mailbox."""
    cfg = load_triage_app_only_config()
    start_dt = datetime.fromisoformat(start_iso)
    end_dt = datetime.fromisoformat(end_iso)
    if start_dt.tzinfo is None or end_dt.tzinfo is None:
        raise RuntimeError("--start and --end must include an explicit timezone offset")
    start_dt = start_dt.astimezone(timezone.utc)
    end_dt = end_dt.astimezone(timezone.utc)

    if dry_run:
        if as_json:
            _emit_json({
                "ok": True,
                "dry_run": True,
                "action": "calendar-add",
                "mailbox": cfg.mailbox_user_id,
                "subject": subject,
                "start": start_dt.isoformat(),
                "end": end_dt.isoformat(),
                "location": location,
                "all_day": all_day,
                "body": body,
            })
            return
        print("DRY RUN (no calendar event created)")
        print(f"Mailbox: {cfg.mailbox_user_id}")
        print(f"Subject: {subject}")
        print(f"Start: {start_dt.isoformat()}")
        print(f"End: {end_dt.isoformat()}")
        print(f"All day: {all_day}")
        if location:
            print(f"Location: {location}")
        if body:
            print("Body:")
            print(body)
        return

    client = _app_only_client("triage")
    event = client.create_calendar_event(
        subject=subject,
        start_dt=start_dt,
        end_dt=end_dt,
        body_text=body,
        location=location,
        is_all_day=all_day,
    )
    if as_json:
        _emit_json({
            "ok": True,
            "dry_run": False,
            "action": "calendar-add",
            "mailbox": cfg.mailbox_user_id,
            "event": event,
        })
        return
    print(f"Calendar event created in mailbox: {cfg.mailbox_user_id}")
    print(f"Event id: {event.get('id')}")
    print(f"Subject: {event.get('subject') or subject}")


def cmd_calendar_update(
    event_id: str,
    subject: str | None,
    start_iso: str | None,
    end_iso: str | None,
    body: str | None,
    location: str | None,
    all_day: bool | None,
    dry_run: bool,
    as_json: bool = False,
) -> None:
    """Update an existing calendar event in the triage mailbox."""
    cfg = load_triage_app_only_config()
    start_dt = datetime.fromisoformat(start_iso).astimezone(timezone.utc) if start_iso else None
    end_dt = datetime.fromisoformat(end_iso).astimezone(timezone.utc) if end_iso else None
    if dry_run:
        if as_json:
            _emit_json({
                "ok": True,
                "dry_run": True,
                "action": "calendar-update",
                "mailbox": cfg.mailbox_user_id,
                "event_id": event_id,
                "subject": subject,
                "start": start_dt.isoformat() if start_dt else None,
                "end": end_dt.isoformat() if end_dt else None,
                "location": location,
                "all_day": all_day,
                "body": body,
            })
            return
        print("DRY RUN (no calendar event updated)")
        print(f"Mailbox: {cfg.mailbox_user_id}")
        print(f"Event id: {event_id}")
        if subject is not None:
            print(f"Subject: {subject}")
        if start_dt is not None:
            print(f"Start: {start_dt.isoformat()}")
        if end_dt is not None:
            print(f"End: {end_dt.isoformat()}")
        if all_day is not None:
            print(f"All day: {all_day}")
        if location is not None:
            print(f"Location: {location}")
        if body is not None:
            print("Body:")
            print(body)
        return

    client = _app_only_client("triage")
    event = client.update_calendar_event(
        event_id=event_id,
        subject=subject,
        start_dt=start_dt,
        end_dt=end_dt,
        body_text=body,
        location=location,
        is_all_day=all_day,
    )
    if as_json:
        _emit_json({
            "ok": True,
            "dry_run": False,
            "action": "calendar-update",
            "mailbox": cfg.mailbox_user_id,
            "event": event,
        })
        return
    print(f"Calendar event updated in mailbox: {cfg.mailbox_user_id}")
    print(f"Event id: {event.get('id') or event_id}")
    print(f"Subject: {event.get('subject') or subject or '(unchanged)'}")


def cmd_calendar_delete(event_id: str, dry_run: bool, as_json: bool = False) -> None:
    """Delete an existing calendar event from the triage mailbox."""
    cfg = load_triage_app_only_config()
    if dry_run:
        if as_json:
            _emit_json({
                "ok": True,
                "dry_run": True,
                "action": "calendar-delete",
                "mailbox": cfg.mailbox_user_id,
                "event_id": event_id,
            })
            return
        print("DRY RUN (no calendar event deleted)")
        print(f"Mailbox: {cfg.mailbox_user_id}")
        print(f"Event id: {event_id}")
        return

    client = _app_only_client("triage")
    client.delete_calendar_event(event_id)
    if as_json:
        _emit_json({
            "ok": True,
            "dry_run": False,
            "action": "calendar-delete",
            "mailbox": cfg.mailbox_user_id,
            "event_id": event_id,
        })
        return
    print(f"Calendar event deleted from mailbox: {cfg.mailbox_user_id}")
    print(f"Event id: {event_id}")


def cmd_calendar_find(query: str, days: int, top_n: int, as_json: bool = False) -> None:
    """Find upcoming calendar events by subject text and print their IDs."""
    cfg = load_triage_app_only_config()
    client = _app_only_client("triage")
    start_dt = datetime.now(timezone.utc)
    end_dt = start_dt + timedelta(days=days)
    events = client.list_calendar_view(start_dt=start_dt, end_dt=end_dt, top_n=max(top_n, 50))
    query_lower = query.strip().lower()
    matches = [
        item for item in events if query_lower in (item.get("subject") or "").lower()
    ][:top_n]

    if as_json:
        _emit_json({
            "ok": True,
            "dry_run": False,
            "action": "calendar-find",
            "mailbox": cfg.mailbox_user_id,
            "query": query,
            "window": {"start": start_dt.isoformat(), "end": end_dt.isoformat()},
            "count": len(matches),
            "events": matches,
        })
        return

    print(f"Calendar find against mailbox: {cfg.mailbox_user_id}")
    print(f"Query: {query}")
    print(f"Window: {start_dt.isoformat()} -> {end_dt.isoformat()}")
    print(f"Matches: {len(matches)}")
    for item in matches:
        start = (item.get("start") or {}).get("dateTime") or "(unknown start)"
        end = (item.get("end") or {}).get("dateTime") or "(unknown end)"
        subject = item.get("subject") or "(no subject)"
        event_id = item.get("id") or "(no id)"
        location = ((item.get("location") or {}).get("displayName")) or ""
        print(f"- ID: {event_id}")
        line = f"  {start} -> {end} | {subject}"
        if location:
            line += f" | {location}"
        print(line)


def _print_contacts(mailbox_user_id: str, contacts: list[dict[str, Any]]) -> None:
    """Render a compact contact list with IDs and primary fields."""
    print(f"Contacts against mailbox: {mailbox_user_id}")
    print(f"Contacts returned: {len(contacts)}")
    for item in contacts:
        contact_id = item.get("id") or "(no id)"
        name = item.get("displayName") or "(no name)"
        emails = ", ".join(
            entry.get("address", "")
            for entry in (item.get("emailAddresses") or [])
            if entry.get("address")
        )
        mobile = item.get("mobilePhone") or ""
        company = item.get("companyName") or ""
        print(f"- ID: {contact_id}")
        line = f"  {name}"
        if emails:
            line += f" | {emails}"
        if mobile:
            line += f" | {mobile}"
        if company:
            line += f" | {company}"
        print(line)


def cmd_contacts_test_read(top_n: int, as_json: bool = False) -> None:
    """Test read access to contacts using the triage app."""
    cfg = load_triage_app_only_config()
    client = _app_only_client("triage")
    contacts = client.list_contacts(top_n=top_n)
    if as_json:
        _emit_json({
            "ok": True,
            "dry_run": False,
            "action": "contacts-test-read",
            "mailbox": cfg.mailbox_user_id,
            "count": len(contacts),
            "contacts": contacts,
        })
        return
    _print_contacts(cfg.mailbox_user_id, contacts)


def cmd_contacts_find(query: str, top_n: int, as_json: bool = False) -> None:
    """Find contacts by case-insensitive name/email substring."""
    cfg = load_triage_app_only_config()
    client = _app_only_client("triage")
    query_clean = query.strip()
    query_lower = query_clean.lower()

    contacts: list[dict[str, Any]]
    if "@" in query_clean:
        filter_expr = f"emailAddresses/any(a:a/address eq '{query_clean}')"
        contacts = client.list_contacts(top_n=max(top_n, 20), filter_expr=filter_expr)
    else:
        contacts = client.list_contacts(top_n=500)

    matches = []
    for item in contacts:
        haystack = " ".join(
            [item.get("displayName") or ""]
            + [entry.get("address", "") for entry in (item.get("emailAddresses") or [])]
        ).lower()
        if query_lower in haystack:
            matches.append(item)
        if len(matches) >= top_n:
            break
    if as_json:
        _emit_json({
            "ok": True,
            "dry_run": False,
            "action": "contacts-find",
            "mailbox": cfg.mailbox_user_id,
            "query": query,
            "count": len(matches),
            "contacts": matches,
        })
        return
    print(f"Contacts find against mailbox: {cfg.mailbox_user_id}")
    print(f"Query: {query}")
    _print_contacts(cfg.mailbox_user_id, matches)


def cmd_contact_get(contact_id: str, as_json: bool = False) -> None:
    """Fetch one contact by exact Graph contact id."""
    cfg = load_triage_app_only_config()
    client = _app_only_client("triage")
    contact = client.get_contact(contact_id)
    if as_json:
        _emit_json({
            "ok": True,
            "dry_run": False,
            "action": "contact-get",
            "mailbox": cfg.mailbox_user_id,
            "contact": contact,
        })
        return
    print(f"Contact get against mailbox: {cfg.mailbox_user_id}")
    _print_contacts(cfg.mailbox_user_id, [contact])


def cmd_contacts_add(
    name: str,
    email: str | None,
    mobile: str | None,
    company: str | None,
    dry_run: bool,
    as_json: bool = False,
) -> None:
    """Create a contact in the triage mailbox."""
    cfg = load_triage_app_only_config()
    if dry_run:
        if as_json:
            _emit_json({
                "ok": True,
                "dry_run": True,
                "action": "contacts-add",
                "mailbox": cfg.mailbox_user_id,
                "name": name,
                "email": email,
                "mobile": mobile,
                "company": company,
            })
            return
        print("DRY RUN (no contact created)")
        print(f"Mailbox: {cfg.mailbox_user_id}")
        print(f"Name: {name}")
        if email:
            print(f"Email: {email}")
        if mobile:
            print(f"Mobile: {mobile}")
        if company:
            print(f"Company: {company}")
        return

    client = _app_only_client("triage")
    contact = client.create_contact(
        display_name=name,
        email=email,
        mobile_phone=mobile,
        company_name=company,
    )
    if as_json:
        _emit_json({
            "ok": True,
            "dry_run": False,
            "action": "contacts-add",
            "mailbox": cfg.mailbox_user_id,
            "contact": contact,
        })
        return
    print(f"Contact created in mailbox: {cfg.mailbox_user_id}")
    print(f"Contact id: {contact.get('id')}")
    print(f"Name: {contact.get('displayName') or name}")


def cmd_contacts_update(
    contact_id: str,
    name: str | None,
    email: str | None,
    mobile: str | None,
    company: str | None,
    dry_run: bool,
    as_json: bool = False,
) -> None:
    """Update an existing contact in the triage mailbox."""
    cfg = load_triage_app_only_config()
    if dry_run:
        if as_json:
            _emit_json({
                "ok": True,
                "dry_run": True,
                "action": "contacts-update",
                "mailbox": cfg.mailbox_user_id,
                "contact_id": contact_id,
                "name": name,
                "email": email,
                "mobile": mobile,
                "company": company,
            })
            return
        print("DRY RUN (no contact updated)")
        print(f"Mailbox: {cfg.mailbox_user_id}")
        print(f"Contact id: {contact_id}")
        if name is not None:
            print(f"Name: {name}")
        if email is not None:
            print(f"Email: {email}")
        if mobile is not None:
            print(f"Mobile: {mobile}")
        if company is not None:
            print(f"Company: {company}")
        return

    client = _app_only_client("triage")
    contact = client.update_contact(
        contact_id=contact_id,
        display_name=name,
        email=email,
        mobile_phone=mobile,
        company_name=company,
    )
    if as_json:
        _emit_json({
            "ok": True,
            "dry_run": False,
            "action": "contacts-update",
            "mailbox": cfg.mailbox_user_id,
            "contact": contact,
        })
        return
    print(f"Contact updated in mailbox: {cfg.mailbox_user_id}")
    print(f"Contact id: {contact.get('id') or contact_id}")
    print(f"Name: {contact.get('displayName') or name or '(unchanged)'}")


def cmd_contacts_delete(contact_id: str, dry_run: bool, as_json: bool = False) -> None:
    """Delete an existing contact from the triage mailbox."""
    cfg = load_triage_app_only_config()
    if dry_run:
        if as_json:
            _emit_json({
                "ok": True,
                "dry_run": True,
                "action": "contacts-delete",
                "mailbox": cfg.mailbox_user_id,
                "contact_id": contact_id,
            })
            return
        print("DRY RUN (no contact deleted)")
        print(f"Mailbox: {cfg.mailbox_user_id}")
        print(f"Contact id: {contact_id}")
        return

    client = _app_only_client("triage")
    client.delete_contact(contact_id)
    if as_json:
        _emit_json({
            "ok": True,
            "dry_run": False,
            "action": "contacts-delete",
            "mailbox": cfg.mailbox_user_id,
            "contact_id": contact_id,
        })
        return
    print(f"Contact deleted from mailbox: {cfg.mailbox_user_id}")
    print(f"Contact id: {contact_id}")


def _print_task_lists(mailbox_user_id: str, task_lists: list[dict[str, Any]]) -> None:
    """Render task lists with IDs and display names."""
    print(f"Task lists against mailbox: {mailbox_user_id}")
    print(f"Lists returned: {len(task_lists)}")
    for item in task_lists:
        list_id = item.get("id") or "(no id)"
        name = item.get("displayName") or "(no name)"
        print(f"- ID: {list_id}\n  {name}")


def _print_tasks(mailbox_user_id: str, list_id: str, tasks: list[dict[str, Any]]) -> None:
    """Render tasks with IDs and summary fields."""
    print(f"Tasks against mailbox: {mailbox_user_id}")
    print(f"List id: {list_id}")
    print(f"Tasks returned: {len(tasks)}")
    for item in tasks:
        task_id = item.get("id") or "(no id)"
        title = item.get("title") or "(no title)"
        status = item.get("status") or "(no status)"
        due = ((item.get("dueDateTime") or {}).get("dateTime")) or ""
        etag = item.get("@odata.etag") or item.get("etag") or ""
        line = f"- ID: {task_id}\n  {title} | {status}"
        if due:
            line += f" | due {due}"
        if etag:
            line += f" | etag {etag}"
        print(line)


def cmd_tasks_lists(top_n: int, as_json: bool = False) -> None:
    """List Microsoft To Do task lists using the triage app."""
    cfg = load_triage_app_only_config()
    client = _app_only_client("triage")
    task_lists = client.list_task_lists(top_n=top_n)
    if as_json:
        _emit_json({
            "ok": True,
            "dry_run": False,
            "action": "tasks-lists",
            "mailbox": cfg.mailbox_user_id,
            "count": len(task_lists),
            "task_lists": task_lists,
        })
        return
    _print_task_lists(cfg.mailbox_user_id, task_lists)


def cmd_tasks_list(list_id: str, top_n: int, as_json: bool = False) -> None:
    """List tasks from a specific Microsoft To Do task list."""
    cfg = load_triage_app_only_config()
    client = _app_only_client("triage")
    tasks = client.list_tasks(list_id=list_id, top_n=top_n)
    if as_json:
        _emit_json({
            "ok": True,
            "dry_run": False,
            "action": "tasks-list",
            "mailbox": cfg.mailbox_user_id,
            "list_id": list_id,
            "count": len(tasks),
            "tasks": tasks,
        })
        return
    _print_tasks(cfg.mailbox_user_id, list_id, tasks)


def cmd_tasks_test_read(top_n: int, as_json: bool = False) -> None:
    """Test To Do task-list access by reading the first available list."""
    cfg = load_triage_app_only_config()
    client = _app_only_client("triage")
    task_lists = client.list_task_lists(top_n=10)
    _print_task_lists(cfg.mailbox_user_id, task_lists)
    if not task_lists:
        print("No task lists found.")
        return
    first_list_id = task_lists[0].get("id")
    if not first_list_id:
        print("First task list has no id.")
        return
    print("\nReading tasks from first task list...\n")
    tasks = client.list_tasks(list_id=first_list_id, top_n=top_n)
    _print_tasks(cfg.mailbox_user_id, first_list_id, tasks)


def cmd_tasks_find(list_id: str, query: str, top_n: int, as_json: bool = False) -> None:
    """Find tasks in a specific list by case-insensitive title substring."""
    cfg = load_triage_app_only_config()
    client = _app_only_client("triage")
    tasks = client.list_tasks(list_id=list_id, top_n=200)
    query_lower = query.strip().lower()
    matches = [item for item in tasks if query_lower in (item.get("title") or "").lower()][:top_n]
    if as_json:
        _emit_json({
            "ok": True,
            "dry_run": False,
            "action": "tasks-find",
            "mailbox": cfg.mailbox_user_id,
            "list_id": list_id,
            "query": query,
            "count": len(matches),
            "tasks": matches,
        })
        return
    print(f"Tasks find against mailbox: {cfg.mailbox_user_id}")
    print(f"List id: {list_id}")
    print(f"Query: {query}")
    _print_tasks(cfg.mailbox_user_id, list_id, matches)


def cmd_task_get(list_id: str, task_id: str, raw: bool = False, as_json: bool = False) -> None:
    """Fetch a single Microsoft To Do task by exact id.

    Uses a list-scan lookup because direct Graph task-id reads have been flaky here.
    """
    cfg = load_triage_app_only_config()
    client = _app_only_client("triage")
    if raw:
        result = client.get_task_raw(list_id=list_id, task_id=task_id)
        print(json.dumps(result, indent=2, ensure_ascii=False))
        return

    task = client.get_task(list_id=list_id, task_id=task_id)
    if as_json:
        _emit_json({
            "ok": True,
            "dry_run": False,
            "action": "task-get",
            "mailbox": cfg.mailbox_user_id,
            "list_id": list_id,
            "task": task,
        })
        return
    print(f"Task against mailbox: {cfg.mailbox_user_id}")
    print(f"List id: {list_id}")
    print(f"Task id: {task.get('id') or task_id}")
    print(f"Title: {task.get('title') or '(no title)'}")
    print(f"Status: {task.get('status') or '(no status)'}")
    due = ((task.get('dueDateTime') or {}).get('dateTime')) or ""
    if due:
        print(f"Due: {due}")
    etag = task.get('@odata.etag') or task.get('etag') or ""
    if etag:
        print(f"ETag: {etag}")
    body = ((task.get('body') or {}).get('content')) or ""
    if body:
        print("Body:")
        print(body)


def cmd_tasks_add(
    list_id: str,
    title: str,
    body: str,
    due_date: str | None,
    dry_run: bool,
    as_json: bool = False,
) -> None:
    """Create a task in a specified Microsoft To Do list."""
    cfg = load_triage_app_only_config()
    if dry_run:
        if as_json:
            _emit_json({
                "ok": True,
                "dry_run": True,
                "action": "tasks-add",
                "mailbox": cfg.mailbox_user_id,
                "list_id": list_id,
                "title": title,
                "body": body,
                "due_date": due_date,
            })
            return
        print("DRY RUN (no task created)")
        print(f"Mailbox: {cfg.mailbox_user_id}")
        print(f"List id: {list_id}")
        print(f"Title: {title}")
        if due_date:
            print(f"Due date: {due_date}")
        if body:
            print("Body:")
            print(body)
        return

    client = _app_only_client("triage")
    task = client.create_task(list_id=list_id, title=title, body_text=body, due_date=due_date)
    if as_json:
        _emit_json({
            "ok": True,
            "dry_run": False,
            "action": "tasks-add",
            "mailbox": cfg.mailbox_user_id,
            "list_id": list_id,
            "task": task,
        })
        return
    print(f"Task created in mailbox: {cfg.mailbox_user_id}")
    print(f"List id: {list_id}")
    print(f"Task id: {task.get('id')}")
    print(f"Title: {task.get('title') or title}")


def cmd_tasks_update(
    list_id: str,
    task_id: str,
    title: str | None,
    body: str | None,
    due_date: str | None,
    dry_run: bool,
    as_json: bool = False,
) -> None:
    """Update an existing Microsoft To Do task."""
    cfg = load_triage_app_only_config()
    if dry_run:
        if as_json:
            _emit_json({
                "ok": True,
                "dry_run": True,
                "action": "tasks-update",
                "mailbox": cfg.mailbox_user_id,
                "list_id": list_id,
                "task_id": task_id,
                "title": title,
                "body": body,
                "due_date": due_date,
            })
            return
        print("DRY RUN (no task updated)")
        print(f"Mailbox: {cfg.mailbox_user_id}")
        print(f"List id: {list_id}")
        print(f"Task id: {task_id}")
        if title is not None:
            print(f"Title: {title}")
        if due_date is not None:
            print(f"Due date: {due_date}")
        if body is not None:
            print("Body:")
            print(body)
        return

    client = _app_only_client("triage")
    task = client.update_task(list_id=list_id, task_id=task_id, title=title, body_text=body, due_date=due_date)
    if as_json:
        _emit_json({
            "ok": True,
            "dry_run": False,
            "action": "tasks-update",
            "mailbox": cfg.mailbox_user_id,
            "list_id": list_id,
            "task": task,
        })
        return
    print(f"Task updated in mailbox: {cfg.mailbox_user_id}")
    print(f"List id: {list_id}")
    print(f"Task id: {task.get('id') or task_id}")
    print(f"Title: {task.get('title') or title or '(unchanged)'}")


def cmd_tasks_complete(list_id: str, task_id: str, dry_run: bool, as_json: bool = False) -> None:
    """Mark an existing Microsoft To Do task as completed."""
    cfg = load_triage_app_only_config()
    if dry_run:
        if as_json:
            _emit_json({
                "ok": True,
                "dry_run": True,
                "action": "tasks-complete",
                "mailbox": cfg.mailbox_user_id,
                "list_id": list_id,
                "task_id": task_id,
                "status": "completed",
            })
            return
        print("DRY RUN (task not completed)")
        print(f"Mailbox: {cfg.mailbox_user_id}")
        print(f"List id: {list_id}")
        print(f"Task id: {task_id}")
        print("Status: completed")
        return

    client = _app_only_client("triage")
    task = client.update_task(list_id=list_id, task_id=task_id, status="completed")
    if as_json:
        _emit_json({
            "ok": True,
            "dry_run": False,
            "action": "tasks-complete",
            "mailbox": cfg.mailbox_user_id,
            "list_id": list_id,
            "task": task,
        })
        return
    print(f"Task completed in mailbox: {cfg.mailbox_user_id}")
    print(f"List id: {list_id}")
    print(f"Task id: {task.get('id') or task_id}")
    print(f"Status: {task.get('status') or 'completed'}")


def cmd_tasks_delete(list_id: str, task_id: str, dry_run: bool, as_json: bool = False) -> None:
    """Delete an existing Microsoft To Do task."""
    cfg = load_triage_app_only_config()
    if dry_run:
        if as_json:
            _emit_json({
                "ok": True,
                "dry_run": True,
                "action": "tasks-delete",
                "mailbox": cfg.mailbox_user_id,
                "list_id": list_id,
                "task_id": task_id,
            })
            return
        print("DRY RUN (task not deleted)")
        print(f"Mailbox: {cfg.mailbox_user_id}")
        print(f"List id: {list_id}")
        print(f"Task id: {task_id}")
        return

    client = _app_only_client("triage")
    client.delete_task(list_id=list_id, task_id=task_id)
    if as_json:
        _emit_json({
            "ok": True,
            "dry_run": False,
            "action": "tasks-delete",
            "mailbox": cfg.mailbox_user_id,
            "list_id": list_id,
            "task_id": task_id,
        })
        return
    print(f"Task deleted from mailbox: {cfg.mailbox_user_id}")
    print(f"List id: {list_id}")
    print(f"Task id: {task_id}")


def main() -> None:
    parser = argparse.ArgumentParser(description="Exchange Online Email Assistant (app-only)")
    sub = parser.add_subparsers(dest="cmd", required=True)
    sub.add_parser("run", help="Fetch + classify + summarize + draft suggestions")
    p_github_run = sub.add_parser("github-run", help="Run triage on the Github Notifications source folder")
    p_github_run.add_argument("--json", action="store_true", help="Emit JSON output")
    p_github_digest = sub.add_parser("github-digest", help="Create a GitHub-only digest from the latest run")
    p_github_digest.add_argument("--json", action="store_true", help="Emit JSON output")
    p_github_move = sub.add_parser(
        "github-move",
        help="Move GitHub notifications into Priority/Deferred/Low subfolders",
    )
    p_github_move.add_argument("--json", action="store_true", help="Emit JSON output")
    p_create_drafts = sub.add_parser("create-drafts", help="Create Graph drafts from latest suggestions")
    p_create_drafts.add_argument("--json", action="store_true", help="Emit JSON output")

    p_send = sub.add_parser("send-mail", help="Send a new outbound email from the shared mailbox (gated by ALLOW_SEND)")
    p_send.add_argument("--to", required=True, help="Comma-separated recipient list")
    p_send.add_argument("--subject", required=True, help="Email subject")
    p_send.add_argument("--body", default="", help="Plain-text body")
    p_send.add_argument("--body-file", default=None, help="Path to a plain-text body file")
    p_send.add_argument("--dry-run", action="store_true", help="Print the email without sending")
    p_send.add_argument("--json", action="store_true", help="Emit JSON output")

    p_draft = sub.add_parser("draft-mail", help="Create a new outbound draft email in shared mailbox Drafts")
    p_draft.add_argument("--to", required=True, help="Comma-separated recipient list")
    p_draft.add_argument("--subject", required=True, help="Email subject")
    p_draft.add_argument("--body", default="", help="Plain-text body")
    p_draft.add_argument("--body-file", default=None, help="Path to a plain-text body file")
    p_draft.add_argument("--json", action="store_true", help="Emit JSON output")

    p_reply_draft = sub.add_parser(
        "reply-draft",
        help="Create a reply draft for a message id or newest message in a conversation",
    )
    p_reply_draft.add_argument("--message-id", default=None, help="Graph source message id")
    p_reply_draft.add_argument("--conversation-id", default=None, help="Graph conversation id")
    p_reply_draft.add_argument("--body", default="", help="Plain-text reply body to prepend")
    p_reply_draft.add_argument("--body-file", default=None, help="Path to a plain-text reply body file")
    p_reply_draft.add_argument("--dry-run", action="store_true", help="Print the reply draft without creating it")
    p_reply_draft.add_argument("--json", action="store_true", help="Emit JSON output")

    p_mail_find = sub.add_parser("mail-find", help="Search mailbox messages by free-text query")
    p_mail_find.add_argument("--query", required=True, help="Free-text Graph search query")
    p_mail_find.add_argument("--top", type=int, default=10, help="Maximum messages to return")
    p_mail_find.add_argument(
        "--from",
        dest="from_address",
        default=None,
        help="Filter by exact sender email",
    )
    p_mail_find.add_argument(
        "--folder",
        default=None,
        help="Restrict search to a folder path, e.g. Inbox or Github Notifications",
    )
    p_mail_find.add_argument(
        "--days",
        type=int,
        default=None,
        help="Restrict to messages received in the last N days",
    )
    p_mail_find.add_argument("--json", action="store_true", help="Emit JSON output")

    p_mail_get = sub.add_parser("mail-get", help="Fetch a mailbox message by exact Graph id")
    p_mail_get.add_argument("--message-id", required=True, help="Graph message id")
    p_mail_get.add_argument("--json", action="store_true", help="Emit JSON output")

    p_mail_flag = sub.add_parser("mail-flag", help="Flag a mailbox message")
    p_mail_flag.add_argument("--message-id", required=True, help="Graph message id")
    p_mail_flag.add_argument("--dry-run", action="store_true", help="Print the flagging action without applying it")
    p_mail_flag.add_argument("--json", action="store_true", help="Emit JSON output")

    p_mail_unflag = sub.add_parser("mail-unflag", help="Remove a mailbox message flag")
    p_mail_unflag.add_argument("--message-id", required=True, help="Graph message id")
    p_mail_unflag.add_argument("--dry-run", action="store_true", help="Print the unflag action without applying it")
    p_mail_unflag.add_argument("--json", action="store_true", help="Emit JSON output")

    p_mail_complete = sub.add_parser(
        "mail-complete-flag",
        help="Mark a mailbox message flag as complete",
    )
    p_mail_complete.add_argument("--message-id", required=True, help="Graph message id")
    p_mail_complete.add_argument(
        "--dry-run",
        action="store_true",
        help="Print the completion action without applying it",
    )
    p_mail_complete.add_argument("--json", action="store_true", help="Emit JSON output")

    p_thread_get = sub.add_parser("thread-get", help="Fetch messages in a mailbox conversation/thread")
    p_thread_get.add_argument("--conversation-id", required=True, help="Graph conversation id")
    p_thread_get.add_argument("--top", type=int, default=50, help="Maximum thread messages to return")
    p_thread_get.add_argument("--json", action="store_true", help="Emit JSON output")

    p_app_read = sub.add_parser("app-test-read", help="Test app-only read access against a configured mailbox")
    p_app_read.add_argument("--which", choices=["triage", "shared"], required=True, help="Which app-only config to use")
    p_app_read.add_argument("--folder", default="Inbox", help="Folder path to read (default: Inbox)")
    p_app_read.add_argument("--top", type=int, default=5, help="How many messages to list")
    p_app_read.add_argument("--json", action="store_true", help="Emit JSON output")

    p_app_draft = sub.add_parser(
        "app-test-draft",
        help="Test app-only draft creation against a configured mailbox",
    )
    p_app_draft.add_argument(
        "--which",
        choices=["triage", "shared"],
        required=True,
        help="Which app-only config to use",
    )
    p_app_draft.add_argument("--to", required=True, help="Comma-separated recipient list")
    p_app_draft.add_argument("--subject", required=True, help="Email subject")
    p_app_draft.add_argument("--body", default="", help="Plain-text body")
    p_app_draft.add_argument("--body-file", default=None, help="Path to a plain-text body file")
    p_app_draft.add_argument("--json", action="store_true", help="Emit JSON output")

    p_app_send = sub.add_parser(
        "app-test-send",
        help="Test app-only send against a configured mailbox",
    )
    p_app_send.add_argument(
        "--which",
        choices=["triage", "shared"],
        required=True,
        help="Which app-only config to use",
    )
    p_app_send.add_argument("--to", required=True, help="Comma-separated recipient list")
    p_app_send.add_argument("--subject", required=True, help="Email subject")
    p_app_send.add_argument("--body", default="", help="Plain-text body")
    p_app_send.add_argument("--body-file", default=None, help="Path to a plain-text body file")
    p_app_send.add_argument("--dry-run", action="store_true", help="Print the email without sending")
    p_app_send.add_argument("--json", action="store_true", help="Emit JSON output")

    p_calendar_test = sub.add_parser(
        "calendar-test-read",
        help="Test app-only calendar read access using the triage app",
    )
    p_calendar_test.add_argument("--days", type=int, default=7, help="How many days ahead to query")
    p_calendar_test.add_argument("--top", type=int, default=10, help="Maximum events to print")
    p_calendar_test.add_argument("--json", action="store_true", help="Emit JSON output")

    p_calendar_list = sub.add_parser(
        "calendar-list",
        help="List upcoming events from the triage mailbox calendar",
    )
    p_calendar_list.add_argument("--days", type=int, default=7, help="How many days ahead to query")
    p_calendar_list.add_argument("--top", type=int, default=20, help="Maximum events to print")
    p_calendar_list.add_argument("--json", action="store_true", help="Emit JSON output")

    p_calendar_today = sub.add_parser(
        "calendar-today",
        help="List today's events from the triage mailbox calendar",
    )
    p_calendar_today.add_argument("--top", type=int, default=20, help="Maximum events to print")
    p_calendar_today.add_argument("--json", action="store_true", help="Emit JSON output")

    p_calendar_add = sub.add_parser(
        "calendar-add",
        help="Create a calendar event in the triage mailbox",
    )
    p_calendar_add.add_argument("--subject", required=True, help="Event subject")
    p_calendar_add.add_argument("--start", required=True, help="ISO start datetime with timezone offset")
    p_calendar_add.add_argument("--end", required=True, help="ISO end datetime with timezone offset")
    p_calendar_add.add_argument("--body", default="", help="Optional plain-text body")
    p_calendar_add.add_argument("--location", default=None, help="Optional location")
    p_calendar_add.add_argument("--all-day", action="store_true", help="Create as an all-day event")
    p_calendar_add.add_argument("--dry-run", action="store_true", help="Print the event without creating it")
    p_calendar_add.add_argument("--json", action="store_true", help="Emit JSON output")

    p_calendar_update = sub.add_parser(
        "calendar-update",
        help="Update an existing calendar event in the triage mailbox",
    )
    p_calendar_update.add_argument("--event-id", required=True, help="Existing Graph calendar event id")
    p_calendar_update.add_argument("--subject", default=None, help="New subject")
    p_calendar_update.add_argument("--start", default=None, help="New ISO start datetime with timezone offset")
    p_calendar_update.add_argument("--end", default=None, help="New ISO end datetime with timezone offset")
    p_calendar_update.add_argument("--body", default=None, help="New plain-text body")
    p_calendar_update.add_argument("--location", default=None, help="New location")
    p_calendar_update.add_argument(
        "--all-day",
        choices=["true", "false"],
        default=None,
        help="Set all-day flag explicitly",
    )
    p_calendar_update.add_argument("--dry-run", action="store_true", help="Print the update without applying it")
    p_calendar_update.add_argument("--json", action="store_true", help="Emit JSON output")

    p_calendar_delete = sub.add_parser(
        "calendar-delete",
        help="Delete an existing calendar event from the triage mailbox",
    )
    p_calendar_delete.add_argument("--event-id", required=True, help="Existing Graph calendar event id")
    p_calendar_delete.add_argument("--dry-run", action="store_true", help="Print the deletion without applying it")
    p_calendar_delete.add_argument("--json", action="store_true", help="Emit JSON output")

    p_calendar_find = sub.add_parser(
        "calendar-find",
        help="Find upcoming calendar events by subject text",
    )
    p_calendar_find.add_argument("--query", required=True, help="Case-insensitive subject substring to search for")
    p_calendar_find.add_argument("--days", type=int, default=30, help="How many days ahead to search")
    p_calendar_find.add_argument("--top", type=int, default=10, help="Maximum matches to print")
    p_calendar_find.add_argument("--json", action="store_true", help="Emit JSON output")

    p_contacts_test = sub.add_parser(
        "contacts-test-read",
        help="Test app-only contact read access using the triage app",
    )
    p_contacts_test.add_argument("--top", type=int, default=20, help="Maximum contacts to print")
    p_contacts_test.add_argument("--json", action="store_true", help="Emit JSON output")

    p_contacts_find = sub.add_parser(
        "contacts-find",
        help="Find contacts by name or email substring",
    )
    p_contacts_find.add_argument("--query", required=True, help="Case-insensitive name/email substring")
    p_contacts_find.add_argument("--top", type=int, default=10, help="Maximum matches to print")
    p_contacts_find.add_argument("--json", action="store_true", help="Emit JSON output")

    p_contact_get = sub.add_parser(
        "contact-get",
        help="Fetch a contact by exact Graph contact id",
    )
    p_contact_get.add_argument("--contact-id", required=True, help="Existing Graph contact id")
    p_contact_get.add_argument("--json", action="store_true", help="Emit JSON output")

    p_contacts_add = sub.add_parser(
        "contacts-add",
        help="Create a contact in the triage mailbox",
    )
    p_contacts_add.add_argument("--name", required=True, help="Display name")
    p_contacts_add.add_argument("--email", default=None, help="Primary email address")
    p_contacts_add.add_argument("--mobile", default=None, help="Mobile phone")
    p_contacts_add.add_argument("--company", default=None, help="Company name")
    p_contacts_add.add_argument("--dry-run", action="store_true", help="Print the contact without creating it")
    p_contacts_add.add_argument("--json", action="store_true", help="Emit JSON output")

    p_contacts_update = sub.add_parser(
        "contacts-update",
        help="Update an existing contact in the triage mailbox",
    )
    p_contacts_update.add_argument("--contact-id", required=True, help="Existing Graph contact id")
    p_contacts_update.add_argument("--name", default=None, help="New display name")
    p_contacts_update.add_argument("--email", default=None, help="New primary email address")
    p_contacts_update.add_argument("--mobile", default=None, help="New mobile phone")
    p_contacts_update.add_argument("--company", default=None, help="New company name")
    p_contacts_update.add_argument("--dry-run", action="store_true", help="Print the update without applying it")
    p_contacts_update.add_argument("--json", action="store_true", help="Emit JSON output")

    p_contacts_delete = sub.add_parser(
        "contacts-delete",
        help="Delete an existing contact from the triage mailbox",
    )
    p_contacts_delete.add_argument("--contact-id", required=True, help="Existing Graph contact id")
    p_contacts_delete.add_argument("--dry-run", action="store_true", help="Print the deletion without applying it")
    p_contacts_delete.add_argument("--json", action="store_true", help="Emit JSON output")

    p_tasks_lists = sub.add_parser(
        "tasks-lists",
        help="List Microsoft To Do task lists",
    )
    p_tasks_lists.add_argument("--top", type=int, default=20, help="Maximum task lists to print")
    p_tasks_lists.add_argument("--json", action="store_true", help="Emit JSON output")

    p_tasks_list = sub.add_parser(
        "tasks-list",
        help="List tasks from a Microsoft To Do task list",
    )
    p_tasks_list.add_argument("--list-id", required=True, help="Microsoft To Do task list id")
    p_tasks_list.add_argument("--top", type=int, default=20, help="Maximum tasks to print")
    p_tasks_list.add_argument("--json", action="store_true", help="Emit JSON output")

    p_tasks_test = sub.add_parser(
        "tasks-test-read",
        help="Test app-only To Do read access using the triage app",
    )
    p_tasks_test.add_argument("--top", type=int, default=10, help="Maximum tasks to print from the first list")
    p_tasks_test.add_argument("--json", action="store_true", help="Emit JSON output")

    p_tasks_find = sub.add_parser(
        "tasks-find",
        help="Find tasks by title substring in a specific list",
    )
    p_tasks_find.add_argument("--list-id", required=True, help="Microsoft To Do task list id")
    p_tasks_find.add_argument("--query", required=True, help="Case-insensitive task title substring")
    p_tasks_find.add_argument("--top", type=int, default=10, help="Maximum matches to print")
    p_tasks_find.add_argument("--json", action="store_true", help="Emit JSON output")

    p_task_get = sub.add_parser(
        "task-get",
        help="Fetch a Microsoft To Do task by exact id",
    )
    p_task_get.add_argument("--list-id", required=True, help="Microsoft To Do task list id")
    p_task_get.add_argument("--task-id", required=True, help="Microsoft To Do task id")
    p_task_get.add_argument("--json", action="store_true", help="Emit JSON output")

    p_task_get_raw = sub.add_parser(
        "task-get-raw",
        help="Fetch a Microsoft To Do task by exact id with raw debug metadata",
    )
    p_task_get_raw.add_argument("--list-id", required=True, help="Microsoft To Do task list id")
    p_task_get_raw.add_argument("--task-id", required=True, help="Microsoft To Do task id")

    p_tasks_add = sub.add_parser(
        "tasks-add",
        help="Create a task in a Microsoft To Do task list",
    )
    p_tasks_add.add_argument("--list-id", required=True, help="Microsoft To Do task list id")
    p_tasks_add.add_argument("--title", required=True, help="Task title")
    p_tasks_add.add_argument("--body", default="", help="Optional plain-text body")
    p_tasks_add.add_argument("--due-date", default=None, help="Optional due date in YYYY-MM-DD format")
    p_tasks_add.add_argument("--dry-run", action="store_true", help="Print the task without creating it")
    p_tasks_add.add_argument("--json", action="store_true", help="Emit JSON output")

    p_tasks_update = sub.add_parser(
        "tasks-update",
        help="Update an existing Microsoft To Do task",
    )
    p_tasks_update.add_argument("--list-id", required=True, help="Microsoft To Do task list id")
    p_tasks_update.add_argument("--task-id", required=True, help="Microsoft To Do task id")
    p_tasks_update.add_argument("--title", default=None, help="New task title")
    p_tasks_update.add_argument("--body", default=None, help="New plain-text body")
    p_tasks_update.add_argument("--due-date", default=None, help="New due date in YYYY-MM-DD format")
    p_tasks_update.add_argument("--dry-run", action="store_true", help="Print the update without applying it")
    p_tasks_update.add_argument("--json", action="store_true", help="Emit JSON output")

    p_tasks_complete = sub.add_parser(
        "tasks-complete",
        help="Mark an existing Microsoft To Do task as completed",
    )
    p_tasks_complete.add_argument("--list-id", required=True, help="Microsoft To Do task list id")
    p_tasks_complete.add_argument("--task-id", required=True, help="Microsoft To Do task id")
    p_tasks_complete.add_argument("--dry-run", action="store_true", help="Print the completion without applying it")
    p_tasks_complete.add_argument("--json", action="store_true", help="Emit JSON output")

    p_tasks_delete = sub.add_parser(
        "tasks-delete",
        help="Delete an existing Microsoft To Do task",
    )
    p_tasks_delete.add_argument("--list-id", required=True, help="Microsoft To Do task list id")
    p_tasks_delete.add_argument("--task-id", required=True, help="Microsoft To Do task id")
    p_tasks_delete.add_argument("--dry-run", action="store_true", help="Print the deletion without applying it")
    p_tasks_delete.add_argument("--json", action="store_true", help="Emit JSON output")

    args = parser.parse_args()
    json_mode = bool(getattr(args, "json", False))
    try:
        if args.cmd == "run":
            cmd_run()
        elif args.cmd == "github-run":
            cmd_github_run(args.json)
        elif args.cmd == "github-digest":
            cmd_github_digest(args.json)
        elif args.cmd == "github-move":
            cmd_github_move(args.json)
        elif args.cmd == "create-drafts":
            cmd_create_drafts(args.json)
        elif args.cmd == "send-mail":
            cmd_send_mail(args.to, args.subject, args.body, args.body_file, args.dry_run, args.json)
        elif args.cmd == "draft-mail":
            cmd_draft_mail(args.to, args.subject, args.body, args.body_file, args.json)
        elif args.cmd == "reply-draft":
            cmd_reply_draft(
                args.message_id,
                args.conversation_id,
                args.body,
                args.body_file,
                args.dry_run,
                args.json,
            )
        elif args.cmd == "mail-find":
            cmd_mail_find(args.query, args.top, args.from_address, args.folder, args.days, args.json)
        elif args.cmd == "mail-get":
            cmd_mail_get(args.message_id, args.json)
        elif args.cmd == "mail-flag":
            cmd_mail_flag(args.message_id, args.dry_run, args.json)
        elif args.cmd == "mail-unflag":
            cmd_mail_unflag(args.message_id, args.dry_run, args.json)
        elif args.cmd == "mail-complete-flag":
            cmd_mail_complete_flag(args.message_id, args.dry_run, args.json)
        elif args.cmd == "thread-get":
            cmd_thread_get(args.conversation_id, args.top, args.json)
        elif args.cmd == "app-test-read":
            cmd_app_test_read(args.which, args.folder, args.top, args.json)
        elif args.cmd == "app-test-draft":
            cmd_app_test_draft(args.which, args.to, args.subject, args.body, args.body_file, args.json)
        elif args.cmd == "app-test-send":
            cmd_app_test_send(args.which, args.to, args.subject, args.body, args.body_file, args.dry_run, args.json)
        elif args.cmd == "calendar-test-read":
            cmd_calendar_test_read(args.days, args.top, args.json)
        elif args.cmd == "calendar-list":
            cmd_calendar_list(args.days, args.top, args.json)
        elif args.cmd == "calendar-today":
            cmd_calendar_today(args.top, args.json)
        elif args.cmd == "calendar-add":
            cmd_calendar_add(
                args.subject,
                args.start,
                args.end,
                args.body,
                args.location,
                args.all_day,
                args.dry_run,
                args.json,
            )
        elif args.cmd == "calendar-update":
            parsed_all_day = None if args.all_day is None else args.all_day == "true"
            cmd_calendar_update(
                args.event_id,
                args.subject,
                args.start,
                args.end,
                args.body,
                args.location,
                parsed_all_day,
                args.dry_run,
                args.json,
            )
        elif args.cmd == "calendar-delete":
            cmd_calendar_delete(args.event_id, args.dry_run, args.json)
        elif args.cmd == "calendar-find":
            cmd_calendar_find(args.query, args.days, args.top, args.json)
        elif args.cmd == "contacts-test-read":
            cmd_contacts_test_read(args.top, args.json)
        elif args.cmd == "contacts-find":
            cmd_contacts_find(args.query, args.top, args.json)
        elif args.cmd == "contact-get":
            cmd_contact_get(args.contact_id, args.json)
        elif args.cmd == "contacts-add":
            cmd_contacts_add(args.name, args.email, args.mobile, args.company, args.dry_run, args.json)
        elif args.cmd == "contacts-update":
            cmd_contacts_update(
                args.contact_id,
                args.name,
                args.email,
                args.mobile,
                args.company,
                args.dry_run,
                args.json,
            )
        elif args.cmd == "contacts-delete":
            cmd_contacts_delete(args.contact_id, args.dry_run, args.json)
        elif args.cmd == "tasks-lists":
            cmd_tasks_lists(args.top, args.json)
        elif args.cmd == "tasks-list":
            cmd_tasks_list(args.list_id, args.top, args.json)
        elif args.cmd == "tasks-test-read":
            cmd_tasks_test_read(args.top, args.json)
        elif args.cmd == "tasks-find":
            cmd_tasks_find(args.list_id, args.query, args.top, args.json)
        elif args.cmd == "task-get":
            cmd_task_get(args.list_id, args.task_id, raw=False, as_json=args.json)
        elif args.cmd == "task-get-raw":
            cmd_task_get(args.list_id, args.task_id, raw=True)
        elif args.cmd == "tasks-add":
            cmd_tasks_add(args.list_id, args.title, args.body, args.due_date, args.dry_run, args.json)
        elif args.cmd == "tasks-update":
            cmd_tasks_update(args.list_id, args.task_id, args.title, args.body, args.due_date, args.dry_run, args.json)
        elif args.cmd == "tasks-complete":
            cmd_tasks_complete(args.list_id, args.task_id, args.dry_run, args.json)
        elif args.cmd == "tasks-delete":
            cmd_tasks_delete(args.list_id, args.task_id, args.dry_run, args.json)
    except Exception as exc:
        if json_mode:
            _emit_error_json(exc, command=args.cmd)
            raise SystemExit(1) from None
        raise


if __name__ == "__main__":
    main()

from knowledge_assistant import reminder_ui
from datetime import date

import requests
import streamlit as st
from pyvis.network import Network

from knowledge_assistant.config import Settings
from knowledge_assistant.services.extraction import load_ontology


@st.cache_resource
def app_settings():
    return Settings()


def api(method: str, path: str, **kwargs):
    s = app_settings()
    api_host = "127.0.0.1" if s.api_host in {"0.0.0.0", "::"} else s.api_host
    kwargs.setdefault("timeout", s.api_request_timeout_seconds)
    if st.session_state.get("token"):
        kwargs["headers"] = {"Authorization": "Bearer " + st.session_state.token}
    try:
        response = requests.request(method, f"http://{api_host}:{s.api_port}{path}", **kwargs)
    except requests.ConnectionError as exc:
        raise RuntimeError(
            f"Cannot reach FastAPI at http://{api_host}:{s.api_port}. Start both services with "
            "`PYTHONPATH=src python scripts/run_local.py`."
        ) from exc
    except requests.Timeout as exc:
        raise RuntimeError(
            f"The API request exceeded API_REQUEST_TIMEOUT_SECONDS={s.api_request_timeout_seconds}. "
            "It may still have completed; check document or memory status before retrying."
        ) from exc
    if response.status_code == 401 and st.session_state.get("token"):
        st.session_state.clear()
        st.rerun()
    if response.status_code >= 400:
        if path.startswith("/auth/"):
            detail = response.json().get("detail")
            raise RuntimeError(detail if isinstance(detail, str) else "Check your username and password length.")
        raise RuntimeError(f"API HTTP {response.status_code}: {response.text}")
    return None if response.status_code == 204 else response.json()


def documents():
    return api("GET", "/documents")


def chat_page():
    st.header("Chat")
    if st.button("New conversation"):
        st.session_state.pop("thread_id", None)
        st.session_state.pop("chat_messages", None)
        if "thread" in st.query_params:
            del st.query_params["thread"]
        st.rerun()
    messages = st.session_state.setdefault("chat_messages", [])
    if not st.session_state.get("thread_id"):
        saved_thread_id = st.query_params.get("thread")
        if saved_thread_id:
            try:
                saved = api("GET", f"/chat/{saved_thread_id}")
                st.session_state.thread_id = saved["thread_id"]
                messages.extend(saved["messages"])
            except Exception as exc:
                st.error(f"Could not restore this conversation: {exc}")
                if "thread" in st.query_params:
                    del st.query_params["thread"]
    try:
        docs = documents()
    except Exception as exc:
        st.error(str(exc))
        return
    with st.expander("Optional search filters"):
        types = sorted({doc["doc_type"] for doc in docs})
        tags = sorted({tag for doc in docs for tag in doc.get("metadata", {}).get("tags", [])})
        doc_types = st.multiselect("Document types", types)
        selected_tags = st.multiselect("Tags (any selected tag)", tags)
        selected_docs = st.multiselect("Documents", [doc["id"] for doc in docs],
            format_func=lambda value: next((d["title"] for d in docs if d["id"] == value), value))
        use_dates = st.checkbox("Filter by document date")
        date_from = date_to = None
        if use_dates:
            span = st.date_input("Date range", value=())
            if len(span) == 2:
                date_from, date_to = span
            elif len(span) == 1:
                date_from = span[0]
    with st.form("question"):
        question = st.text_area("Ask a question about your documents")
        submitted = st.form_submit_button("Ask")
    if submitted:
        if not question.strip():
            st.error("Enter a question.")
            return
        body = {"query": question, "filters": {"doc_types": doc_types, "tags": selected_tags,
            "document_ids": selected_docs,
            "date_from": date_from.isoformat() if date_from else None,
            "date_to": date_to.isoformat() if date_to else None}}
        if st.session_state.get("thread_id"):
            body["thread_id"] = st.session_state.thread_id
        try:
            result = api("POST", "/chat", json=body)
            st.session_state.thread_id = result["thread_id"]
            st.query_params["thread"] = result["thread_id"]
            messages.extend([
                {"role": "user", "content": question},
                {"role": "assistant", "content": result["answer"],
                 "citations": result["citations"],
                 "insufficient_context": result["insufficient_context"],
                 "critique_trace": result["critique_trace"]},
            ])
        except Exception as exc:
            st.error(str(exc))
    for message in messages:
        with st.chat_message(message["role"]):
            st.markdown(message["content"])
            if message["role"] == "assistant":
                if message.get("insufficient_context"):
                    if message.get("citations"):
                        st.info("The sources support a partial answer. Some details may be missing.")
                    else:
                        st.warning("No source passages were cited for this answer.")
                for number, citation in enumerate(message.get("citations", []), 1):
                    label = citation.get("page") or citation.get("heading") or citation["original_filename"]
                    with st.expander(f"[{number}] {citation['title']} · {label}"):
                        st.write(citation["text"])
                with st.expander("Critique trace"):
                    st.json(message.get("critique_trace", []))


def scan_preview(doc_id):
    @st.fragment(run_every=5)
    def preview():
        try:
            data = st.session_state.get("scan_preview_"+doc_id) or api("GET", "/reminders")
        except RuntimeError:
            st.caption("Check the Reminders tab for task updates.")
            return
        pending = next((x for x in data["scans"] if x["id"] == doc_id), None)
        if pending:
            if pending["reminder_scan"] == "failed":
                st.warning("Reminder scan failed. Retry in Reminders.")
            else:
                st.caption("Looking for tasks and progress updates…")
            return
        matches = [t for t in data["tasks"] if any(h.get("document") == doc_id for h in t["history"])]
        st.session_state["scan_preview_"+doc_id] = {"scans": [], "tasks": matches}
        if matches:
            st.write(f"{len(matches)} task updates · Review in Reminders before scheduling")
            for task in matches:
                st.text(f'{reminder_ui.LABELS[task["status"]]} · {task["title"]} · {task["due"] or "No deadline"}')
        else:
            st.caption("No task changes found.")
    preview()


def show_ingestion(result):
    if not result["duplicate"] and result["doc_type"].strip().casefold() in {"notes", "note", "journal", "diary"}:
        scan_preview(result["id"])
    if result["duplicate"]:
        st.info("Already stored. Use Re-sync on the existing document to assign a narrator.")
    elif result["graph_sync_status"] == "failed":
        st.error(result["graph_sync_error"])
    elif result["graph_sync_status"] == "pending":
        st.success(f"{result['title']} was stored; graph extraction is queued.")
    else:
        st.success(f"{result['title']} synced")
        st.json(result["extraction_stats"])


def voice_note(narrator):
    st.caption("Transcribe sends audio to Groq Whisper. Memora saves only the text you approve.")
    mode = st.radio("Audio source", ["Record", "Upload"], horizontal=True)
    if mode == "Record":
        audio = st.audio_input("Record your note")
    else:
        audio = st.file_uploader("Choose audio", type=["wav", "mp3", "m4a", "ogg", "flac", "webm", "mp4", "mpeg", "mpga"])
        if audio:
            st.audio(audio)
    st.caption(f"Upload limit {app_settings().max_upload_bytes / 1048576:g} MiB")
    if st.button("Transcribe", disabled=not audio):
        try:
            with st.spinner("Transcribing audio…"):
                result = api("POST", "/voice/transcribe", files={"file": (audio.name, audio.getvalue(), audio.type)})
            st.session_state.voice_draft = result["text"]
        except RuntimeError as exc:
            st.error(str(exc))
    if "voice_draft" not in st.session_state:
        return
    with st.form("voice-note"):
        title = st.text_input("Note title", value="Voice note")
        text = st.text_area("Review and edit transcript", key="voice_draft", height=220)
        tags = st.text_input("Tags, comma separated", key="voice-tags")
        doc_date = st.date_input("Document date", value=None, key="voice-date")
        save = st.form_submit_button("Save voice note", type="primary")
        discard = st.form_submit_button("Discard transcript")
    if discard:
        del st.session_state.voice_draft
        st.rerun()
    if save:
        if not text.strip():
            st.error("Enter some text before saving.")
            return
        try:
            result = api("POST", "/documents/text", json={
                "text": text.strip(), "title": title.strip() or "Voice note", "doc_type": "notes",
                "narrator": narrator.strip() or None,
                "tags": ["voice", *[t.strip() for t in tags.split(",") if t.strip()]],
                "document_date": doc_date.isoformat() if doc_date else None})
            show_ingestion(result)
            del st.session_state.voice_draft
        except RuntimeError as exc:
            st.error(str(exc))


def documents_page():
    st.header("Documents")
    if st.button("Refresh document status"):
        st.rerun()
    st.caption("For notes, an omitted date defaults to today when extraction finds a clearly current fact. Historical fact dates are kept separate.")
    narrator = st.text_input("Narrator for new documents (optional)",
        placeholder=user.get("display_name") or user["username"],
        help="Leave blank to use a self-introduction or your preferred name.")
    upload_tab, text_tab, voice_tab = st.tabs(["Upload file", "Type or paste text", "Voice note"])
    with voice_tab:
        voice_note(narrator)
    with upload_tab:
        with st.form("upload"):
            file = st.file_uploader("Markdown, text, or PDF", type=["md", "txt", "pdf"])
            title = st.text_input("Title")
            doc_type = st.text_input("Document type", "notes")
            tags = st.text_input("Tags, comma separated")
            doc_date = st.date_input("Document date", value=None, key="upload-date")
            submitted = st.form_submit_button("Ingest file")
        if submitted:
            if file is None:
                st.error("Choose a file to ingest.")
            else:
                try:
                    result = api("POST", "/documents", files={"file": (file.name, file.getvalue(), file.type)}, data={
                        "narrator": narrator.strip() or None, "title": title or None, "doc_type": doc_type,
                        "tags": [tag.strip() for tag in tags.split(",") if tag.strip()],
                        "document_date": doc_date.isoformat() if doc_date else None})
                    show_ingestion(result)
                except Exception as exc:
                    st.error(str(exc))
    with text_tab:
        with st.form("typed-text"):
            text_title = st.text_input("Title", key="typed-title")
            text_body = st.text_area("Document text", height=240, placeholder="Type or paste text to add to your knowledge store...")
            text_doc_type = st.text_input("Document type", "notes", key="typed-doc-type")
            text_tags = st.text_input("Tags, comma separated", key="typed-tags")
            text_date = st.date_input("Document date", value=None, key="typed-date")
            text_submitted = st.form_submit_button("Ingest text")
        if text_submitted:
            if not text_body.strip():
                st.error("Enter some text to ingest.")
            else:
                try:
                    result = api("POST", "/documents/text", json={
                        "narrator": narrator.strip() or None, "text": text_body, "title": text_title or "Typed text", "doc_type": text_doc_type,
                        "tags": [tag.strip() for tag in text_tags.split(",") if tag.strip()],
                        "document_date": text_date.isoformat() if text_date else None})
                    show_ingestion(result)
                except Exception as exc:
                    st.error(str(exc))
    try:
        stored_documents = documents()
    except Exception as exc:
        st.error(str(exc))
        return
    for doc in stored_documents:
        with st.container(border=True):
            a, b, c, d = st.columns([4, 2, 1, 1])
            a.write(f"**{doc['title']}** · {doc['original_filename']}")
            b.write(doc["graph_sync_status"])
            if doc["graph_sync_status"] == "failed" and doc.get("graph_sync_error"):
                st.error(doc["graph_sync_error"])
            metadata = doc.get("metadata") or {}
            existing = None if metadata.get("narrator_fallback") else metadata.get("narrator")
            name = a.text_input("Narrator", value=existing or "", disabled=bool(existing), placeholder=metadata.get("narrator") or user["username"],
                                key=f"speaker-{doc['id']}")
            stats = metadata.get("graph_extraction", {})
            if stats.get("memory_failed"):
                st.warning("Graph saved. Memory consolidation failed. Re-sync to retry.")
            if stats:
                with st.expander("Extraction and memory counts"):
                    st.json(stats)
            if c.button("Re-sync", key=f"retry-{doc['id']}"):
                try:
                    api("POST", f"/documents/{doc['id']}/retry-sync",
                        json={"narrator": name.strip() or None})
                    st.info("Graph sync queued.")
                    st.rerun()
                except Exception as exc:
                    st.error(str(exc))
            if d.button("Delete", help="Tracked tasks and Google events remain separate. Manage them in Reminders.", key=f"delete-{doc['id']}"):
                try:
                    api("DELETE", f"/documents/{doc['id']}"); st.rerun()
                except Exception as exc:
                    st.error(str(exc))


def graph_page():
    st.header("Graph")
    docs = documents()
    ontology = api("GET", "/ontology")
    left, right = st.columns(2)
    entity_type = left.selectbox("Entity type", ["All", *ontology["entity_types"]])
    doc_names = {"All documents": None, **{f"{d['title']} ({d['id'][:8]})": d["id"] for d in docs}}
    doc_name = right.selectbox("Document", list(doc_names))
    params = {}
    if entity_type != "All": params["entity_type"] = entity_type
    if doc_names[doc_name]: params["document_id"] = doc_names[doc_name]
    try:
        graph = api("GET", "/graph", params=params)
        nodes = {node["id"]: node for node in graph["nodes"]}
        network = Network(height="600px", width="100%", directed=True)
        network.repulsion(
            node_distance=280,
            central_gravity=0.08,
            spring_length=260,
            spring_strength=0.04,
            damping=0.09,
        )
        name_types: dict[str, set[str]] = {}
        for node in graph["nodes"]:
            name_types.setdefault(node["name"].casefold(), set()).add(node["type"])
        for node in graph["nodes"]:
            label = node["name"]
            if len(name_types[node["name"].casefold()]) > 1:
                label = f"{label} ({node['type']})"
            network.add_node(node["id"], label=label, title=node["type"], size=24,
                             font={"size": 18})
        edge_counts: dict[tuple[str, str], int] = {}
        for edge in graph["edges"]:
            if edge["source"] in nodes and edge["target"] in nodes:
                props = edge.get("properties", {})
                label = edge["type"]
                evidence_count = props.get("evidence_count", 1)
                if evidence_count > 1:
                    label += f" ({evidence_count} evidence)"
                if props.get("valid_from") or props.get("valid_to"):
                    status = props.get("temporal_status", "current")
                    temporal_label = {"future": "planned", "historical": "ended", "uncertain": "needs review"}.get(status, "current")
                    label += f" {props.get('valid_from') or '…'} → {props.get('valid_to') or temporal_label}"
                quotes = props.get("quotes") or ([props["quote"]] if props.get("quote") else [])
                pair = (edge["source"], edge["target"])
                parallel_index = edge_counts.get(pair, 0)
                edge_counts[pair] = parallel_index + 1
                curve = "curvedCW" if parallel_index % 2 == 0 else "curvedCCW"
                roundness = 0.18 + 0.12 * (parallel_index // 2)
                network.add_edge(
                    edge["source"], edge["target"], label=label,
                    title="\n\n".join(quotes), arrows="to",
                    smooth={"type": curve, "roundness": roundness},
                    font={"align": "middle", "size": 14, "background": "white",
                          "strokeWidth": 4, "strokeColor": "white"},
                )
        st.iframe(network.generate_html(), height=620)
        st.caption(f"{len(nodes)} nodes · {len(graph['edges'])} edges")
        if nodes:
            selected = st.selectbox("Inspect entity", list(nodes), format_func=lambda value: nodes[value]["name"])
            for source in nodes[selected]["sources"]:
                with st.expander(f"{source['title']} · {source.get('heading') or source['original_filename']}"):
                    st.write(source["text"])

            st.subheader("Edit graph")
            edit_tab, connect_tab, remove_tab = st.tabs(["Edit entity", "Add relationship", "Remove relationship"])
            with edit_tab:
                entity = nodes[selected]
                edited_name = st.text_input("Entity name", entity["name"], key="graph-edit-name")
                type_options = list(ontology["entity_types"])
                if entity["type"] not in type_options:
                    type_options.append(entity["type"])
                edited_type = st.selectbox(
                    "Entity type", type_options,
                    index=type_options.index(entity["type"]), key="graph-edit-type",
                )
                if st.button("Save entity", key="graph-save-entity"):
                    try:
                        api("PATCH", f"/graph/entities/{selected}",
                            json={"name": edited_name, "entity_type": edited_type})
                        st.success("Entity updated.")
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))
            entity_options = {f"{node['name']} ({node['type']}) · {entity_id[:8]}": entity_id
                             for entity_id, node in nodes.items()}
            with connect_tab:
                names = list(entity_options)
                source_label = st.selectbox("From", names, key="graph-edge-source")
                target_label = st.selectbox("To", names, index=min(1, len(names)-1), key="graph-edge-target")
                relation_type = st.selectbox("Relationship", ontology["relation_types"], key="graph-edge-type")
                quote = st.text_area("Evidence or note (optional)", key="graph-edge-quote")
                if st.button("Add relationship", key="graph-add-edge"):
                    try:
                        api("POST", "/graph/relations", json={
                            "source_entity_id": entity_options[source_label],
                            "target_entity_id": entity_options[target_label],
                            "relation_type": relation_type, "quote": quote,
                        })
                        st.success("Relationship added.")
                        st.rerun()
                    except Exception as exc:
                        st.error(str(exc))
            with remove_tab:
                removable = graph["edges"]
                if not removable:
                    st.caption("No relationships to edit.")
                else:
                    st.caption("Removing a relationship removes all graph edges for that source, target, and type. Source documents stay unchanged.")
                    edge_options = {
                        f"{nodes[e['source']]['name']} — {e['type']} — {nodes[e['target']]['name']}": e
                        for e in removable if e["source"] in nodes and e["target"] in nodes
                    }
                    if edge_options:
                        edge_label = st.selectbox("Relationship to remove", list(edge_options), key="graph-remove-edge")
                        if st.button("Remove relationship", key="graph-delete-edge"):
                            edge = edge_options[edge_label]
                            try:
                                api("DELETE", "/graph/relations", json={
                                    "source_entity_id": edge["source"],
                                    "target_entity_id": edge["target"],
                                    "relation_type": edge["type"],
                                })
                                st.success("Relationship removed.")
                                st.rerun()
                            except Exception as exc:
                                st.error(str(exc))
    except Exception as exc:
        st.error(str(exc))


def memory_page():
    st.header("Long-term memory")
    if st.button("Consolidate from documents"):
        try: st.json(api("POST", "/memory/consolidate", json={}))
        except Exception as exc: st.error(str(exc))
    try:
        categories = load_ontology().memory_categories
        items = api("GET", "/memory")
        for item in items:
            with st.expander(item["content"]):
                content = st.text_area("Content", item["content"], key=f"content-{item['id']}")
                category = st.selectbox("Category", categories, index=categories.index(item["category"]), key=f"category-{item['id']}")
                active = st.checkbox("Active", item["is_active"], key=f"active-{item['id']}")
                st.caption("Sources: " + ", ".join(item["source_chunk_ids"]))
                if st.button("Save", key=f"save-{item['id']}"):
                    try: api("PATCH", f"/memory/{item['id']}", json={"content": content, "category": category, "is_active": active}); st.success("Saved")
                    except Exception as exc: st.error(str(exc))
                if st.button("Delete", key=f"memory-delete-{item['id']}"):
                    try: api("DELETE", f"/memory/{item['id']}"); st.rerun()
                    except Exception as exc: st.error(str(exc))
    except Exception as exc:
        st.error(str(exc))


def review_page():
    st.header("Relation review")
    try:
        items = api("GET", "/graph/reviews")
        if not items: st.info("No pending relation reviews.")
        for item in items:
            with st.container(border=True):
                st.write(f"{item['source_entity_id']} — **{item['relation_type']}** — {item['target_entity_id']}")
                st.write(f"> {item['quote']}")
                st.caption(f"Document {item['document_id']} · chunk {item['chunk_id']}")
                proposal = item.get("proposal")
                if proposal:
                    st.caption(f"Proposed {proposal['operation']} · {proposal['assertion_type']} · "
                               f"Extraction confidence {proposal.get('confidence')}")
                choices = ["Ongoing", "Ended", "Planned", "Reject"]
                current_choice = {"current": "Ongoing", "historical": "Ended", "future": "Planned", "not_applicable": "Timeless"}.get(item.get("temporal_status"), "Ongoing")
                choice = st.radio("Status", choices, index=choices.index(current_choice) if current_choice in choices else 0,
                                  key=f"review-{item['id']}", horizontal=True)
                from_value = date.fromisoformat(item["valid_from"]) if item.get("valid_from") else None
                to_value = date.fromisoformat(item["valid_to"]) if item.get("valid_to") else None
                valid_from = st.date_input("Valid from", value=from_value, key=f"from-{item['id']}")
                valid_to = st.date_input("Valid to", value=to_value, key=f"to-{item['id']}") if choice == "Ended" else None
                if st.button("Save review", key=f"review-save-{item['id']}"):
                    if choice == "Ended" and valid_to is None:
                        st.error("Set the end date before marking this relation historical.")
                    else:
                        try:
                            api("PATCH", f"/graph/reviews/{item['id']}", json={
                                "status": {"Ongoing":"current","Ended":"historical","Planned":"future","Timeless":"not_applicable","Reject":"rejected"}[choice],
                                "valid_from": valid_from.isoformat() if valid_from else None,
                                "valid_to": valid_to.isoformat() if valid_to else None})
                            st.rerun()
                        except Exception as exc: st.error(str(exc))
    except Exception as exc:
        st.error(str(exc))


def sign_in():
    _, panel, _ = st.columns([1, 2, 1])
    with panel:
        mode = st.radio("Account", ["Sign in", "Create account"], horizontal=True,
                        label_visibility="collapsed")
        creating = mode == "Create account"
        with st.form("credentials", clear_on_submit=True):
            username = st.text_input("Username", max_chars=40)
            password = st.text_input("Password", type="password", max_chars=256)
            if creating:
                st.caption("Use 3–40 letters, digits, dots, underscores or hyphens for your username and at least 8 characters for your password.")
                confirm = st.text_input("Confirm password", type="password")
            submitted = st.form_submit_button(mode, type="primary")
        if submitted:
            body = {"username": username.strip(), "password": password}
            if creating:
                if password != confirm:
                    st.error("Passwords do not match.")
                    return
            try:
                result = api("POST", "/auth/register" if creating else "/auth/login", json=body)
            except RuntimeError as exc:
                st.error(str(exc))
                return
            st.session_state.clear()
            st.session_state.token = result["token"]
            st.session_state.edit_name = creating
            st.rerun()


st.set_page_config(page_title="Private Knowledge Assistant", layout="wide")
st.title("Private Knowledge Assistant")
if not st.session_state.get("token"):
    sign_in()
    st.stop()
if st.sidebar.button("Sign out"):
    try:
        api("POST", "/auth/logout")
    finally:
        st.session_state.clear()
        st.rerun()
try:
    user = api("GET", "/auth/me")
except RuntimeError as exc:
    st.error(str(exc))
    st.stop()
if st.session_state.get("edit_name"):
    _, panel, _ = st.columns([1, 2, 1])
    with panel:
        st.subheader("What should we call you?")
        st.write("We’ll use this name for new personal notes. Your sign-in username stays the same.")
        with st.form("preferred_name"):
            name = st.text_input("Your name", value=user.get("display_name") or "",
                                 placeholder="e.g. Angelina", max_chars=100)
            save = st.form_submit_button("Continue", type="primary")
        if save:
            from knowledge_assistant.services.identity import valid_name
            if not valid_name(" ".join(name.split())):
                st.error("Enter a name using letters, spaces, apostrophes or hyphens.")
            else:
                try:
                    api("PATCH", "/auth/me", json={"display_name": name.strip()})
                except RuntimeError as exc:
                    st.error(str(exc))
                else:
                    st.session_state.pop("edit_name", None)
                    st.rerun()
        if st.button("Cancel" if user.get("display_name") else "Skip for now"):
            st.session_state.pop("edit_name", None)
            st.rerun()
    st.stop()
st.sidebar.write(user.get("display_name") or user["username"])
st.sidebar.caption("Signed in as " + user["username"])
if st.sidebar.button("Edit name"):
    st.session_state.edit_name = True
    st.rerun()
page = st.sidebar.radio("Workspace", ["Chat", "Documents", "Reminders", "Graph", "Memory", "Review"])
{"Chat": chat_page, "Reminders": lambda: reminder_ui.render(api), "Documents": documents_page, "Graph": graph_page, "Memory": memory_page, "Review": review_page}[page]()

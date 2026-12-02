"""Local WhatsApp support desk with a PostgreSQL-backed CRM simulator."""

from contextlib import asynccontextmanager
import os
from pathlib import Path
import re
import uuid

import psycopg
from psycopg.rows import dict_row
from fastapi import FastAPI, HTTPException
from fastapi.responses import FileResponse
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel, ConfigDict, Field

ROOT = Path(__file__).resolve().parent
QUEUES = {"sales", "support", "billing"}
SAMPLES = {
    "sales": ("Maya Khan", "+12025550101", "Hi, could you share the price for 15 seats?"),
    "timeout": ("Omar Malik", "+12025550102", "My dashboard shows an error when I export a report."),
    "review": ("Sara Noor", "+12025550103", "Please cancel my subscription and help me with a refund."),
}


class Event(BaseModel):
    model_config = ConfigDict(str_strip_whitespace=True)
    id: str = Field(min_length=1, max_length=200)
    phone: str = Field(pattern=r"^\+[1-9][0-9]{7,14}$")
    name: str = Field(min_length=1, max_length=120)
    text: str = Field(min_length=1, max_length=4096)


class Review(BaseModel):
    queue: str


def connection():
    return psycopg.connect(os.environ["DATABASE_URL"], row_factory=dict_row)


@asynccontextmanager
async def lifespan(_app):
    with connection() as db:
        db.execute((ROOT / "schema.sql").read_text(encoding="utf-8"))
    if os.environ.get("SEED_DEMO", "1") == "1":
        for scenario in SAMPLES:
            receive(sample(scenario, f"sample-{scenario}"), timeout=scenario == "timeout")
    yield


app = FastAPI(title="WhatsApp CRM Support Desk", lifespan=lifespan)
app.mount("/assets", StaticFiles(directory=ROOT / "static"), name="assets")


@app.get("/", include_in_schema=False)
def index():
    return FileResponse(ROOT / "static" / "index.html")


def sample(scenario, event_id=None):
    name, phone, text = SAMPLES[scenario]
    return Event(id=event_id or f"sample-{uuid.uuid4().hex}", name=name, phone=phone, text=text)


def classify(text):
    words = set(re.findall(r"[a-z]+", text.lower()))
    if words & {"refund", "cancel", "cancellation", "dispute", "chargeback"}:
        return None
    if words & {"price", "pricing", "quote", "plan", "seats", "demo"}:
        return "sales"
    if words & {"invoice", "payment", "receipt", "billing"}:
        return "billing"
    if words & {"export", "error", "help", "login", "broken", "password"}:
        return "support"
    return None


def audit(db, event_id, action, detail):
    db.execute(
        "INSERT INTO activity (message_id, action, detail) VALUES (%s, %s, %s)",
        (event_id, action, detail),
    )


def get_message(db, event_id, lock=False):
    query = "SELECT * FROM messages WHERE id = %s"
    if lock:
        query += " FOR UPDATE"
    row = db.execute(query, (event_id,)).fetchone()
    if row is None:
        raise HTTPException(404, "Message not found.")
    return row


def sync(db, message, queue, timeout=False):
    event_id = message["id"]
    if timeout:
        db.execute(
            "UPDATE messages SET queue=%s, status='retry', attempts=attempts+1 WHERE id=%s",
            (queue, event_id),
        )
        audit(db, event_id, "CRM timeout", "The simulator timed out before writing a contact.")
        return

    db.execute(
        """
        INSERT INTO contacts (phone, name, queue) VALUES (%s, %s, %s)
        ON CONFLICT (phone) DO UPDATE
        SET name=excluded.name, queue=excluded.queue, updated_at=clock_timestamp()
        """,
        (message["phone"], message["name"], queue),
    )
    db.execute(
        "UPDATE messages SET queue=%s, status='synced', attempts=attempts+1 WHERE id=%s",
        (queue, event_id),
    )
    audit(db, event_id, "CRM contact synced", "The simulator upserted the contact by phone number.")


def receive(event, *, timeout=False):
    with connection() as db:
        inserted = db.execute(
            """
            INSERT INTO messages (id, phone, name, body, status)
            VALUES (%s, %s, %s, %s, 'needs_review')
            ON CONFLICT (id) DO NOTHING RETURNING *
            """,
            (event.id, event.phone, event.name, event.text),
        ).fetchone()
        if inserted is None:
            audit(db, event.id, "Duplicate delivery ignored", "The original message and CRM result were preserved.")
            return {"duplicate": True, "message": get_message(db, event.id)}

        audit(db, event.id, "WhatsApp message received", "Accepted the source message ID.")
        queue = classify(event.text)
        if queue is None:
            audit(db, event.id, "Human review requested", "Choose a queue before the CRM sync.")
        else:
            audit(db, event.id, "Message routed", f"Assigned to {queue}.")
            sync(db, inserted, queue, timeout)
        return {"duplicate": False, "message": get_message(db, event.id)}


@app.get("/api/health")
def health():
    with connection() as db:
        db.execute("SELECT 1")
    return {"status": "ok", "database": "postgresql", "mode": "demo"}


@app.get("/api/inbox")
def inbox():
    with connection() as db:
        stats = db.execute(
            """
            SELECT count(*) AS total,
                   count(*) FILTER (WHERE status='synced') AS synced,
                   count(*) FILTER (WHERE status='needs_review') AS needs_review,
                   count(*) FILTER (WHERE status='retry') AS retry,
                   (SELECT count(*) FROM contacts) AS contacts
            FROM messages
            """
        ).fetchone()
        messages = db.execute("SELECT * FROM messages ORDER BY received_at DESC, id LIMIT 100").fetchall()
    return {"stats": stats, "messages": messages}


@app.get("/api/messages/{event_id:path}")
def detail(event_id: str):
    with connection() as db:
        message = get_message(db, event_id)
        activity = db.execute(
            "SELECT action, detail, created_at FROM activity WHERE message_id=%s ORDER BY id",
            (event_id,),
        ).fetchall()
        contact = db.execute(
            "SELECT * FROM contacts WHERE phone=%s", (message["phone"],)
        ).fetchone()
    return {"message": message, "activity": activity, "contact": contact}


@app.post("/api/webhooks/whatsapp")
def ingest(body: dict):
    """Accept text messages from a recorded Meta Cloud API notification."""
    events = []
    try:
        for item in body["entry"]:
            for change in item["changes"]:
                value = change["value"]
                names = {
                    contact["wa_id"]: contact.get("profile", {}).get("name")
                    for contact in value.get("contacts", [])
                }
                for item in value.get("messages", []):
                    if item.get("type") != "text":
                        continue
                    phone = str(item["from"]).removeprefix("+")
                    events.append(Event(
                        id=item["id"], phone=f"+{phone}",
                        name=names.get(phone) or f"+{phone}", text=item["text"]["body"],
                    ))
    except (KeyError, TypeError, ValueError, AttributeError):
        raise HTTPException(422, "Expected a WhatsApp Cloud API notification with valid text messages.") from None
    if len(events) > 100:
        raise HTTPException(422, "Send no more than 100 text messages per notification.")
    return {"results": [receive(event) for event in events]}


@app.post("/api/demo/{scenario}")
def demo(scenario: str):
    if scenario not in SAMPLES:
        raise HTTPException(404, "Unknown demo scenario.")
    return receive(sample(scenario), timeout=scenario == "timeout")


@app.post("/api/messages/{event_id:path}/replay")
def replay(event_id: str):
    with connection() as db:
        message = get_message(db, event_id)
    return receive(Event(
        id=message["id"], name=message["name"], phone=message["phone"], text=message["body"],
    ))


@app.post("/api/messages/{event_id:path}/retry")
def retry(event_id: str):
    with connection() as db:
        message = get_message(db, event_id, lock=True)
        if message["status"] != "retry":
            raise HTTPException(409, "Only a message with a failed sync can be retried.")
        audit(db, event_id, "Sync retried", "An operator requested another CRM attempt.")
        sync(db, message, message["queue"])
        return get_message(db, event_id)


@app.post("/api/messages/{event_id:path}/review")
def review(event_id: str, approval: Review):
    if approval.queue not in QUEUES:
        raise HTTPException(422, "Choose sales, support, or billing.")
    with connection() as db:
        message = get_message(db, event_id, lock=True)
        if message["status"] != "needs_review":
            raise HTTPException(409, "Only a message awaiting review can be routed.")
        audit(db, event_id, "Reviewed by operator", f"Approved routing to {approval.queue}.")
        sync(db, message, approval.queue)
        return get_message(db, event_id)

# WhatsApp CRM Support Desk

An operations inbox that receives WhatsApp-shaped text events, routes them to sales, support, or billing, and syncs contacts to a local CRM simulator. FastAPI handles the webhook and operator actions. PostgreSQL stores messages, contacts, and their activity history. An optional n8n workflow forwards fixture notifications into the API.

![Support desk inbox showing a reviewed billing message and its activity](docs/inbox.png)

## Run the demo

```sh
docker compose up -d --build --wait
```

Open `http://127.0.0.1:4320`. Three sample messages are seeded the first time.

- Send a **Sales inquiry** and replay its delivery. The timeline records the duplicate while the original CRM attempt count stays at one.
- Send a **CRM timeout** and select **Retry CRM sync**. The CRM contact syncs and the attempt count changes from one to two.
- Send a **Human review** sample, choose a queue, and select **Approve routing**. The CRM sync happens after the operator approval.

The app binds to loopback by default. The demo database persists in a Docker volume. `docker compose down` stops the services. Set `DESK_PORT` to choose a different local port.

### Forward a notification through n8n

Import `workflows/whatsapp-local.json` into a local n8n instance. The export is inactive. Publish it in your local test workspace and post the sample fixture to its production webhook. With n8n running on the same host, the forwarding node calls `127.0.0.1:4320`. Adjust the node's address if n8n runs in a different network.

```sh
curl --fail-with-body -H 'Content-Type: application/json' \
  --data-binary @workflows/example-notification.json \
  http://127.0.0.1:5678/webhook/support-desk-demo
```

A second identical request returns `duplicate: true`. The same fixture can be posted directly to `/api/webhooks/whatsapp`.

## Design

- A unique source message ID controls ingestion. PostgreSQL's conflict handling lets concurrent deliveries race safely while one delivery performs the sync.
- A phone-keyed upsert creates or updates the simulated CRM contact. The message transition, contact update, and activity record commit together.
- Failure simulation records a timeout before the CRM write. An operator can retry it. A row lock prevents two operators from completing the same retry or approval.
- Keyword routing is deterministic. Refunds, cancellations, and unclear messages go to human review.
- Everything runs with synthetic data and a local CRM simulator. A production deployment would require WhatsApp signature verification, operator authentication, and a real CRM adapter with provider-specific retry and reconciliation rules.

## Verification

```sh
python3 -m unittest discover -s tests -v
```

The integration suite uses the running Docker stack. It verifies PostgreSQL health, malformed payload rejection, concurrent redelivery, timeout recovery, and human approval. GitHub Actions includes the same checks.

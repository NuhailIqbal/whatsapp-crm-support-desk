CREATE TABLE IF NOT EXISTS contacts (
  phone text PRIMARY KEY,
  name text NOT NULL,
  queue text NOT NULL,
  updated_at timestamptz NOT NULL DEFAULT now()
);
CREATE TABLE IF NOT EXISTS messages (
  id text PRIMARY KEY,
  phone text NOT NULL,
  name text NOT NULL,
  body text NOT NULL,
  queue text,
  status text NOT NULL CHECK (status IN ('synced', 'needs_review', 'retry')),
  attempts integer NOT NULL DEFAULT 0,
  received_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE TABLE IF NOT EXISTS activity (
  id bigint GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
  message_id text NOT NULL REFERENCES messages(id),
  action text NOT NULL,
  detail text NOT NULL,
  created_at timestamptz NOT NULL DEFAULT clock_timestamp()
);
CREATE INDEX IF NOT EXISTS activity_message_id_idx ON activity (message_id, id);

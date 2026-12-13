CREATE TABLE imports (
    id           uuid PRIMARY KEY DEFAULT gen_random_uuid(),
    filename     text NOT NULL,
    sha256       text NOT NULL UNIQUE,
    content      bytea NOT NULL,
    status       text NOT NULL DEFAULT 'queued'
                 CHECK (status IN ('queued', 'processing', 'completed', 'rejected', 'failed')),
    attempts     integer NOT NULL DEFAULT 0,
    created_at   timestamptz NOT NULL DEFAULT now(),
    queued_at    timestamptz NOT NULL DEFAULT now(),
    available_at timestamptz NOT NULL DEFAULT now(),
    lease_until  timestamptz,
    finished_at  timestamptz,
    row_count    integer,
    last_error   text,
    request_id   text
);

CREATE TABLE import_errors (
    import_id uuid NOT NULL REFERENCES imports (id) ON DELETE CASCADE,
    position  integer NOT NULL,
    line      integer NOT NULL,
    code      text NOT NULL,
    message   text NOT NULL,
    PRIMARY KEY (import_id, position)
);

CREATE TABLE readings (
    meter_id  text NOT NULL,
    taken_at  timestamptz NOT NULL,
    value     numeric(11, 3) NOT NULL CHECK (value >= 0),
    import_id uuid NOT NULL REFERENCES imports (id),
    PRIMARY KEY (meter_id, taken_at)
);

CREATE TABLE daily_consumption (
    meter_id text NOT NULL,
    day      date NOT NULL,
    kwh      numeric(12, 3) NOT NULL,
    PRIMARY KEY (meter_id, day)
);

CREATE TABLE anomalies (
    meter_id text NOT NULL,
    day      date NOT NULL,
    kind     text NOT NULL,
    detail   text NOT NULL,
    PRIMARY KEY (meter_id, day, kind, detail)
);

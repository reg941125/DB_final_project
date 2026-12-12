-- Schema derived from proposal section 2.3 (Data Dictionary). PostgreSQL.
-- Note: table USER is named app_user because USER is a reserved word in PostgreSQL.
DROP TABLE IF EXISTS analytics_outbox, rating, payment, trip, dispatch_notification, ride_request,
    driver_location, vehicle, driver, passenger, app_user CASCADE;

-- H3 cell ids are derived attributes (computed from lat/lng) and are NOT stored.

CREATE TABLE app_user (
    user_id       INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    phone_number  VARCHAR(20)  NOT NULL,
    email         VARCHAR(100) UNIQUE,
    name          VARCHAR(50)  NOT NULL,
    password      VARCHAR(255) NOT NULL,
    created_at    TIMESTAMP(0)    NOT NULL DEFAULT (LOCALTIMESTAMP(0))
);

CREATE TABLE passenger (
    user_id INTEGER PRIMARY KEY
        REFERENCES app_user(user_id) ON DELETE CASCADE ON UPDATE CASCADE
);

CREATE TABLE driver (
    user_id    INTEGER PRIMARY KEY
        REFERENCES app_user(user_id) ON DELETE CASCADE ON UPDATE CASCADE,
    license_no VARCHAR(30) NOT NULL UNIQUE,
    status     VARCHAR(20) NOT NULL DEFAULT 'offline'
        CHECK (status IN ('offline','available','busy'))
);

CREATE TABLE vehicle (
    license_plate VARCHAR(15) PRIMARY KEY,
    driver_id     INTEGER     NOT NULL
        REFERENCES driver(user_id) ON DELETE RESTRICT ON UPDATE CASCADE,
    brand         VARCHAR(50) NOT NULL,
    model         VARCHAR(50) NOT NULL,
    color         VARCHAR(30) NOT NULL,
    is_in_use     BOOLEAN NOT NULL DEFAULT FALSE,
    deleted_at    TIMESTAMP(0)
);

-- Legacy table retained for existing PostgreSQL data. Live positions are stored in Redis.
CREATE TABLE driver_location (
    driver_id  INTEGER PRIMARY KEY
        REFERENCES driver(user_id) ON DELETE CASCADE ON UPDATE CASCADE,
    latitude   DECIMAL(9,6) NOT NULL CHECK (latitude  BETWEEN -90  AND 90),
    longitude  DECIMAL(9,6) NOT NULL CHECK (longitude BETWEEN -180 AND 180),
    updated_at TIMESTAMP(0)    NOT NULL DEFAULT (LOCALTIMESTAMP(0))
);

CREATE TABLE ride_request (
    request_id            INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    passenger_id          INTEGER NOT NULL
        REFERENCES passenger(user_id) ON DELETE RESTRICT ON UPDATE CASCADE,
    request_time          TIMESTAMP(0) NOT NULL DEFAULT (LOCALTIMESTAMP(0)),
    pickup_latitude       DECIMAL(9,6) NOT NULL CHECK (pickup_latitude  BETWEEN -90  AND 90),
    pickup_longitude      DECIMAL(9,6) NOT NULL CHECK (pickup_longitude BETWEEN -180 AND 180),
    destination_latitude  DECIMAL(9,6) NOT NULL CHECK (destination_latitude  BETWEEN -90  AND 90),
    destination_longitude DECIMAL(9,6) NOT NULL CHECK (destination_longitude BETWEEN -180 AND 180),
    estimated_fare        DECIMAL(10,2) NOT NULL CHECK (estimated_fare >= 0),
    status                VARCHAR(20) NOT NULL DEFAULT 'pending'
        CHECK (status IN ('pending','matched','unavailable','cancelled','expired')),
    cancelled_at          TIMESTAMP(0),
    -- chosen when requesting: card is charged on match (refunded if cancelled), cash is paid at completion
    payment_type          VARCHAR(20) NOT NULL DEFAULT 'card'
        CHECK (payment_type IN ('cash','card','mobile'))
);

CREATE TABLE dispatch_notification (
    request_id      INTEGER NOT NULL
        REFERENCES ride_request(request_id) ON DELETE CASCADE ON UPDATE CASCADE,
    driver_id       INTEGER NOT NULL
        REFERENCES driver(user_id) ON DELETE RESTRICT ON UPDATE CASCADE,
    notified_at     TIMESTAMP(0) NOT NULL DEFAULT (LOCALTIMESTAMP(0)),
    responded_at    TIMESTAMP(0),
    response_status VARCHAR(20) NOT NULL DEFAULT 'pending'
        CHECK (response_status IN ('pending','accepted','rejected','expired')),
    PRIMARY KEY (request_id, driver_id)
);

CREATE TABLE trip (
    trip_id       INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    request_id    INTEGER NOT NULL UNIQUE
        REFERENCES ride_request(request_id) ON DELETE RESTRICT ON UPDATE CASCADE,
    driver_id     INTEGER NOT NULL
        REFERENCES driver(user_id) ON DELETE RESTRICT ON UPDATE CASCADE,
    license_plate VARCHAR(15) NOT NULL
        REFERENCES vehicle(license_plate) ON DELETE RESTRICT ON UPDATE CASCADE,
    arrived_at    TIMESTAMP(0),   -- driver reached the pickup point
    start_time    TIMESTAMP(0),
    end_time      TIMESTAMP(0),
    fare          DECIMAL(10,2) CHECK (fare >= 0),
    status        VARCHAR(20) NOT NULL DEFAULT 'assigned'
        CHECK (status IN ('assigned','arrived','ongoing','completed','cancelled'))
);

CREATE TABLE payment (
    payment_id     INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    trip_id        INTEGER NOT NULL
        REFERENCES trip(trip_id) ON DELETE RESTRICT ON UPDATE CASCADE,
    payment_time   TIMESTAMP(0),
    amount         DECIMAL(10,2) NOT NULL CHECK (amount >= 0),
    payment_status VARCHAR(20) NOT NULL
        CHECK (payment_status IN ('pending','succeeded','failed','refunded')),
    payment_type   VARCHAR(20) NOT NULL
        CHECK (payment_type IN ('cash','card','mobile'))
);

CREATE TABLE rating (
    rating_id  INTEGER GENERATED ALWAYS AS IDENTITY PRIMARY KEY,
    trip_id    INTEGER NOT NULL
        REFERENCES trip(trip_id) ON DELETE CASCADE ON UPDATE CASCADE,
    type       VARCHAR(10) NOT NULL CHECK (type IN ('passenger','driver')),
    score      INTEGER NOT NULL CHECK (score BETWEEN 1 AND 5),
    comment    VARCHAR(500),
    created_at TIMESTAMP(0) NOT NULL DEFAULT (LOCALTIMESTAMP(0)),
    UNIQUE (trip_id, type)   -- each side rates a trip at most once
);

CREATE INDEX idx_request_passenger ON ride_request(passenger_id, status);
CREATE INDEX idx_dispatch_driver   ON dispatch_notification(driver_id, response_status);
CREATE INDEX idx_trip_driver       ON trip(driver_id, status);
-- history pages look up each trip's latest payment (see analysis/benchmark.py)
CREATE INDEX idx_payment_trip      ON payment(trip_id, payment_id);
CREATE UNIQUE INDEX idx_vehicle_one_in_use ON vehicle(driver_id) WHERE is_in_use;

-- Committed behavior events awaiting MongoDB delivery.
CREATE TABLE analytics_outbox (
    event_id UUID PRIMARY KEY,
    occurred_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    payload JSONB NOT NULL,
    published_at TIMESTAMPTZ
);
CREATE INDEX idx_analytics_outbox_pending
    ON analytics_outbox (occurred_at, event_id) WHERE published_at IS NULL;

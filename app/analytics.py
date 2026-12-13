"""Write committed behavior events to MongoDB and summarize them by pickup cell."""
import os
from uuid import UUID, uuid4

from psycopg.types.json import Jsonb

OUTBOX_DDL = """
CREATE TABLE IF NOT EXISTS analytics_outbox (
    event_id UUID PRIMARY KEY,
    occurred_at TIMESTAMPTZ NOT NULL DEFAULT clock_timestamp(),
    payload JSONB NOT NULL,
    published_at TIMESTAMPTZ
);
CREATE INDEX IF NOT EXISTS idx_analytics_outbox_pending
    ON analytics_outbox (occurred_at, event_id) WHERE published_at IS NULL;
"""


def record(db, event_type, **fields):
    event_id = uuid4()
    db.execute(
        "INSERT INTO analytics_outbox(event_id, payload) VALUES (%s, %s)",
        (event_id, Jsonb({"schema_version": 1, "event_type": event_type, **fields})),
    )
    return str(event_id)


def attribute_search(db, search_id, passenger_id, pickup_h3):
    try:
        event_id = UUID(search_id)
    except (TypeError, ValueError, AttributeError):
        return {}
    hit = db.execute(
        """SELECT 1 FROM analytics_outbox
           WHERE event_id = %s AND payload->>'event_type' = 'availability_searched'
             AND payload->>'passenger_id' = %s AND payload->>'pickup_h3' = %s
             AND occurred_at >= clock_timestamp() - interval '30 minutes'""",
        (event_id, str(passenger_id), pickup_h3),
    ).fetchone()
    return {"search_id": str(event_id)} if hit else {}


def mongo_collection():
    from pymongo import MongoClient
    from flask import current_app

    client = current_app.extensions.get("analytics_mongo")
    if client is None:
        client = MongoClient(
            os.getenv("MONGODB_URI", "mongodb://127.0.0.1:27017"),
            serverSelectionTimeoutMS=3000,
        )
        current_app.extensions["analytics_mongo"] = client
    return client[os.getenv("MONGODB_DATABASE", "ride_hailing_analytics")]["booking_events"]


def sync_batch(db, collection, limit=200):
    from pymongo import UpdateOne

    with db.transaction():
        rows = db.execute(
            """SELECT event_id, occurred_at, payload FROM analytics_outbox
               WHERE published_at IS NULL ORDER BY occurred_at, event_id
               LIMIT %s FOR UPDATE SKIP LOCKED""",
            (limit,),
        ).fetchall()
        if rows:
            collection.bulk_write([
                UpdateOne({"_id": str(row["event_id"])}, {"$setOnInsert": {
                    **row["payload"], "occurred_at": row["occurred_at"],
                }}, upsert=True)
                for row in rows
            ])
            db.execute(
                "UPDATE analytics_outbox SET published_at = clock_timestamp() WHERE event_id = ANY(%s)",
                ([row["event_id"] for row in rows],),
            )
    return len(rows)


def regional_report(collection):
    """Search counts use individual explicit checks; dispatch counts use distinct requests."""
    return next(collection.aggregate([
        {"$facet": {
            "availability": [
                {"$match": {"event_type": "availability_searched"}},
                {"$lookup": {
                    "from": collection.name, "localField": "_id", "foreignField": "search_id",
                    "pipeline": [{"$match": {"event_type": "request_created"}}, {"$project": {"request_id": 1}}],
                    "as": "bookings",
                }},
                # An empty array would match every event without request_id; use an id that matches nothing.
                {"$set": {"booking_ids": {"$cond": [
                    {"$gt": [{"$size": "$bookings"}, 0]}, "$bookings.request_id", [-1]]}}},
                {"$lookup": {
                    "from": collection.name, "localField": "booking_ids", "foreignField": "request_id",
                    "pipeline": [{"$match": {"event_type": "matched"}}, {"$limit": 1}],
                    "as": "matches",
                }},
                {"$group": {
                    "_id": "$pickup_h3", "searches": {"$sum": 1},
                    "zero_candidates": {"$sum": {"$cond": [{"$eq": ["$candidate_count", 0]}, 1, 0]}},
                    "searches_with_booking": {"$sum": {"$cond": [{"$gt": [{"$size": "$bookings"}, 0]}, 1, 0]}},
                    "searches_with_match": {"$sum": {"$cond": [{"$gt": [{"$size": "$matches"}, 0]}, 1, 0]}},
                }},
                {"$sort": {"searches": -1, "_id": 1}},
            ],
            "dispatch": [
                {"$match": {"event_type": {"$in": [
                    "request_created", "search_checked", "matched", "request_unavailable", "request_cancelled",
                ]}}},
                {"$group": {
                    "_id": {"request_id": "$request_id", "pickup_h3": "$pickup_h3"},
                    "radius": {"$max": "$search_radius"},
                    "matched": {"$max": {"$eq": ["$event_type", "matched"]}},
                    "unavailable": {"$max": {"$eq": ["$event_type", "request_unavailable"]}},
                    "cancelled": {"$max": {"$eq": ["$event_type", "request_cancelled"]}},
                }},
                {"$group": {
                    "_id": "$_id.pickup_h3", "requests": {"$sum": 1},
                    "expanded": {"$sum": {"$cond": [{"$gte": ["$radius", 2]}, 1, 0]}},
                    "matched": {"$sum": {"$cond": ["$matched", 1, 0]}},
                    "unavailable": {"$sum": {"$cond": ["$unavailable", 1, 0]}},
                    "cancelled": {"$sum": {"$cond": ["$cancelled", 1, 0]}},
                }},
                {"$sort": {"requests": -1, "_id": 1}},
            ],
            "location": [
                {"$match": {"event_type": "driver_location_reported"}},
                {"$group": {"_id": {"cell": "$driver_h3", "driver": "$driver_id"}, "reports": {"$sum": 1}}},
                {"$group": {"_id": "$_id.cell", "reporting_drivers": {"$sum": 1}, "reports": {"$sum": "$reports"}}},
                {"$sort": {"reporting_drivers": -1, "_id": 1}},
            ],
        }},
    ]))

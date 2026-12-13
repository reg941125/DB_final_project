"""MongoDB analyses on booking_events (run `python analytics_cli.py sync` first).

    python analysis/run_mongo.py

N1  regional search funnel (last 30 days): explicit "nearby drivers" checks -> bookings -> matches per pickup cell
    (same pipeline as app.analytics.regional_report's availability facet).
N2  supply / demand gap per H3 cell: booking demand, unavailable and ring-expanded requests vs.
    distinct drivers that reported a position in the cell.
Cells are labelled with the nearest demo hotspot so the output is readable.
"""
import math
from datetime import datetime, timedelta, timezone
import os
import sys
from pathlib import Path

import h3
from dotenv import load_dotenv
from pymongo import MongoClient

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT))
from analysis.generate_activity import HOTSPOTS  # noqa: E402
from analysis.run_sql import show  # noqa: E402

N1 = [
    {"$match": {"event_type": "availability_searched",
                "occurred_at": {"$gte": datetime.now(timezone.utc) - timedelta(days=30)}}},
    {"$lookup": {"from": "booking_events", "localField": "_id", "foreignField": "search_id",
                 "pipeline": [{"$match": {"event_type": "request_created"}}, {"$project": {"request_id": 1}}],
                 "as": "bookings"}},
    # An empty array would match every event without request_id; use an id that matches nothing.
    {"$set": {"booking_ids": {"$cond": [{"$gt": [{"$size": "$bookings"}, 0]}, "$bookings.request_id", [-1]]}}},
    {"$lookup": {"from": "booking_events", "localField": "booking_ids", "foreignField": "request_id",
                 "pipeline": [{"$match": {"event_type": "matched"}}, {"$limit": 1}],
                 "as": "matches"}},
    {"$group": {"_id": "$pickup_h3", "searches": {"$sum": 1},
                "zero_candidates": {"$sum": {"$cond": [{"$eq": ["$candidate_count", 0]}, 1, 0]}},
                "avg_candidates": {"$avg": "$candidate_count"},
                "booked": {"$sum": {"$cond": [{"$gt": [{"$size": "$bookings"}, 0]}, 1, 0]}},
                "matched": {"$sum": {"$cond": [{"$gt": [{"$size": "$matches"}, 0]}, 1, 0]}}}},
    {"$sort": {"searches": -1}},
    {"$limit": 10},
]

N2 = [
    {"$match": {"event_type": {"$in": ["request_created", "search_checked",
                                        "request_unavailable", "driver_location_reported"]}}},
    {"$group": {
        "_id": {"$ifNull": ["$pickup_h3", "$driver_h3"]},
        "requests": {"$sum": {"$cond": [{"$eq": ["$event_type", "request_created"]}, 1, 0]}},
        "unavailable": {"$sum": {"$cond": [{"$eq": ["$event_type", "request_unavailable"]}, 1, 0]}},
        "expanded": {"$addToSet": {"$cond": [
            {"$and": [{"$eq": ["$event_type", "search_checked"]}, {"$gte": ["$search_radius", 2]}]},
            "$request_id", "$$REMOVE"]}},
        "drivers": {"$addToSet": {"$cond": [
            {"$eq": ["$event_type", "driver_location_reported"]}, "$driver_id", "$$REMOVE"]}},
    }},
    {"$project": {"requests": 1, "unavailable": 1,
                  "expanded": {"$size": "$expanded"}, "drivers": {"$size": "$drivers"}}},
    {"$match": {"requests": {"$gte": 30}}},
    {"$addFields": {"unavailable_pct": {"$round": [{"$multiply": [{"$divide": ["$unavailable", "$requests"]}, 100]}, 1]},
                    "expanded_pct": {"$round": [{"$multiply": [{"$divide": ["$expanded", "$requests"]}, 100]}, 1]}}},
    {"$sort": {"unavailable_pct": -1, "expanded_pct": -1, "requests": -1}},
    {"$limit": 10},
]


def nearest(cell):
    lat, lng = h3.cell_to_latlng(cell)
    name, *_ = min(HOTSPOTS, key=lambda h: math.dist((lat, lng), (h[1], h[2])))
    return name


def main():
    load_dotenv(ROOT / ".env")
    client = MongoClient(os.getenv("MONGODB_URI", "mongodb://127.0.0.1:27017"), serverSelectionTimeoutMS=3000)
    events = client[os.getenv("MONGODB_DATABASE", "ride_hailing_analytics")]["booking_events"]
    print("booking_events:", events.estimated_document_count())
    for name, pipeline in (("N1 regional search funnel, last 30 days", N1), ("N2 supply/demand gap", N2)):
        print(f"\n== {name} ==")
        rows = []
        for doc in events.aggregate(pipeline):
            cell = doc.pop("_id")
            if "avg_candidates" in doc:
                doc["avg_candidates"] = round(doc["avg_candidates"], 1)
            rows.append({"area": nearest(cell), "h3_cell": cell, **doc})
        show(rows)
    print("\n== event counts ==")
    show([{"event_type": d["_id"], "n": d["n"]} for d in
          events.aggregate([{"$group": {"_id": "$event_type", "n": {"$sum": 1}}}, {"$sort": {"n": -1}}])])


if __name__ == "__main__":
    main()
